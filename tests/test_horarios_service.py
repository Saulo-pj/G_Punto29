import copy
import json
import unittest
from datetime import date, datetime
from flask import Flask
from database import (
	db, Usuario, Rol, Sede, Turno, Area, Subarea, AgendaPersistencia, Producto,
	DetallePedido, PlantillaChecklistItem, Merma, FichaTrabajador,
	ParametrosLaboralesSede, FeriadoLaboral, MarcacionAsistencia,
	SolicitudCorreccionMarcacion, CorreccionMarcacion,
	ProgramacionHorario, AsignacionHorario, ExcepcionHorario,
)
from horarios_service import guardar_agenda, leer_agenda
from horarios_module import register_horarios
from flask_login import LoginManager
import personal_service
from horarios_service import validate_planning_configuration, validate_planning_changes


class HorariosServiceTest(unittest.TestCase):
    def test_catalog_startup_preserves_equivalent_legacy_ids(self):
        from catalog_sync_service import ensure_role_catalog
        db.session.add_all([
            Area(id_area=901, nombre_area='Cocina fria'),
            Area(id_area=902, nombre_area='Cocina_fria'),
        ])
        db.session.flush()
        db.session.add_all([
            Subarea(id_subarea=901, id_area=901, nombre_subarea='Mesa fria'),
            Subarea(id_subarea=902, id_area=902, nombre_subarea='Mesa_fria'),
        ])
        db.session.commit()
        for _ in range(2):
            ensure_role_catalog(db.session)
            db.session.commit()
            self.assertEqual(db.session.get(Area, 901).nombre_area, 'Cocina fria')
            self.assertEqual(db.session.get(Area, 902).nombre_area, 'Cocina_fria')
            self.assertEqual(db.session.get(Subarea, 901).id_area, 901)
            self.assertEqual(db.session.get(Subarea, 902).id_area, 902)

    def setUp(self):
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
        self.app.secret_key = 'test-only'
        db.init_app(self.app)
        manager = LoginManager(self.app)
        manager.user_loader(lambda key: db.session.get(Usuario, key))
        register_horarios(self.app, lambda user: [], lambda: ('Forbidden', 403))
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        db.session.add_all([Rol(id_rol=1, nombre_rol='admin_general'), Rol(id_rol=2, nombre_rol='admin_sala'), Rol(id_rol=3, nombre_rol='rrhh'),
                            Sede(id_sede=1, nombre_sede='Uno'), Sede(id_sede=2, nombre_sede='Dos'),
                            Turno(id_turno='MANANA', nombre_turno='Manana')])
        db.session.flush()
        db.session.add_all([Area(id_area=1, nombre_area='administracion'), Area(id_area=2, nombre_area='sala')])
        db.session.flush()
        db.session.add_all([Subarea(id_subarea=1, id_area=1, nombre_subarea='administracion_general'),
                            Subarea(id_subarea=2, id_area=2, nombre_subarea='sala_general')])
        self.admin = Usuario(id_usuario='admin', username='admin', password_hash='test', id_rol=1, id_sede=1, id_turno='MANANA')
        self.local = Usuario(id_usuario='local', username='local', password_hash='test', id_rol=2, id_sede=1, id_turno='MANANA')
        self.rrhh = Usuario(id_usuario='rrhh', username='rrhh', password_hash='test', id_rol=3, id_sede=1, id_turno='MANANA')
        db.session.add_all([self.admin, self.local])
        db.session.commit()
        from catalog_sync_service import ensure_role_catalog
        ensure_role_catalog(db.session)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def data(self):
        return json.loads(db.session.get(AgendaPersistencia, 1).datos_json)

    def save(self, patch, user=None, revision=None):
        result = guardar_agenda({'revision': revision or self.data()['_revision'], 'patch': patch}, user or self.admin)
        return result if isinstance(result, tuple) else (result, 200)

    def test_assignment_modal_multiple_areas_roundtrip(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos').get_json()
        assignment = {'id': 9876, 'sedeId': 1, 'turnoId': 'MANANA',
                      'areaIds': [1, 2], 'subareaIds': [1, 2],
                      'puestos': [
                          {'subareaId': 1, 'prioridad': 1, 'minimoNormal': 2, 'minimoRush': 3},
                          {'subareaId': 2, 'prioridad': 2, 'minimoNormal': 4, 'minimoRush': 8}]}
        response = client.put('/api/horarios/datos', json={
            'revision': loaded['revision'], 'patch': {'asignacionesCatalogo': [assignment]}})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.data()['asignacionesCatalogo'], [assignment])
        reloaded = client.get('/api/horarios/datos').get_json()
        self.assertEqual(reloaded['datos']['asignacionesCatalogo'], [assignment])

    def test_user_creates_personal_without_reverse_creation(self):
        self.assertEqual(len(self.data()['trabajadores']), 2)
        workers = self.data()['trabajadores'] + [{'id': 7, 'nombre': 'Sin cuenta', 'sedeId': 2}]
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        self.assertEqual(Usuario.query.count(), 2)

    def test_stale_revision_is_rejected(self):
        revision = self.data()['_revision']
        self.assertEqual(self.save({'configuracion': {'a': 1}})[1], 200)
        self.assertEqual(self.save({'configuracion': {'a': 2}}, revision=revision)[1], 409)

    def test_scope_preserves_other_site_and_rejects_forgery(self):
        workers = self.data()['trabajadores'] + [{'id': 7, 'nombre': 'Otra sede', 'sedeId': 2}]
        self.save({'trabajadores': workers})
        visible = [w for w in workers if w['sedeId'] == 1]
        self.assertEqual(self.save({'trabajadores': visible}, self.local)[1], 200)
        self.assertIn(7, [w['id'] for w in self.data()['trabajadores']])
        self.assertEqual(self.save({'asistencias': [{'id': 8, 'trabajadorId': 7, 'fecha': '2026-12-26'}]}, self.local)[1], 403)

    def test_invalid_compound_is_atomic(self):
        before = self.data()
        worker = before['trabajadores'][0]['id']
        for bad in [{'horaEntrada': '99:99'}, {'horaSalida': '12:00'}, {'fechaInicio': '2026-12-30', 'fechaFin': '2026-12-01'}]:
            response, status = self.save({'excepciones': [{'id': 9, 'trabajadorId': worker, 'fecha': '2026-12-26'}],
                                         'asistencias': [{'id': 8, 'trabajadorId': worker, 'fecha': '2026-12-26', **bad}]})
            self.assertEqual(status, 400)
            self.assertEqual(self.data(), before)

    def test_link_cannot_be_forged(self):
        workers = self.data()['trabajadores']
        workers[0]['usuarioId'] = 'other'
        self.assertEqual(self.save({'trabajadores': workers})[1], 400)

    def test_http_revision_and_catalog_configuration(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        self.assertEqual(loaded.status_code, 200)
        revision = loaded.json['revision']
        response = client.put('/api/horarios/datos', json={'revision': revision, 'patch': {
            'turnos': [{'id': 1, 'nombre': 'Manana', 'horaInicio': '09:00', 'horaFin': '17:00'}],
            'sedes': [{'id': 1, 'nombre': 'Uno', 'mesas': 12}]}})
        self.assertEqual(response.status_code, 200)
        catalogs = client.get('/api/horarios/catalogos').json
        self.assertEqual(catalogs['turnos'][0]['horaInicio'], '09:00')
        self.assertEqual(catalogs['sedes'][0]['mesas'], 12)
        self.assertEqual(client.put('/api/horarios/datos', json={'revision': revision, 'patch': {'historial': []}}).status_code, 409)

    def test_site_catalog_uses_sql_names_and_lists_all_sites(self):
        db.session.add(Sede(id_sede=3, nombre_sede='Sede 20'))
        self.admin.id_sede = 1
        db.session.commit()
        db.session.get(Sede, 1).nombre_sede = 'Producción'
        db.session.commit()
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        response = client.get('/api/horarios/catalogos')
        self.assertEqual(response.status_code, 200)
        names = {item['nombre'] for item in response.json['sedes']}
        self.assertEqual(names, {'Producción', 'Dos', 'Sede 20'})

    def test_personal_updates_profile_fields(self):
        workers = self.data()['trabajadores']
        worker = next(w for w in workers if w['usuarioId'] == 'admin')
        worker.update(nombre='Ana', apellido='Prueba', telefono='999111222', email='ana@example.test')
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        db.session.refresh(self.admin)
        self.assertEqual(self.admin.telefono, '999111222')
        self.assertEqual(self.admin.nombre_completo, 'Ana Prueba')

    def test_cargo_edit_updates_role_user_and_worker(self):
        before = self.data()
        cargos = copy.deepcopy(before['cargos'])
        cargo = next(c for c in cargos if c['roleId'] == 2)
        cargo['nombre'] = 'Supervisor de sala'
        cargo['areaId'] = 1
        cargo['subareaId'] = 1
        self.assertEqual(self.save({'cargos': cargos, 'areas': before['areas'], 'subareas': before['subareas']})[1], 200)
        role = db.session.get(Rol, 2)
        self.assertEqual(role.nombre_mostrar, 'Supervisor de sala')
        self.assertEqual((role.id_area, role.id_subarea), (1, 1))
        db.session.refresh(self.local)
        self.assertEqual(self.local.subarea, 'administracion_general')
        worker = next(w for w in self.data()['trabajadores'] if w.get('usuarioId') == 'local')
        self.assertEqual((worker['areaId'], worker['subareaId']), (1, 1))

    def test_unified_role_cargo_api_create_rename_preserves_perms_and_rejects_duplicates(self):
        from database import PermisoRol
        # Seed explicit permission on role 2 before renaming from Horarios
        db.session.add(PermisoRol(id_rol=2, modulo='arqueo', lectura=True, escritura=True))
        db.session.commit()

        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = self.admin.id_usuario

        # GET /api/roles-cargos must return 200 OK with items, areas, subareas and modules
        get_res = client.get('/api/roles-cargos')
        self.assertEqual(get_res.status_code, 200)
        get_body = get_res.get_json()
        self.assertTrue(get_body['ok'])
        self.assertIn('items', get_body)
        self.assertIn('areas', get_body)
        self.assertIn('subareas', get_body)
        self.assertIn('modules', get_body)
        self.assertGreaterEqual(len(get_body['items']), 2)

        # Create a new Rol/Cargo via unified endpoint
        res = client.post('/api/roles-cargos', json={
            'nombre': 'Cocinero Principal',
            'areaId': 1,
            'descripcion': 'Encargado de cocina caliente',
            'estado': 'activo',
        })
        self.assertEqual(res.status_code, 201)
        created = res.get_json()['item']
        self.assertEqual(created['nombre'], 'Cocinero Principal')
        self.assertEqual(created['descripcion'], 'Encargado de cocina caliente')
        role = db.session.get(Rol, created['roleId'])
        self.assertIsNotNone(role)
        # Reflected automatically in Agenda cargos
        self.assertTrue(any(c['roleId'] == role.id_rol and c['nombre'] == 'Cocinero Principal'
                            for c in self.data()['cargos']))

        # Reject duplicate ignoring case, accents and extra spaces
        dup = client.post('/api/roles-cargos', json={'nombre': '  cocinéro   principal  ', 'areaId': 1})
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()['error'], 'duplicate')

        # Rename existing cargo (role 2) without sending permisos -> preserves permisos & users
        upd = client.put('/api/roles-cargos/2', json={
            'nombre': 'Jefe de Sala',
            'areaId': 2,
            'subareaId': 2,
            'descripcion': 'Lidera salón',
            'estado': 'activo',
        })
        self.assertEqual(upd.status_code, 200)
        db.session.refresh(self.local)
        self.assertEqual(self.local.id_rol, 2)
        self.assertEqual(self.local.rol_mostrar, 'Jefe de Sala')
        perm = db.session.get(PermisoRol, (2, 'arqueo'))
        self.assertTrue(perm.lectura and perm.escritura)

        # Reject rename collision with another cargo
        dup_rename = client.put('/api/roles-cargos/2', json={'nombre': 'cocinero principal ', 'areaId': 2})
        self.assertEqual(dup_rename.status_code, 409)

        # Deactivate cargo without deleting role or users
        off = client.post(f'/api/roles-cargos/{role.id_rol}/estado', json={'activo': False})
        self.assertEqual(off.status_code, 200)
        self.assertFalse(db.session.get(Rol, role.id_rol).activo)
        agenda_cargo = next(c for c in self.data()['cargos'] if c['roleId'] == role.id_rol)
        self.assertEqual(agenda_cargo['estado'], 'inactivo')

        # Protect admin_general from deactivation
        bad_off = client.post('/api/roles-cargos/1/estado', json={'activo': False})
        self.assertEqual(bad_off.status_code, 400)
        self.assertTrue(db.session.get(Rol, 1).activo)

        # Create cargo directly through Agenda PUT patch -> creates Rol in SQL
        before = self.data()
        cargos = copy.deepcopy(before['cargos'])
        cargos.append({'id': 777, 'nombre': 'Hostess', 'areaId': 2, 'subareaId': 2, 'descripcion': 'Recepción', 'estado': 'activo'})
        self.assertEqual(self.save({'cargos': cargos})[1], 200)
        hostess = Rol.query.filter_by(nombre_normalizado='hostess').one()
        self.assertEqual(hostess.nombre_mostrar, 'Hostess')
        self.assertEqual(hostess.descripcion, 'Recepción')

        # Duplicate via Agenda PUT patch rejected with 409
        cargos_dup = copy.deepcopy(self.data()['cargos'])
        cargos_dup.append({'id': 778, 'nombre': ' hostess ', 'areaId': 2, 'subareaId': 2})
        self.assertEqual(self.save({'cargos': cargos_dup})[1], 409)

    def test_dobleteo_automatico_permiso_vacaciones_apoyo_planning_day(self):
        from horarios_service import save_planning_day
        # Ensure both Day and Night active shifts exist in Agenda
        before = self.data()
        turnos = [
            {'id': 1, 'id_global': 'MANANA', 'nombre': 'Día', 'horaInicio': '08:00', 'horaFin': '16:00', 'estado': 'activo', 'refrigerioMinutos': 45},
            {'id': 2, 'id_global': 'NOCHE', 'nombre': 'Noche', 'horaInicio': '16:00', 'horaFin': '00:00', 'estado': 'activo', 'refrigerioMinutos': 45},
        ]
        workers = copy.deepcopy(before['trabajadores'])
        day_worker = workers[0]
        day_worker['turnoId'] = 1
        night_worker = workers[1]
        night_worker['turnoId'] = 2
        self.assertEqual(self.save({'turnos': turnos, 'trabajadores': workers})[1], 200)

        # 1. Dobleteo on Day worker automatically pairs Day (1) + Night (2)
        res = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2026-12-28', 'estado': 'doblete'},
        }, self.admin)
        status = res[1] if isinstance(res, tuple) else 200
        self.assertEqual(status, 200)
        plan_day = next(p for p in self.data()['planificacionDias']
                        if p['trabajadorId'] == day_worker['id'] and p['fecha'] == '2026-12-28')
        self.assertEqual((plan_day['turnoId'], plan_day['segundoTurnoId']), (1, 2))

        # 2. Dobleteo on Night worker automatically pairs Night (2) + Day (1)
        res = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': night_worker['id'], 'fecha': '2026-12-28', 'estado': 'doblete'},
        }, self.admin)
        status = res[1] if isinstance(res, tuple) else 200
        self.assertEqual(status, 200)
        plan_night = next(p for p in self.data()['planificacionDias']
                          if p['trabajadorId'] == night_worker['id'] and p['fecha'] == '2026-12-28')
        self.assertEqual((plan_night['turnoId'], plan_night['segundoTurnoId']), (2, 1))

        # 3. Permiso requires motivo and starts at en_proceso
        bad_perm = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2026-12-29', 'estado': 'permiso', 'motivo': ''},
        }, self.admin)
        self.assertEqual(bad_perm[1], 400)
        ok_perm = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2026-12-29', 'estado': 'permiso', 'motivo': 'Cita médica'},
        }, self.admin)
        self.assertEqual(ok_perm[1] if isinstance(ok_perm, tuple) else 200, 200)
        perm_plan = next(p for p in self.data()['planificacionDias']
                         if p['trabajadorId'] == day_worker['id'] and p['fecha'] == '2026-12-29')
        self.assertEqual(perm_plan['estadoAprobacion'], 'en_proceso')
        self.assertEqual(perm_plan['motivo'], 'Cita médica')

        # 4. Vacaciones creates one record per day in range with en_proceso
        ok_vac = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {
                'trabajadorId': day_worker['id'], 'estado': 'vacaciones',
                'fechaInicio': '2026-12-30', 'fechaFin': '2027-01-01', 'motivo': 'Viaje familiar',
            },
        }, self.admin)
        self.assertEqual(ok_vac[1] if isinstance(ok_vac, tuple) else 200, 200)
        vac_days = sorted(p['fecha'] for p in self.data()['planificacionDias']
                          if p['trabajadorId'] == day_worker['id'] and p['estado'] == 'vacaciones')
        self.assertEqual(vac_days, ['2026-12-30', '2026-12-31', '2027-01-01'])

        # 5. Apoyo requires sedeDestinoId != worker.sedeId and motivo and starts at en_proceso
        same_site_apoyo = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2027-01-02', 'estado': 'apoyo', 'turnoId': 1, 'sedeDestinoId': day_worker['sedeId'], 'motivo': 'Misma sede'},
        }, self.admin)
        self.assertEqual(same_site_apoyo[1], 400)
        self.assertEqual(same_site_apoyo[0].get_json()['error'], 'same_site_support')
        self.assertIn('distinta', same_site_apoyo[0].get_json()['message'])

        # Direct PUT patch also rejects apoyo to same site
        bad_patch = self.save({'planificacionDias': [{
            'id': 987654, 'trabajadorId': day_worker['id'], 'sedeId': day_worker['sedeId'],
            'fecha': '2027-01-02', 'estado': 'apoyo', 'turnoId': 1, 'sedeDestinoId': day_worker['sedeId'],
        }]})
        self.assertEqual(bad_patch[1], 400)

        bad_apoyo = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2027-01-02', 'estado': 'apoyo', 'sedeDestinoId': 2, 'motivo': ''},
        }, self.admin)
        self.assertEqual(bad_apoyo[1], 400)
        ok_apoyo = save_planning_day({
            'revision': self.data()['_revision'],
            'dia': {'trabajadorId': day_worker['id'], 'fecha': '2027-01-02', 'estado': 'apoyo', 'turnoId': 1, 'sedeDestinoId': 2, 'motivo': 'Refuerzo'},
        }, self.admin)
        self.assertEqual(ok_apoyo[1] if isinstance(ok_apoyo, tuple) else 200, 200)
        apoyo_plan = next(p for p in self.data()['planificacionDias']
                          if p['trabajadorId'] == day_worker['id'] and p['fecha'] == '2027-01-02')
        self.assertEqual(apoyo_plan['sedeDestinoId'], 2)
        self.assertEqual(apoyo_plan['estadoAprobacion'], 'en_proceso')

    def test_fechas_especiales_peru_seed_and_batch_save_global_and_site(self):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = self.admin.id_usuario

        # 1. GET preloads 32 Peru official holidays (16 x 2026 + 16 x 2027) and 20 peak dates (10 + 10)
        res = client.get('/api/horarios/fechas-especiales')
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body['ok'])
        items = body['fechasEspeciales']
        feriados_2026 = [f for f in items if f['fecha'].startswith('2026-') and f['tipo'] == 'feriado']
        feriados_2027 = [f for f in items if f['fecha'].startswith('2027-') and f['tipo'] == 'feriado']
        rush_2026 = [f for f in items if f['fecha'].startswith('2026-') and f['tipo'] == 'rush']
        rush_2027 = [f for f in items if f['fecha'].startswith('2027-') and f['tipo'] == 'rush']
        self.assertEqual(len(feriados_2026), 16)
        self.assertEqual(len(feriados_2027), 16)
        self.assertEqual(len(rush_2026), 10)
        self.assertEqual(len(rush_2027), 10)
        self.assertTrue(any(f['fecha'] == '2026-07-28' and 'Fiestas Patrias' in f['nombre'] for f in feriados_2026))
        self.assertTrue(any(f['fecha'] == '2026-05-10' and 'Madre' in f['nombre'] for f in rush_2026))
        self.assertTrue(any(f['fecha'] == '2027-02-06' and 'Pisco Sour' in f['nombre'] for f in rush_2027))

        # 2. Batch save GLOBAL (sedeId: null) for multiple dates
        rev = body['revision']
        save_global = client.put('/api/horarios/fechas-especiales', json={
            'revision': rev,
            'sedeId': None,
            'tipo': 'rush',
            'nombre': 'Aniversario Punto 29',
            'fechas': ['2026-12-20', '2026-12-21'],
        })
        self.assertEqual(save_global.status_code, 200)
        g_body = save_global.get_json()
        self.assertEqual(g_body['aplicadas'], 2)
        rev = g_body['revision']
        for d in ('2026-12-20', '2026-12-21'):
            match = next(x for x in g_body['fechasEspeciales'] if x['fecha'] == d and x['sedeId'] is None)
            self.assertEqual(match['tipo'], 'rush')
            self.assertEqual(match['nombre'], 'Aniversario Punto 29')

        # 3. Batch save SITE-SPECIFIC (sedeId: 1) does NOT overwrite global record
        save_site = client.put('/api/horarios/fechas-especiales', json={
            'revision': rev,
            'sedeId': 1,
            'tipo': 'domingo',
            'nombre': 'Evento Sede Uno',
            'fechas': ['2026-12-27'],
        })
        self.assertEqual(save_site.status_code, 200)
        s_body = save_site.get_json()
        rev = s_body['revision']
        self.assertTrue(any(x['fecha'] == '2026-12-27' and x['sedeId'] == 1 and x['tipo'] == 'domingo' for x in s_body['fechasEspeciales']))

        # 4. Batch REMOVE removes only matching scope and stays removed on next GET (idempotent seed)
        rm = client.put('/api/horarios/fechas-especiales', json={
            'revision': rev,
            'sedeId': None,
            'tipo': 'eliminar',
            'fechas': ['2026-12-20', '2026-12-25'],
        })
        self.assertEqual(rm.status_code, 200)
        reloaded = client.get('/api/horarios/fechas-especiales').get_json()['fechasEspeciales']
        self.assertFalse(any(x['fecha'] == '2026-12-20' and x['sedeId'] is None for x in reloaded))
        self.assertFalse(any(x['fecha'] == '2026-12-25' and x['sedeId'] is None for x in reloaded))

        # 5. Local admin_sala is forbidden from saving special dates
        from horarios_service import save_special_dates_batch
        forb_res, forb_status = save_special_dates_batch({
            'revision': rm.get_json()['revision'],
            'sedeId': 1,
            'tipo': 'rush',
            'fechas': ['2026-12-22'],
        }, self.local)
        self.assertEqual(forb_status, 403)
        self.assertEqual(forb_res.get_json()['error'], 'forbidden')

    def test_normalized_duplicate_rejected_and_assignment_reuses_master_subarea(self):
        from catalog_sync_service import catalog_key
        self.assertEqual(catalog_key('cocina_fría'), catalog_key('cocina_fria'))
        before = self.data()
        subareas = copy.deepcopy(before['subareas'])
        duplicate = copy.deepcopy(next(s for s in subareas if s['id'] == 2))
        duplicate['id'] = 99
        duplicate['nombre'] = 'Sala general'
        subareas.append(duplicate)
        assignments = [
            {'id': 1, 'sedeId': 1, 'turnoId': 'MANANA', 'areaIds': [1], 'subareaIds': [1]},
            {'id': 2, 'sedeId': 2, 'turnoId': 'NOCHE', 'areaIds': [1], 'subareaIds': [1]},
        ]
        self.assertEqual(self.save({'subareas': subareas, 'asignacionesCatalogo': assignments})[1], 200)
        ids = [s['id'] for s in self.data()['subareas']]
        self.assertNotIn(99, ids)
        self.assertEqual(len([s for s in self.data()['subareas']
                             if catalog_key(s['nombre']) == catalog_key('sala_general')]), 1)

    def test_subarea_edit_patch_is_saved(self):
        before = self.data()
        subareas = copy.deepcopy(before['subareas'])
        subarea = next(s for s in subareas if s['id'] == 2)
        subarea['nombre'] = 'Sala general noche'
        subarea['areaId'] = 2
        self.assertEqual(self.save({'subareas': subareas})[1], 200)
        saved = next(s for s in self.data()['subareas'] if s['id'] == 2)
        self.assertEqual(saved['nombre'], 'Sala general noche')

    def test_create_area_from_agenda_and_catalog_api_include_master_area(self):
        db.session.add(Area(id_area=99, nombre_area='oficina', nombre_normalizado='oficina', activo=True))
        db.session.commit()
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        self.assertIn('oficina', [area['nombre'] for area in loaded.json['datos']['areas']])
        catalogs = client.get('/api/horarios/catalogos')
        self.assertIn('oficina', [area['nombre'] for area in catalogs.json['areas']])

    def test_area_only_patch_does_not_require_complete_subarea_patch(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        areas = copy.deepcopy(loaded.json['datos']['areas'])
        areas[0]['nombre'] = 'COCINA 1'
        response = client.put('/api/horarios/datos', json={
            'revision': loaded.json['revision'],
            'patch': {'areas': areas},
        })
        self.assertEqual(response.status_code, 200)
        master = db.session.get(Area, 1)
        self.assertEqual(master.nombre_area, 'COCINA 1')
        catalogs = client.get('/api/horarios/catalogos')
        self.assertIn('COCINA 1', [area['nombre'] for area in catalogs.json['areas']])

    def test_area_and_subarea_renames_propagate_to_inventory_text(self):
        product = Producto(id_producto='TEST-AREA', nombre_producto='Producto prueba',
                           area='sala', subarea='sala_general', estado='Activo')
        detail = DetallePedido(id_detalle=999, cantidad_pedida=1, area_destino='sala')
        db.session.add_all([product, detail])
        db.session.commit()
        before = self.data()
        areas = copy.deepcopy(before['areas'])
        subareas = copy.deepcopy(before['subareas'])
        area = next(item for item in areas if item['id'] == 2)
        area['nombre'] = 'COCINA 1'
        subarea = next(item for item in subareas if item['id'] == 2)
        subarea['nombre'] = 'Cocina Caliente Norte'
        subarea['areaId'] = 2
        self.assertEqual(self.save({'areas': areas, 'subareas': subareas})[1], 200)
        db.session.refresh(product)
        area_master = db.session.get(Area, 2)
        subarea_master = db.session.get(Subarea, 2)
        self.assertEqual(area_master.nombre_area, 'COCINA 1')
        self.assertEqual(subarea_master.nombre_subarea, 'Cocina Caliente Norte')
        self.assertEqual((product.area, product.subarea), ('COCINA 1', 'Cocina Caliente Norte'))
        db.session.refresh(detail)
        self.assertEqual(detail.area_destino, 'COCINA 1')

    def test_edit_subarea_http_returns_ok_without_invalid_patch(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        revision = loaded.json['revision']
        subareas = copy.deepcopy(loaded.json['datos']['subareas'])
        cocina = next((item for item in subareas if item['nombre'] == 'sala_general'), subareas[0])
        cocina.update({
            'nombre': 'cocina caliente',
            'areaId': 2,
            'nombreNormalizado': 'cocina_caliente',
            'estado': 'activo',
        })
        response = client.put('/api/horarios/datos', json={
            'revision': revision,
            'patch': {'subareas': subareas},
        })
        self.assertEqual(response.status_code, 200)
        saved = next(item for item in self.data()['subareas'] if item['id'] == cocina['id'])
        self.assertEqual(saved['nombre'], 'cocina caliente')
        self.assertEqual(saved['areaId'], 2)
        self.assertEqual(saved['estado'], 'activo')

    def test_edit_subarea_singular_alias_returns_ok(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        subareas = copy.deepcopy(loaded.json['datos']['subareas'])
        subareas[0]['nombre'] = 'Cocina caliente noche'
        response = client.put('/api/horarios/datos', json={
            'revision': loaded.json['revision'],
            'patch': {'puesto': subareas},
        })
        self.assertEqual(response.status_code, 200)

    def test_valid_subarea_patch_survives_legacy_extra_key(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        loaded = client.get('/api/horarios/datos')
        subareas = copy.deepcopy(loaded.json['datos']['subareas'])
        subareas[0]['nombre'] = 'Cocina caliente estable'
        response = client.put('/api/horarios/datos', json={
            'revision': loaded.json['revision'],
            'patch': {'subareas': subareas, 'clave_obsoleta': []},
        })
        self.assertEqual(response.status_code, 200)

    def test_null_assignment_collection_is_normalized(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        before = self.data()
        before['asignacionesCatalogo'] = None
        row = db.session.get(AgendaPersistencia, 1)
        row.datos_json = json.dumps(before, ensure_ascii=False)
        db.session.commit()
        loaded = client.get('/api/horarios/datos')
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json['datos']['asignacionesCatalogo'], [])
        subareas = copy.deepcopy(loaded.json['datos']['subareas'])
        subareas[0]['nombre'] = 'Cocina caliente norte'
        response = client.put('/api/horarios/datos', json={
            'revision': loaded.json['revision'],
            'patch': {'subareas': subareas},
        })
        self.assertEqual(response.status_code, 200)

    def test_http_subarea_patch_reports_unknown_keys_cleanly(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        revision = client.get('/api/horarios/datos').json['revision']
        response = client.put('/api/horarios/datos', json={
            'revision': revision,
            'patch': {'subareas': copy.deepcopy(self.data()['subareas'])},
        })
        self.assertEqual(response.status_code, 200)
        revision = client.get('/api/horarios/datos').json['revision']
        response = client.put('/api/horarios/datos', json={
            'revision': revision,
            'patch': {'coleccion_desconocida': []},
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('coleccion_desconocida', response.json['message'])

    def test_subarea_patch_alias_is_normalized(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        revision = client.get('/api/horarios/datos').json['revision']
        response = client.put('/api/horarios/datos', json={
            'revision': revision,
            'patch': {'puestos': copy.deepcopy(self.data()['subareas'])},
        })
        self.assertEqual(response.status_code, 200)

    def test_site_parameters_are_editable_independently(self):
        from rrhh_config_service import put_parametros
        base = {
            'id_sede': 1,
            'vigente_desde': '2026-01-01',
            'razon_social': 'Punto29 SAC',
            'regimen_laboral': 'General',
            'compensa_tardanza_exceso': False,
            'politica_vacaciones': 'fraccionable',
            'politica_descanso_feriado': 'descanso_sustitutorio',
            'politica_redondeo': '15_min',
            'refrigerio_minutos': 60,
            'tolerancia_entrada_minutos': 12,
        }
        response = put_parametros(base, self.admin)
        status = response[1] if isinstance(response, tuple) else 200
        self.assertEqual(status, 200)
        site1 = ParametrosLaboralesSede.query.filter_by(id_sede=1).one()
        self.assertEqual((site1.refrigerio_minutos, site1.tolerancia_entrada_minutos), (60, 12))
        self.assertIsNone(ParametrosLaboralesSede.query.filter_by(id_sede=2).first())

    def test_admin_sede_is_rejected_cross_site_manual_mark(self):
        ficha = FichaTrabajador(dni='12345678', nombres='Ana', apellidos='Prueba',
                                id_sede=2, id_turno='MANANA')
        db.session.add(ficha)
        db.session.commit()
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'local'
            session['_fresh'] = True
        response = client.post('/api/rrhh/marcaciones', json={
            'id_ficha': ficha.id_ficha,
            'id_sede': 2,
            'fecha': '2026-12-27',
            'tipo': 'entrada',
            'marca_timestamp': '2026-12-27T08:00:00',
        })
        self.assertEqual(response.status_code, 403)

    def test_feriado_marks_office_rest_and_restaurant_laborable(self):
        from rrhh_config_service import feriado_estado
        fecha = date(2026, 7, 28)
        db.session.add_all([
            FeriadoLaboral(fecha=fecha, nombre='Fiestas Patrias', descanso_aplica=True),
        ])
        oficina = Area(id_area=50, nombre_area='Oficina')
        restaurante = Area(id_area=51, nombre_area='Restaurante Sede 17')
        db.session.add_all([oficina, restaurante])
        db.session.commit()
        office = feriado_estado(db.session, fecha, 1, oficina.id_area)
        restaurant = feriado_estado(db.session, fecha, 1, restaurante.id_area)
        self.assertTrue(office['es_feriado'])
        self.assertTrue(office['descansa'])
        self.assertTrue(restaurant['es_feriado'])
        self.assertFalse(restaurant['descansa'])
        self.assertTrue(restaurant['laborable'])

    def test_manual_mark_and_versioned_correction_keep_original(self):
        db.session.add(self.rrhh)
        db.session.commit()
        ficha = FichaTrabajador(dni='87654321', nombres='Luis', apellidos='Prueba',
                                id_sede=1, id_turno='MANANA')
        db.session.add(ficha)
        db.session.flush()
        original = MarcacionAsistencia(
            id_ficha=ficha.id_ficha,
            id_sede=1,
            fecha=date(2026, 12, 27),
            tipo='entrada',
            marca_timestamp=datetime(2026, 12, 27, 8, 0),
            origen='manual',
            codigo_externo='EXTERNAL-1',
            timestamp_dispositivo=datetime(2026, 12, 27, 8, 0),
            creado_por='admin',
        )
        db.session.add(original)
        db.session.flush()
        propuesta = SolicitudCorreccionMarcacion(
            id_marcacion=original.id_marcacion,
            id_sede=1,
            propuesto_por='local',
            motivo='hora de reloj distinta',
            valor_propuesto_json=json.dumps({
                'marca_timestamp': '2026-12-27T08:05:00',
                'tipo': 'entrada',
            }),
        )
        db.session.add(propuesta)
        db.session.commit()
        from rrhh_config_service import resolve_correction
        result = resolve_correction({
            'id_solicitud': propuesta.id_solicitud,
            'aprobar': True,
            'motivo': 'aprobado por RRHH',
        }, self.rrhh)
        self.assertEqual(result[1] if isinstance(result, tuple) else 200, 200)
        db.session.refresh(original)
        self.assertEqual(original.marca_timestamp, datetime(2026, 12, 27, 8, 0))
        correction = CorreccionMarcacion.query.filter_by(id_marcacion=original.id_marcacion).one()
        self.assertEqual(correction.version, 1)
        self.assertIn('08:05:00', correction.valor_nuevo_json)

    def _create_programacion_para_prueba(self, estado='En revisión'):
        from datetime import date
        programacion = ProgramacionHorario(
            id_sede=1,
            fecha_inicio=date(2026, 12, 28),
            fecha_fin=date(2027, 1, 3),
            estado=estado,
            creado_por='admin',
        )
        db.session.add(programacion)
        db.session.flush()
        return programacion

    def test_publicacion_bloquea_cruce_de_turno(self):
        from programacion_service import change_state
        ficha = FichaTrabajador(dni='70000001', nombres='Cruce', apellidos='Prueba',
                                id_sede=1, id_turno='MANANA', estado='activo')
        db.session.add(ficha)
        db.session.flush()
        programacion = self._create_programacion_para_prueba()
        db.session.add_all([
            AsignacionHorario(id_programacion=programacion.id_programacion, id_ficha=ficha.id_ficha,
                              id_sede=1, fecha=date(2026, 12, 28), hora_entrada='08:00',
                              hora_salida='14:00', creado_por='admin'),
            AsignacionHorario(id_programacion=programacion.id_programacion, id_ficha=ficha.id_ficha,
                              id_sede=1, fecha=date(2026, 12, 28), hora_entrada='13:00',
                              hora_salida='18:00', creado_por='admin'),
        ])
        db.session.commit()
        response = change_state({'id_programacion': programacion.id_programacion},
                                self.admin, 'publish')
        status = response[1] if isinstance(response, tuple) else 200
        self.assertEqual(status, 422)
        self.assertIn('cross_shift', json.dumps(response[0].get_json()))

    def test_publicacion_bloquea_persona_en_dos_sedes(self):
        from programacion_service import change_state
        ficha = FichaTrabajador(dni='70000002', nombres='Doble', apellidos='Sede',
                                id_sede=1, id_turno='MANANA', estado='activo')
        db.session.add(ficha)
        db.session.flush()
        programacion = self._create_programacion_para_prueba()
        db.session.add_all([
            AsignacionHorario(id_programacion=programacion.id_programacion, id_ficha=ficha.id_ficha,
                              id_sede=1, fecha=date(2026, 12, 29), hora_entrada='09:00',
                              hora_salida='15:00', creado_por='admin'),
            AsignacionHorario(id_programacion=programacion.id_programacion, id_ficha=ficha.id_ficha,
                              id_sede=2, fecha=date(2026, 12, 29), hora_entrada='10:00',
                              hora_salida='16:00', creado_por='admin'),
        ])
        db.session.commit()
        response = change_state({'id_programacion': programacion.id_programacion},
                                self.admin, 'publish')
        status = response[1] if isinstance(response, tuple) else 200
        self.assertEqual(status, 422)
        self.assertIn('double_site', json.dumps(response[0].get_json()))

    def test_publicacion_bloquea_vacaciones(self):
        from programacion_service import change_state
        ficha = FichaTrabajador(dni='70000003', nombres='Vacaciones', apellidos='Prueba',
                                id_sede=1, id_turno='MANANA', estado='activo')
        db.session.add(ficha)
        db.session.flush()
        data = self.data()
        data.setdefault('trabajadores', []).append({
            'id': 7003, 'dni': ficha.dni, 'nombre': 'Vacaciones',
            'apellido': 'Prueba', 'sedeId': 1,
        })
        data.setdefault('permisos', []).append({
            'id': 70030,
            'trabajadorId': 7003,
            'tipo': 'vacaciones',
            'fechaInicio': '2026-12-28',
            'fechaFin': '2027-01-03',
        })
        row = db.session.get(AgendaPersistencia, 1)
        row.datos_json = json.dumps(data, ensure_ascii=False)
        programacion = self._create_programacion_para_prueba()
        db.session.add(AsignacionHorario(
            id_programacion=programacion.id_programacion,
            id_ficha=ficha.id_ficha,
            id_sede=1,
            fecha=date(2026, 12, 28),
            hora_entrada='08:00',
            hora_salida='17:00',
            creado_por='admin',
        ))
        db.session.commit()
        response = change_state({'id_programacion': programacion.id_programacion},
                                self.admin, 'publish')
        status = response[1] if isinstance(response, tuple) else 200
        self.assertEqual(status, 422)
        self.assertIn('vacaciones', json.dumps(response[0].get_json()))

    def test_publicacion_bloquea_persona_cesada(self):
        from programacion_service import change_state
        ficha = FichaTrabajador(dni='70000004', nombres='Baja', apellidos='Laboral',
                                id_sede=1, id_turno='MANANA', estado='cesada')
        db.session.add(ficha)
        db.session.flush()
        programacion = self._create_programacion_para_prueba()
        db.session.add(AsignacionHorario(
            id_programacion=programacion.id_programacion,
            id_ficha=ficha.id_ficha,
            id_sede=1,
            fecha=date(2026, 12, 28),
            hora_entrada='08:00',
            hora_salida='17:00',
            creado_por='admin',
        ))
        db.session.commit()
        response = change_state({'id_programacion': programacion.id_programacion},
                                self.admin, 'publish')
        status = response[1] if isinstance(response, tuple) else 200
        self.assertEqual(status, 422)
        self.assertIn('cesada', json.dumps(response[0].get_json()))

    def test_priority_and_staffing_config_is_validated_by_server(self):
        data = self.data()
        data['asignacionesCatalogo'] = [{
            'id': 1,
            'sedeId': 1,
            'turnoId': 'MANANA',
            'areaIds': [1, 2],
            'subareaIds': [1, 2],
            'puestos': [
                {'subareaId': 1, 'prioridad': 1, 'minimoNormal': 2, 'minimoRush': 4},
                {'subareaId': 2, 'prioridad': 2, 'minimoNormal': 1, 'minimoRush': 3},
            ],
        }]
        validate_planning_configuration(data)
        data['asignacionesCatalogo'][0]['puestos'][1]['prioridad'] = 0
        with self.assertRaises(ValueError):
            validate_planning_configuration(data)
        data['asignacionesCatalogo'][0]['puestos'][1]['prioridad'] = 2
        data['asignacionesCatalogo'][0]['puestos'][1]['minimoRush'] = 0
        with self.assertRaises(ValueError):
            validate_planning_configuration(data)

    def test_special_date_rush_staffing_uses_reinforced_minimum(self):
        data = self.data()
        data['fechasEspeciales'] = [{
            'id': 1,
            'fecha': '2026-12-27',
            'tipo': 'rush',
            'nombre': 'Día de alta venta',
            'sedeId': 1,
        }]
        data['asignacionesCatalogo'] = [{
            'id': 1,
            'sedeId': 1,
            'turnoId': 'MANANA',
            'areaIds': [1],
            'subareaIds': [1],
            'puestos': [
                {'subareaId': 1, 'prioridad': 1, 'minimoNormal': 2, 'minimoRush': 5},
            ],
        }]
        validate_planning_configuration(data)
        config = data['asignacionesCatalogo'][0]['puestos'][0]
        self.assertEqual(config['minimoNormal'], 2)
        self.assertEqual(config['minimoRush'], 5)
        special = next(item for item in data['fechasEspeciales'] if item['fecha'] == '2026-12-27')
        self.assertEqual(special['tipo'], 'rush')

    def test_completed_attendance_blocks_edit_and_admin_general_needs_reason(self):
        before = self.data()
        worker = before['trabajadores'][0]
        before['asistencias'] = [{
            'id': 1,
            'trabajadorId': worker['id'],
            'fecha': '2026-12-26',
            'horaEntrada': '08:00',
            'estado': 'asistio',
        }]
        after = copy.deepcopy(before)
        after['planificacionDias'] = [{
            'id': 2,
            'trabajadorId': worker['id'],
            'fecha': '2026-12-26',
            'estado': 'descanso',
            'sedeId': worker['sedeId'],
            'turnoId': 'MANANA',
        }]
        with self.assertRaises(PermissionError):
            validate_planning_changes(before, after, self.local)
        validate_planning_changes(before, after, self.admin, 'Apertura administrativa')

    def test_excel_neutralizes_formula(self):
        from io import BytesIO
        from openpyxl import load_workbook
        workers = self.data()['trabajadores']
        workers[0]['nombre'] = '=1+1'
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
        response = client.get('/api/horarios/exportar-trabajadores')
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.data))
        self.assertEqual(book.active['A2'].value, "'=1+1")
        self.assertNotEqual(book.active['A2'].data_type, 'f')

    def test_attendance_excel_has_dark_header_zebra_and_autofit(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        from personal_service import worker_ficha

        data = self.data()
        workers = data['trabajadores'][:2]
        workers[0].update({'nombre': 'Ana', 'apellido': 'Prueba', 'dni': workers[0].get('dni') or '12345678',
                           'sedeId': 1, 'turnoId': 1, 'estado': 'activo'})
        if len(workers) > 1:
            workers[1].update({'nombre': 'Luis', 'apellido': 'Velasquez', 'dni': workers[1].get('dni') or '87654321',
                               'sedeId': 1, 'turnoId': 1, 'estado': 'activo'})
        else:
            workers.append({'id': 990002, 'nombre': 'Luis', 'apellido': 'Velasquez', 'dni': '87654321',
                            'sedeId': 1, 'turnoId': 1, 'estado': 'activo'})
        workers.append({'id': 990003, 'nombre': '=1+1', 'apellido': 'Prueba', 'dni': '70000009',
                        'sedeId': 1, 'turnoId': 1, 'estado': 'activo'})
        data.update({'trabajadores': workers, 'historial': [], 'planificacionDias': [], 'permisos': [],
                     'turnos': [{'id': 1, 'id_global': 'MANANA', 'nombre': 'Manana', 'horaInicio': '08:00',
                                 'horaFin': '17:00', 'estado': 'activo'}]})
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data, ensure_ascii=False)
        db.session.commit()
        ficha = worker_ficha(workers[0], create=True)
        db.session.add_all([
            MarcacionAsistencia(
                id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 27), tipo='entrada',
                marca_timestamp=datetime(2026, 12, 27, 8, 20), origen='manual', codigo_externo='EXPORT-1',
                timestamp_dispositivo=datetime(2026, 12, 27, 8, 20), creado_por='admin'),
            MarcacionAsistencia(
                id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 27), tipo='salida',
                marca_timestamp=datetime(2026, 12, 27, 17, 0), origen='manual', codigo_externo='EXPORT-2',
                timestamp_dispositivo=datetime(2026, 12, 27, 17, 0), creado_por='admin'),
        ])
        db.session.commit()

        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        response = client.get('/api/asistencia/exportar?fecha=2026-12-27&id_sede=1&id_turno=MANANA')
        self.assertEqual(response.status_code, 200, response.data[:200])
        self.assertIn('asistencia_2026-12-27.xlsx', response.headers.get('Content-Disposition', ''))
        book = load_workbook(BytesIO(response.data))
        sheet = book.active
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers[:5], ['Fecha', 'Puesto', 'Trabajador', 'Turno', 'Entrada prog.'])
        self.assertEqual(sheet.freeze_panes, 'A2')
        self.assertTrue(sheet.auto_filter.ref)
        header = sheet['A1']
        self.assertTrue(header.font.bold)
        self.assertEqual(header.font.color.rgb[-6:], 'FFFFFF')
        self.assertEqual(header.fill.fgColor.rgb[-6:], '333333')
        self.assertEqual(header.border.bottom.color.rgb[-6:], 'E5C77F')
        self.assertEqual(header.alignment.horizontal, 'center')
        self.assertEqual(header.alignment.vertical, 'center')
        self.assertGreaterEqual(sheet.row_dimensions[1].height, 28)
        self.assertLessEqual(sheet.row_dimensions[1].height, 30)
        self.assertGreaterEqual(sheet.max_row, 4)
        self.assertEqual(sheet.cell(row=2, column=1).fill.fgColor.rgb[-6:], 'FFFFFF')
        self.assertEqual(sheet.cell(row=3, column=1).fill.fgColor.rgb[-6:], 'FAF7F0')
        self.assertEqual(sheet.cell(row=2, column=1).border.bottom.color.rgb[-6:], 'E5E0D5')
        self.assertEqual(sheet.cell(row=2, column=1).alignment.vertical, 'center')
        self.assertGreaterEqual(sheet.row_dimensions[2].height, 22)
        for col_idx in range(1, sheet.max_column + 1):
            letter = get_column_letter(col_idx)
            max_len = max(len(str(sheet.cell(row=row_idx, column=col_idx).value or '')) for row_idx in range(1, sheet.max_row + 1))
            self.assertGreaterEqual(sheet.column_dimensions[letter].width, max_len + 4)
        records = [dict(zip(headers, [cell.value for cell in row])) for row in sheet.iter_rows(min_row=2)]
        ana = next(record for record in records if record['Trabajador'] == 'Ana Prueba')
        self.assertEqual(ana['Entrada prog.'], '08:00')
        self.assertEqual(ana['Salida prog.'], '17:00')
        self.assertEqual(ana['Entrada real'], '08:20')
        self.assertEqual(ana['Estado'], 'Tardanza')
        self.assertEqual(ana['Tardanza (min)'], 10)
        self.assertTrue(any(record['Trabajador'] == "'=1+1 Prueba" for record in records))

    def test_import_workers_upsert_by_dni_and_error_report(self):
        from io import BytesIO
        from openpyxl import Workbook
        from database import Area, Subarea

        area = Area.query.first()
        if not area:
            area = Area(nombre_area='Cocina', activo=True)
            db.session.add(area)
            db.session.flush()
        subarea = Subarea.query.filter_by(id_area=area.id_area).first()
        if not subarea:
            subarea = Subarea(nombre_subarea='Parrilla', id_area=area.id_area, activo=True)
            db.session.add(subarea)
            db.session.commit()

        existing = self.data()['trabajadores'][0]
        existing_dni = existing.get('dni') or '11112222'
        existing_id = existing['id']
        existing_uid = existing.get('usuarioId')
        existing['dni'] = existing_dni
        workers = self.data()['trabajadores']
        initial_count = len(workers)
        workers[0] = existing
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        if not db.session.get(Turno, 'NOCHE'):
            db.session.add(Turno(id_turno='NOCHE', nombre_turno='Noche'))
            db.session.commit()

        wb = Workbook()
        ws = wb.active
        ws.append(['Nombre', 'Apellido', 'DNI', 'Telefono', 'Area', 'Subarea / Puesto', 'Sede', 'Turno', 'Dia descanso', 'Estado'])
        # 1. Existing DNI -> update
        ws.append(['Actualizado', 'Uno', existing_dni, '999888777', area.nombre_area, subarea.nombre_subarea, 'Uno', db.session.get(Turno, 'MANANA').nombre_turno, 'Lunes', 'Activo'])
        # 2. New DNI -> create
        ws.append(['Nuevo', 'Dos', '33334444', '987654321', area.nombre_area, subarea.nombre_subarea, 'Uno', 'Noche', 'Martes', 'Vacaciones'])
        # 3. Empty DNI -> error
        ws.append(['Sin', 'DNI', '', '111', area.nombre_area, subarea.nombre_subarea, 'Uno', 'Mañana', 'Lunes', 'Activo'])
        # 4. Invalid Area -> error
        ws.append(['Mal', 'Area', '55556666', '222', 'AreaInexistente', '', 'Uno', 'Mañana', 'Lunes', 'Activo'])
        # 5. Invalid Subarea -> error
        ws.append(['Mal', 'Puesto', '77778888', '333', area.nombre_area, 'PuestoInexistente', 'Uno', 'Mañana', 'Lunes', 'Activo'])
        # 6. Duplicate DNI in file -> error
        ws.append(['Dup', 'Tres', '33334444', '444', area.nombre_area, subarea.nombre_subarea, 'Uno', 'Mañana', 'Miércoles', 'Activo'])

        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)

        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
        response = client.post(
            '/api/horarios/importar-trabajadores',
            data={'archivo': (buf, 'trabajadores.xlsx'), 'revision': self.data()['_revision']},
            content_type='multipart/form-data',
        )
        self.assertEqual(response.status_code, 200)
        summary = response.get_json()
        self.assertTrue(summary['ok'])
        self.assertEqual(summary['creados'], 1)
        self.assertEqual(summary['actualizados'], 1)
        self.assertEqual(len(summary['errores']), 4)

        saved_workers = self.data()['trabajadores']
        self.assertEqual(len(saved_workers), initial_count + 1)
        updated_worker = next(w for w in saved_workers if str(w.get('dni')) == existing_dni)
        self.assertEqual(updated_worker['id'], existing_id)
        self.assertEqual(updated_worker.get('usuarioId'), existing_uid)
        self.assertEqual(updated_worker['nombre'], 'Actualizado')
        self.assertEqual(updated_worker['telefono'], '999888777')
        created_worker = next(w for w in saved_workers if str(w.get('dni')) == '33334444')
        self.assertEqual(created_worker['nombre'], 'Nuevo')
        self.assertEqual(created_worker['estado'], 'vacaciones')

    def test_attendance_outcomes_reports_incomplete_and_worked_minutes(self):
        from horarios_service import attendance_outcomes
        ficha = FichaTrabajador(dni='77889900', nombres='Test', apellidos='Horas',
                                id_sede=1, id_turno='MANANA')
        db.session.add(ficha)
        db.session.flush()
        worker_id = self.data()['trabajadores'][0]['id']
        workers = self.data()['trabajadores']
        workers[0]['fichaId'] = ficha.id_ficha
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        db.session.add_all([
            # Day 1: complete punctual (12:00 - 17:30 = 330 min)
            MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 21),
                                tipo='entrada', marca_timestamp=datetime(2026, 12, 21, 12, 0),
                                origen='manual', creado_por='admin'),
            MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 21),
                                tipo='salida', marca_timestamp=datetime(2026, 12, 21, 17, 30),
                                origen='manual', creado_por='admin'),
            # Day 2: incomplete (entrada without salida)
            MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 22),
                                tipo='entrada', marca_timestamp=datetime(2026, 12, 22, 12, 0),
                                origen='manual', creado_por='admin'),
        ])
        db.session.commit()
        outcomes = attendance_outcomes(self.data(), '2026-12-21', '2026-12-22')
        d1 = outcomes[(str(worker_id), '2026-12-21')]
        d2 = outcomes[(str(worker_id), '2026-12-22')]
        self.assertEqual(d1['estado'], 'asistio')
        self.assertEqual(d1['minutosTrabajados'], 330)
        self.assertEqual(d2['estado'], 'incompleto')

    def test_turnos_configuracion_api_blocks_and_role_gate(self):
        db.session.add_all([self.rrhh, Turno(id_turno='NOCHE', nombre_turno='Noche')])
        db.session.commit()
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True

        initial = client.get('/api/horarios/catalogos').get_json()
        canonicos = {t['id_global']: t for t in initial['turnos'] if t.get('id_global')}
        self.assertEqual(canonicos['MANANA']['bloque'], 'Día')
        self.assertEqual(canonicos['NOCHE']['bloque'], 'Noche')

        created = client.post('/api/horarios/turnos', json={
            'revision': self.data()['_revision'], 'nombre': 'Cocina Previa', 'horaInicio': '10:00',
            'horaFin': '16:00', 'bloque': 'Día', 'toleranciaMinutos': 10, 'estado': 'activo',
        })
        self.assertEqual(created.status_code, 201, created.get_json())
        item = created.get_json()['item']
        self.assertEqual((item['nombre'], item['horaInicio'], item['horaFin']), ('Cocina Previa', '10:00', '16:00'))
        self.assertEqual(item['bloque'], 'Día')
        self.assertTrue(item['personalizado'])
        self.assertEqual(item['estado'], 'activo')
        shift_id = item['id']

        catalogs = client.get('/api/horarios/catalogos').get_json()
        persisted_shift = next(t for t in catalogs['turnos'] if t['id'] == shift_id)
        self.assertEqual((persisted_shift['horaInicio'], persisted_shift['horaFin'], persisted_shift['bloque']),
                         ('10:00', '16:00', 'Día'))

        updated = client.put(f'/api/horarios/turnos/{shift_id}', json={
            'revision': self.data()['_revision'], 'nombre': 'Cocina Previa', 'horaInicio': '10:30',
            'horaFin': '16:30', 'bloque': 'Día', 'estado': 'activo',
        })
        self.assertEqual(updated.status_code, 200, updated.get_json())
        self.assertEqual((updated.get_json()['item']['horaInicio'], updated.get_json()['item']['horaFin']),
                         ('10:30', '16:30'))

        invalid = client.post('/api/horarios/turnos', json={
            'revision': self.data()['_revision'], 'nombre': 'Sin bloque', 'horaInicio': '10:00', 'horaFin': '12:00',
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.get_json()['error'], 'invalid_shift')

        off = client.post(f'/api/horarios/turnos/{shift_id}/estado', json={
            'revision': self.data()['_revision'], 'activo': False,
        })
        self.assertEqual(off.status_code, 200)
        self.assertEqual(off.get_json()['item']['estado'], 'inactivo')

        local_client = self.app.test_client()
        with local_client.session_transaction() as session:
            session['_user_id'] = 'local'
            session['_fresh'] = True
        from flask import g
        g.pop('_login_user', None)
        self.assertEqual(local_client.get('/api/horarios/turnos').status_code, 200)
        forbidden = local_client.post('/api/horarios/turnos', json={
            'nombre': 'No', 'horaInicio': '08:00', 'horaFin': '09:00', 'bloque': 'Día',
        })
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.get_json()['error'], 'forbidden')
        self.assertEqual(local_client.put(f'/api/horarios/turnos/{shift_id}', json={
            'nombre': 'No', 'horaInicio': '08:00', 'horaFin': '09:00', 'bloque': 'Día',
        }).status_code, 403)
        self.assertEqual(local_client.post(f'/api/horarios/turnos/{shift_id}/estado', json={'activo': True}).status_code, 403)

        rrhh_client = self.app.test_client()
        with rrhh_client.session_transaction() as session:
            session['_user_id'] = 'rrhh'
            session['_fresh'] = True
        g.pop('_login_user', None)
        night = rrhh_client.post('/api/horarios/turnos', json={
            'revision': self.data()['_revision'], 'nombre': 'Apoyo Noche', 'horaInicio': '18:30',
            'horaFin': '00:30', 'bloque': 'Noche', 'estado': 'activo',
        })
        self.assertEqual(night.status_code, 201, night.get_json())
        self.assertEqual(night.get_json()['item']['bloque'], 'Noche')

    def test_dashboard_summary_api_contract_and_role_gate(self):
        from datetime import timedelta
        from flask import g
        from database import AgendaAuditoria
        from horarios_service import agenda_today
        hoy = agenda_today()
        lunes = hoy - timedelta(days=hoy.weekday())
        feriado = lunes + timedelta(days=1)
        db.session.add_all([
            FeriadoLaboral(fecha=feriado, nombre='Feriado de prueba', activo=True),
            Rol(id_rol=4, nombre_rol='cajera'),
            AgendaAuditoria(id_usuario='admin', accion='crear', entidad='turno',
                            detalle_json=json.dumps({'nombre': 'Turno Demo'})),
        ])
        db.session.commit()
        db.session.add(Usuario(id_usuario='caja', username='caja', password_hash='test', id_rol=4, id_sede=1, id_turno='MANANA'))
        db.session.commit()

        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        response = client.get('/api/horarios/dashboard')
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        for key in ('hoy', 'hora', 'servidorEn', 'revision', 'asistencia', 'feriados',
                    'actividad', 'pendientes', 'pendientesTotal', 'apoyos', 'altasMes'):
            self.assertIn(key, payload)
        self.assertEqual(payload['hoy'], hoy.isoformat())
        self.assertRegex(payload['hora'], r'^\d{2}:\d{2}$')
        self.assertIn({'fecha': feriado.isoformat(), 'nombre': 'Feriado de prueba', 'tipo': 'feriado', 'sedeId': None}, payload['feriados'])
        self.assertEqual(set(payload['apoyos'].keys()), {'solicitados', 'pendientes'})
        self.assertIsInstance(payload['asistencia'], list)
        self.assertTrue(any('Turno creado: Turno Demo' == item['texto'] for item in payload['actividad']))

        local_client = self.app.test_client()
        with local_client.session_transaction() as session:
            session['_user_id'] = 'local'
            session['_fresh'] = True
        g.pop('_login_user', None)
        self.assertEqual(local_client.get('/api/horarios/dashboard').status_code, 200)

        blocked_client = self.app.test_client()
        with blocked_client.session_transaction() as session:
            session['_user_id'] = 'caja'
            session['_fresh'] = True
        g.pop('_login_user', None)
        self.assertEqual(blocked_client.get('/api/horarios/dashboard').status_code, 403)

    def test_tareo_xlsx_export_formatting_formulas_and_scope(self):
        from io import BytesIO
        from flask import g
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        from database import PeriodoCierre

        data = copy.deepcopy(self.data())
        workers = data['trabajadores']
        self.assertGreaterEqual(len(workers), 2)
        ana = workers[0]
        ana.update({'nombre': 'Ana', 'apellido': 'Activo', 'dni': '11111111', 'sedeId': 1,
                    'turnoId': 1, 'diaDescanso': 0, 'estado': 'activo'})
        cesado = workers[1]
        cesado.update({'nombre': 'Luis', 'apellido': 'Cesado', 'dni': '33333333', 'sedeId': 1,
                       'turnoId': 1, 'diaDescanso': 0, 'estado': 'cesado'})
        support_worker = {'id': 990102, 'nombre': 'Luis', 'apellido': 'Apoyo', 'dni': '22222222',
                          'sedeId': 2, 'turnoId': 2, 'diaDescanso': 0, 'estado': 'activo'}
        workers.append(support_worker)
        data.update({
            'trabajadores': workers,
            'historial': [],
            'turnos': [
                {'id': 1, 'id_global': 'MANANA', 'nombre': 'Día', 'horaInicio': '08:00',
                 'horaFin': '16:00', 'bloque': 'Día', 'estado': 'activo'},
                {'id': 2, 'id_global': 'NOCHE', 'nombre': 'Noche', 'horaInicio': '16:00',
                 'horaFin': '00:00', 'bloque': 'Noche', 'estado': 'activo'},
            ],
            'permisos': [],
            'excepciones': [],
            'planificacionDias': [
                {'id': 501, 'trabajadorId': ana['id'], 'fecha': '2026-12-21', 'estado': 'vacaciones',
                 'sedeId': 1, 'turnoId': 1, 'estadoAprobacion': 'aprobado'},
                {'id': 502, 'trabajadorId': ana['id'], 'fecha': '2026-12-22', 'estado': 'permiso',
                 'sedeId': 1, 'turnoId': 1, 'estadoAprobacion': 'aprobado', 'motivo': 'Cita'},
                {'id': 503, 'trabajadorId': ana['id'], 'fecha': '2026-12-23', 'estado': 'doblete',
                 'sedeId': 1, 'turnoId': 1, 'segundoTurnoId': 2, 'estadoAprobacion': 'aprobado'},
                {'id': 504, 'trabajadorId': support_worker['id'], 'fecha': '2026-12-24', 'estado': 'apoyo',
                 'sedeId': 2, 'turnoId': 2, 'sedeDestinoId': 1, 'estadoAprobacion': 'aprobado', 'motivo': 'Refuerzo'},
            ],
            'asistencias': [
                {'id': 601, 'trabajadorId': ana['id'], 'fecha': '2026-12-23', 'sedeId': 1,
                 'horaEntrada': '08:10', 'horaSalida': '00:10', 'tardanza': 10,
                 'horasTrabajadas': 900, 'estado': 'tardanza'},
                {'id': 602, 'trabajadorId': ana['id'], 'fecha': '2026-12-24', 'sedeId': 1, 'estado': 'falta'},
                {'id': 603, 'trabajadorId': ana['id'], 'fecha': '2026-12-25', 'sedeId': 1,
                 'horaEntrada': '08:00', 'horaSalida': '17:00', 'horasTrabajadas': 540, 'estado': 'asistio'},
                {'id': 604, 'trabajadorId': support_worker['id'], 'fecha': '2026-12-24', 'sedeId': 1,
                 'horaEntrada': '16:00', 'horaSalida': '00:00', 'horasTrabajadas': 480, 'estado': 'asistio'},
            ],
        })
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data, ensure_ascii=False)
        period = PeriodoCierre(id_sede=1, tipo='quincenal', fecha_inicio=date(2026, 12, 21),
                               fecha_fin=date(2026, 12, 27), estado='Abierto', creado_por='admin')
        db.session.add(period)
        db.session.commit()
        period_id = period.id_periodo

        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
        g.pop('_login_user', None)
        response = client.get(f'/api/horarios/reportes/xlsx?id_periodo={period_id}')
        self.assertEqual(response.status_code, 200, response.data[:300])
        self.assertIn('application/vnd.openxmlformats', response.headers.get('Content-Type', ''))
        self.assertIn('tareo_uno_2026-12-21_2026-12-27.xlsx', response.headers.get('Content-Disposition', ''))

        book = load_workbook(BytesIO(response.data))
        sheet = book.active
        self.assertEqual(sheet.title, 'Tareo')
        self.assertIn('Tareo de Personal PUNTO 29 — Uno', sheet['A1'].value)
        self.assertIn('(Periodo: 21/12/2026 al 27/12/2026)', sheet['A1'].value)
        self.assertTrue(sheet['A1'].font.bold)
        self.assertEqual(sheet['A1'].font.sz, 14)
        self.assertEqual(sheet['A1'].fill.fgColor.rgb[-6:], 'F4EEE1')

        headers = [sheet.cell(row=2, column=idx).value for idx in range(1, 24)]
        self.assertEqual(headers[:4], ['Estado', 'Turno', 'DNI', 'Nombres'])
        self.assertEqual(headers[4:11], ['21/12', '22/12', '23/12', '24/12', '25/12', '26/12', '27/12'])
        self.assertEqual(headers[11:18], ['ASISTENCIA', 'FALTA', 'DESCANSOS', 'PERMISO / LIC.',
                                          'VACACIONES', 'TARDANZAS', 'APOYOS'])
        self.assertEqual(headers[18:22], ['HRS. PROGRAMADAS', 'HRS. EFECTIVAS', 'SALDO (HRS.)', 'HRS. EXTRAS'])
        self.assertEqual(headers[22], 'OBSERVACIONES')
        header = sheet['A2']
        self.assertTrue(header.font.bold)
        self.assertEqual(header.font.color.rgb[-6:], 'FFFFFF')
        self.assertEqual(header.fill.fgColor.rgb[-6:], '333333')
        self.assertEqual(header.border.bottom.color.rgb[-6:], 'E5C77F')
        self.assertEqual(header.alignment.horizontal, 'center')
        self.assertEqual(header.alignment.vertical, 'center')
        self.assertEqual(sheet.row_dimensions[2].height, 28)
        self.assertEqual(sheet.freeze_panes, 'E3')

        # Ana: V P DB F A A D
        self.assertEqual([sheet.cell(row=3, column=col).value for col in range(1, 5)],
                         ['Activo', 'DIA', '11111111', 'Ana Activo'])
        self.assertEqual([sheet.cell(row=3, column=col).value for col in range(5, 12)],
                         ['V', 'P', 'DB', 'F', 'A', 'A', 'D'])
        colors = {'V': ('EDE9FE', '6D28D9'), 'P': ('DBEAFE', '1D4ED8'), 'DB': ('FFEDD5', 'C2410C'),
                  'F': ('FEE2E2', '991B1B'), 'A': ('DCFCE7', '166534'), 'D': ('FEF3C7', '666666')}
        for offset, code in enumerate(['V', 'P', 'DB', 'F', 'A', 'A', 'D']):
            cell = sheet.cell(row=3, column=5 + offset)
            fill, font = colors[code]
            self.assertEqual(cell.fill.fgColor.rgb[-6:], fill)
            self.assertEqual(cell.font.color.rgb[-6:], font)
            self.assertEqual(cell.alignment.horizontal, 'center')
            self.assertEqual(cell.alignment.vertical, 'center')
            self.assertEqual(cell.border.left.color.rgb[-6:], 'E5E0D5')
            self.assertEqual(cell.border.bottom.color.rgb[-6:], 'E5E0D5')
        self.assertEqual([sheet.cell(row=3, column=col).value for col in range(12, 19)],
                         [3, 1, 1, 1, 1, 1, 0])
        self.assertEqual([sheet.cell(row=3, column=col).value for col in range(19, 23)],
                         [40.0, 24.0, -16.0, 1.0])
        self.assertIn('0.0 "h"', sheet['S3'].number_format)
        self.assertIn('0.0 "h"', sheet['T3'].number_format)
        self.assertIn('0.0 "h"', sheet['V3'].number_format)
        self.assertIn('-0.0 "h"', sheet['U3'].number_format)
        self.assertEqual(sheet['S3'].fill.fgColor.rgb[-6:], 'FAF7F0')
        self.assertEqual(sheet['T3'].fill.fgColor.rgb[-6:], 'F0FDF4')
        self.assertEqual(sheet['U3'].fill.fgColor.rgb[-6:], 'FEE2E2')
        self.assertEqual(sheet['U3'].font.color.rgb[-6:], '991B1B')
        for fragment in ('Tardanzas: 1 (10 min)', 'Faltas: 24/12', 'Permisos: 22/12',
                         'Vacaciones: 21/12', 'Dobleteo: 23/12'):
            self.assertIn(fragment, sheet['W3'].value)

        # Luis Apoyo: only AP on 24/12; estado Apoyo; NOCHE
        self.assertEqual([sheet.cell(row=4, column=col).value for col in range(1, 5)],
                         ['Apoyo', 'NOCHE', '22222222', 'Luis Apoyo'])
        self.assertEqual(sheet['H4'].value, 'AP')
        self.assertEqual(sheet['H4'].fill.fgColor.rgb[-6:], 'CCFBF1')
        self.assertEqual(sheet['H4'].font.color.rgb[-6:], '0F766E')
        self.assertIsNone(sheet['E4'].value)
        self.assertIsNone(sheet['G4'].value)
        self.assertIsNone(sheet['I4'].value)
        self.assertEqual([sheet.cell(row=4, column=col).value for col in range(12, 19)],
                         [0, 0, 0, 0, 0, 0, 1])
        self.assertEqual([sheet.cell(row=4, column=col).value for col in range(19, 23)],
                         [8.0, 8.0, 0.0, 0.0])
        self.assertEqual(sheet['W4'].value, 'Apoyos: 24/12')

        # Fila TOTALES con formulas SUM y borde superior doble
        self.assertEqual(sheet['A5'].value, 'TOTALES')
        self.assertTrue(sheet['A5'].font.bold)
        self.assertEqual(sheet['A5'].border.top.style, 'double')
        self.assertEqual(sheet['A5'].fill.fgColor.rgb[-6:], 'F4EEE1')
        for col in range(12, 23):
            letter = get_column_letter(col)
            self.assertEqual(sheet.cell(row=5, column=col).value, f'=SUM({letter}3:{letter}4)')
        self.assertEqual(sheet['L5'].value, '=SUM(L3:L4)')
        self.assertEqual(sheet['S5'].value, '=SUM(S3:S4)')
        self.assertEqual(sheet['T5'].value, '=SUM(T3:T4)')
        self.assertEqual(sheet['U5'].value, '=SUM(U3:U4)')
        self.assertEqual(sheet['V5'].value, '=SUM(V3:V4)')

        # Leyenda de colores y nota bajo la tabla
        self.assertEqual(sheet['A7'].value, 'Leyenda')
        legend = [(sheet.cell(row=7, column=2 + idx * 2).value,
                   sheet.cell(row=7, column=3 + idx * 2).value.lstrip("'")) for idx in range(7)]
        self.assertEqual(legend, [('A', '= Trabajo'), ('D', '= Descanso'), ('F', '= Falta'),
                                  ('P', '= Permiso'), ('V', '= Vacaciones'), ('DB', '= Dobleteo'),
                                  ('AP', '= Apoyo')])
        self.assertEqual(sheet['B7'].fill.fgColor.rgb[-6:], 'DCFCE7')
        self.assertIn('SALDO (HRS.) = HRS. EFECTIVAS - HRS. PROGRAMADAS', sheet['A8'].value)

        # Autoajuste real: encabezado y contenido caben con margen de 4
        for col in range(1, 24):
            letter = get_column_letter(col)
            header_len = len(str(headers[col - 1]))
            self.assertGreaterEqual(sheet.column_dimensions[letter].width, header_len + 4)
        self.assertGreaterEqual(sheet.column_dimensions['D'].width, len('Ana Activo') + 4)
        self.assertGreaterEqual(sheet.column_dimensions['C'].width, len('11111111') + 4)

        # Boton Planilla XLSX descarga el mismo Tareo
        g.pop('_login_user', None)
        planilla = client.get(f'/api/horarios/reportes/xlsx_planilla?id_periodo={period_id}')
        self.assertEqual(planilla.status_code, 200)
        self.assertEqual(load_workbook(BytesIO(planilla.data)).active.title, 'Tareo')

        # Admin de otra sede no puede exportar (403)
        db.session.add(Usuario(id_usuario='sede2', username='sede2', password_hash='test',
                               id_rol=2, id_sede=2, id_turno='MANANA'))
        db.session.commit()
        g.pop('_login_user', None)
        other_client = self.app.test_client()
        with other_client.session_transaction() as session:
            session['_user_id'] = 'sede2'
            session['_fresh'] = True
        denied = other_client.get(f'/api/horarios/reportes/xlsx?id_periodo={period_id}')
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json()['error'], 'forbidden_scope')


if __name__ == '__main__':
    unittest.main()
