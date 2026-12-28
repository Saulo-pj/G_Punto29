import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime
from openpyxl import Workbook, load_workbook
from werkzeug.security import check_password_hash
from database import db, AgendaAuditoria, AgendaPersistencia, FichaTrabajador, MarcacionAsistencia, SolicitudLaboral, Turno, Usuario
from tests import test_horarios_service as fixture


class PersonalWorkflowsTest(unittest.TestCase):
    def setUp(self):
        fixture.HorariosServiceTest.setUp(self)
        # The shared fixture keeps an app context alive across requests.
        # Clear Flask-Login's per-request cache when switching test clients.
        from flask import g
        @self.app.before_request
        def fresh_login_user():
            g.pop('_login_user', None)
    tearDown = fixture.HorariosServiceTest.tearDown
    data = fixture.HorariosServiceTest.data
    save = fixture.HorariosServiceTest.save

    def client(self, user='admin'):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = user
        return client

    def add_rrhh(self):
        if db.session.get(Usuario, 'rrhh') is None:
            db.session.add(self.rrhh)
            db.session.commit()

    def worker(self, site=1, wid=991122, dni='12349876'):
        data = self.data()
        worker = {'id': wid, 'nombre': 'Ana', 'apellido': 'Prueba', 'dni': dni,
                  'sedeId': site, 'turnoId': 1, 'areaId': 2, 'subareaId': 2,
                  'estado': 'activo', 'cargos': [], 'diaDescanso': 1,
                  'banco': 'Banco privado', 'numeroCuenta': '0123456789', 'cci': '001122'}
        data['trabajadores'].append(worker)
        data['turnos'] = [{'id': 1, 'id_global': 'MANANA', 'nombre': 'Manana', 'horaInicio': '08:00', 'horaFin': '17:00', 'estado': 'activo'}]
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data)
        db.session.commit()
        return worker

    def mark(self, worker, day='2026-12-28', site=1):
        return {'trabajadorId': worker['id'], 'id_sede': site, 'fecha': day,
                'tipo': 'entrada', 'marca_timestamp': day + 'T08:00:00'}

    def test_agenda_identity_saves_sql_mark_and_duplicate_is_json(self):
        w = self.worker()
        client = self.client('local')
        response = client.post('/api/asistencia/marcaciones', json=self.mark(w))
        self.assertEqual(response.status_code, 200, response.get_json())
        ficha = FichaTrabajador.query.filter_by(dni=w['dni']).one()
        self.assertNotEqual(ficha.id_ficha, w['id'])
        self.assertEqual(MarcacionAsistencia.query.one().id_ficha, ficha.id_ficha)
        self.assertEqual(client.post('/api/asistencia/marcaciones', json=self.mark(w)).status_code, 409)

    def test_only_approved_support_reaches_destination_on_exact_day(self):
        w = self.worker(2)
        data = self.data()
        plan = {'id': 909, 'trabajadorId': w['id'], 'sedeId': 2, 'sedeDestinoId': 1,
                'turnoId': 1, 'fecha': '2026-12-28', 'estado': 'apoyo', 'estadoAprobacion': 'en_proceso'}
        data['planificacionDias'] = [plan]
        row = db.session.get(AgendaPersistencia, 1)
        row.datos_json = json.dumps(data)
        db.session.commit()
        client = self.client('local')
        url = '/api/asistencia/marcaciones?id_sede=1&fecha='
        self.assertNotIn(w['id'], [x['trabajadorId'] for x in client.get(url+'2026-12-28').get_json()['plantilla']])
        self.assertEqual(client.post('/api/asistencia/marcaciones', json=self.mark(w)).status_code, 403)
        plan['estadoAprobacion'] = 'aprobado'
        row.datos_json = json.dumps(data)
        db.session.commit()
        roster = client.get(url+'2026-12-28').get_json()['plantilla']
        member = next(x for x in roster if x['trabajadorId'] == w['id'])
        self.assertTrue(member['es_apoyo'])
        self.assertEqual(member['sedeOrigen'], 'Dos')
        self.assertNotIn(w['id'], [x['trabajadorId'] for x in client.get(url+'2026-12-29').get_json()['plantilla']])
        self.assertEqual(client.post('/api/asistencia/marcaciones', json=self.mark(w)).status_code, 200)

    def test_sql_approved_support_is_also_in_roster(self):
        from personal_service import worker_ficha
        w = self.worker(2)
        ficha = worker_ficha(w, create=True)
        db.session.add(SolicitudLaboral(tipo='apoyo', id_ficha_solicitante=ficha.id_ficha,
            id_sede_origen=2, id_sede_destino=1, fecha_inicio=date(2026,12,28), fecha_fin=date(2026,12,28),
            estado='Aprobada', solicitado_por='admin', payload_json='{}'))
        db.session.commit()
        response = self.client('local').get('/api/asistencia/marcaciones?id_sede=1&fecha=2026-12-28')
        self.assertIn(w['id'], [x['trabajadorId'] for x in response.get_json()['plantilla']])

    def test_confidential_server_permission_and_generic_preservation(self):
        w = self.worker()
        client = self.client('local')
        path = f"/api/horarios/trabajadores/{w['id']}"
        self.assertNotIn('numeroCuenta', client.get(path+'/perfil').get_json()['trabajador'])
        self.assertEqual(client.get(path+'/confidenciales').status_code, 403)
        self.assertEqual(client.put(path+'/confidenciales', json={'numeroCuenta':'evil'}).status_code, 403)
        admin = self.client()
        public = admin.get('/api/horarios/datos').get_json()
        self.assertNotIn('numeroCuenta', next(x for x in public['datos']['trabajadores'] if x['id']==w['id']))
        workers = self.data()['trabajadores']
        next(x for x in workers if x['id']==w['id'])['numeroCuenta'] = 'overwrite'
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        self.assertEqual(next(x for x in self.data()['trabajadores'] if x['id']==w['id'])['numeroCuenta'], '0123456789')
        private = admin.get(path+'/confidenciales').get_json()
        result = admin.put(path+'/confidenciales', json={'revision':private['revision'], 'numeroCuenta':'999'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json()['datos']['numeroCuenta'], '999')

    def test_excel_width_privacy_upsert_and_exact_catalogs(self):
        w = self.worker()
        client = self.client()
        export = load_workbook(io.BytesIO(client.get('/api/horarios/exportar-trabajadores').data))
        self.assertGreater(export.active.row_dimensions[1].height, 20)
        self.assertGreater(export.active.column_dimensions['K'].width, 20)
        self.assertNotIn('Banco', [c.value for c in export.active[1]])
        wb = Workbook()
        ws = wb.active
        ws.append(['DNI','Nombre','Apellido','Sede','Turno','Dia descanso','numeroCuenta'])
        ws.append([w['dni'],'Ana actualizada','Prueba','Uno','Manana','Lunes','evil'])
        ws.append(['88776655','Nueva','Ficha','Uno','Manana','Martes','evil'])
        ws.append(['77665544','Inválida','Sede','uno','Manana','Lunes',''])
        file = io.BytesIO(); wb.save(file); file.seek(0)
        result = client.post('/api/horarios/importar-trabajadores', data={'archivo':(file,'workers.xlsx'),'revision':self.data()['_revision']}).get_json()
        self.assertEqual((result['creados'], result['actualizados'], len(result['errores'])), (1,1,1), result)
        self.assertIn('Sede', result['errores'][0]['motivo'])
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual(saved['numeroCuenta'], '0123456789')

    def test_bandeja_one_click_resolution_and_role_scope(self):
        w = self.worker()
        data = self.data()
        data['planificacionDias'] = [{'id':909,'trabajadorId':w['id'],'sedeId':1,'turnoId':1,'fecha':'2027-01-03',
            'estado':'descanso','estadoAprobacion':'en_proceso','solicitadoPor':'local'}]
        db.session.get(AgendaPersistencia,1).datos_json=json.dumps(data); db.session.commit()
        client=self.client()
        inbox=client.get('/api/horarios/bandeja').get_json()
        self.assertEqual(inbox['solicitudes'][0]['tipo'],'descanso')
        self.assertIn('cargo', inbox['solicitudes'][0]); self.assertIn('sede_destino', inbox['solicitudes'][0])
        result=client.post('/api/horarios/bandeja/plan/909/resolver',json={'accion':'aprobar','revision':inbox['revision']})
        self.assertEqual(result.status_code,200,result.get_json())
        resolved=client.get('/api/horarios/bandeja').get_json()['solicitudes'][0]
        self.assertEqual(resolved['estado'],'Aprobada'); self.assertEqual(resolved['revisado_por'],'admin')
        self.assertEqual(resolved['revisado_rol'],'Admin General')
        self.assertTrue(resolved['revisado_en'])
        self.assertEqual(client.post('/api/horarios/bandeja/plan/909/resolver',json={'accion':'rechazar','revision':result.get_json()['revision']}).status_code,409)
        self.assertEqual(self.client('local').post('/api/horarios/bandeja/plan/909/resolver',json={'accion':'rechazar'}).status_code,403)

    def test_bandeja_admin_resolves_own_plan_request(self):
        w = self.worker()
        data = self.data()
        data['planificacionDias'] = [{'id':910,'trabajadorId':w['id'],'sedeId':1,'turnoId':1,'fecha':'2026-12-29',
            'estado':'permiso','estadoAprobacion':'en_proceso','solicitadoPor':'admin','motivo':'Cita medica'}]
        db.session.get(AgendaPersistencia,1).datos_json=json.dumps(data); db.session.commit()
        admin = self.client()
        inbox = admin.get('/api/horarios/bandeja').get_json()
        plan = next(x for x in inbox['solicitudes'] if x['id_solicitud']==910)
        self.assertTrue(plan['puede_resolver'])
        local = self.client('local').get('/api/horarios/bandeja').get_json()
        self.assertFalse(next(x for x in local['solicitudes'] if x['id_solicitud']==910)['puede_resolver'])
        result = admin.post('/api/horarios/bandeja/plan/910/resolver', json={'accion':'aprobar','revision':inbox['revision']})
        self.assertEqual(result.status_code, 200, result.get_json())
        resolved = next(x for x in admin.get('/api/horarios/bandeja').get_json()['solicitudes'] if x['id_solicitud']==910)
        self.assertEqual((resolved['estado'], resolved['revisado_por']), ('Aprobada', 'admin'))

    def test_profile_calendar_actual_marks_future_and_assignment_date(self):
        w=self.worker()
        client=self.client()
        self.assertEqual(client.post('/api/asistencia/marcaciones',json=self.mark(w,'2020-01-01')).status_code,200)
        path=f"/api/horarios/trabajadores/{w['id']}"
        result=client.get(path+'/calendario?desde=2020-01-01&hasta=2020-01-02').get_json()
        self.assertEqual(result['dias'][0]['horas'],'08:00–—')
        self.assertEqual(result['dias'][1]['estado'],'Sin marcación')
        future=client.get(path+'/calendario?desde=2099-01-01&hasta=2099-01-02').get_json()
        self.assertTrue(all(d['temporal']=='futuro' and d['estado']!='Faltó' for d in future['dias']))
        local = self.client('local')
        self.assertEqual(local.put(path+'/asignacion',json={'revision':self.data()['_revision']}).status_code,400)
        other = self.worker(site=2, wid=991123, dni='87654321')
        self.assertEqual(local.put(f"/api/horarios/trabajadores/{other['id']}/asignacion",json={'revision':self.data()['_revision'],'turnoId':1,'diaDescanso':1}).status_code,403)
        payload={'revision':self.data()['_revision'],'fecha':'2099-01-01','sedeId':2,'turnoId':1,'diaDescanso':4,'motivo':'Cambio programado'}
        self.assertEqual(client.put(path+'/asignacion',json=payload).status_code,200)
        day=client.get(path+'/calendario?desde=2099-01-01&hasta=2099-01-01').get_json()['dias'][0]
        self.assertEqual(day['estado'],'Descanso')

    def test_confidential_excel_is_separate_and_role_protected(self):
        w = self.worker()
        admin = self.client()
        local = self.client('local')
        self.assertEqual(local.get('/api/horarios/exportar-confidenciales').status_code, 403)
        export = load_workbook(io.BytesIO(admin.get('/api/horarios/exportar-confidenciales').data))
        headers = [c.value for c in export.active[1]]
        self.assertEqual(headers[:5], ['DNI', 'Nombre', 'Apellido', 'Banco', 'N.° de cuenta'])
        exported = next(row for row in export.active.iter_rows(min_row=2, values_only=True) if str(row[0]) == w['dni'])
        self.assertEqual(exported[4], '0123456789')
        wb = Workbook()
        ws = wb.active
        ws.append(['DNI', 'Numero de cuenta', 'CCI'])
        ws.append([w['dni'], '999888777', 'CCI-NEW'])
        ws.append(['00000000', '1', '2'])
        file = io.BytesIO(); wb.save(file); file.seek(0)
        denied = local.post('/api/horarios/importar-confidenciales', data={'archivo': (file, 'priv.xlsx'), 'revision': self.data()['_revision']})
        self.assertEqual(denied.status_code, 403)
        file = io.BytesIO(); wb.save(file); file.seek(0)
        result = admin.post('/api/horarios/importar-confidenciales', data={'archivo': (file, 'priv.xlsx'), 'revision': self.data()['_revision']}).get_json()
        self.assertEqual((result['creados'], result['actualizados'], len(result['errores'])), (0, 1, 1), result)
        self.assertIn('no registrado', result['errores'][0]['motivo'])
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual(saved['numeroCuenta'], '999888777')
        self.assertEqual(saved['banco'], 'Banco privado')
        self.assertEqual(saved['nombre'], 'Ana')

    def test_confidential_access_for_rrhh_and_blocked_for_site_admin(self):
        w = self.worker()
        local = self.client('local')
        path = f"/api/horarios/trabajadores/{w['id']}"
        local_profile = local.get(path + '/perfil')
        self.assertEqual(local_profile.status_code, 200)
        body = local_profile.get_json()
        self.assertFalse(body['puede_confidenciales'])
        self.assertNotIn('numeroCuenta', body['trabajador'])
        self.assertNotIn('banco', body['trabajador'])
        self.assertEqual(local.get(path + '/confidenciales').status_code, 403)
        self.assertEqual(local.put(path + '/confidenciales', json={'revision': self.data()['_revision'], 'sueldo': '1'}).status_code, 403)
        local_datos = local.get('/api/horarios/datos').get_json()['datos']
        local_worker = next(x for x in local_datos['trabajadores'] if x['id'] == w['id'])
        for key in ('banco', 'numeroCuenta', 'cci', 'sueldo', 'pension', 'cts', 'direccion'):
            self.assertNotIn(key, local_worker)
        self.add_rrhh()
        rrhh = self.client('rrhh')
        rrhh_profile = rrhh.get(path + '/perfil').get_json()
        self.assertTrue(rrhh_profile['puede_confidenciales'])
        self.assertNotIn('numeroCuenta', rrhh_profile['trabajador'])
        private = rrhh.get(path + '/confidenciales').get_json()
        self.assertEqual(private['datos']['numeroCuenta'], '0123456789')
        updated = rrhh.put(path + '/confidenciales', json={'revision': private['revision'], 'cts': '3500.50', 'sueldo': '2800'})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()['datos']['cts'], '3500.50')
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual((saved['cts'], saved['sueldo'], saved['banco']), ('3500.50', '2800', 'Banco privado'))

    def test_site_admin_edits_only_essential_fields_of_own_workers(self):
        w = self.worker()
        other = self.worker(site=2, wid=991123, dni='87654321')
        local = self.client('local')
        loaded = local.get('/api/horarios/datos').get_json()
        visible = loaded['datos']['trabajadores']
        self.assertIn(w['id'], [x['id'] for x in visible])
        self.assertNotIn(other['id'], [x['id'] for x in visible])
        workers = [dict(x) for x in visible]
        target = next(x for x in workers if x['id'] == w['id'])
        target['telefono'] = '999999999'
        target['jornadaSemanalHoras'] = 48
        target['banco'] = 'Hackeado'
        target['cts'] = '0'
        response = local.put('/api/horarios/datos', json={'revision': loaded['revision'], 'patch': {'trabajadores': workers}})
        self.assertEqual(response.status_code, 200, response.get_json())
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual((saved['telefono'], saved['jornadaSemanalHoras']), ('999999999', 48))
        self.assertEqual(saved['banco'], 'Banco privado')
        self.assertNotEqual(saved.get('cts'), '0')
        full = self.client().get('/api/horarios/datos').get_json()
        forged = [dict(x) for x in full['datos']['trabajadores']]
        next(x for x in forged if x['id'] == other['id'])['telefono'] = '888888888'
        denied = local.put('/api/horarios/datos', json={'revision': full['revision'], 'patch': {'trabajadores': forged}})
        self.assertEqual(denied.status_code, 403)
        self.assertNotEqual(next(x for x in self.data()['trabajadores'] if x['id'] == other['id']).get('telefono'), '888888888')

    def test_essential_excel_exact_columns_and_site_scope(self):
        from personal_service import ESSENTIAL_WORKER_COLUMNS
        own = self.worker()
        other = self.worker(site=2, wid=991123, dni='87654321')
        admin = self.client()
        local = self.client('local')
        expected_headers = ['Nombre', 'Apellido', 'DNI', 'Celular', 'Cumpleaños', 'Fecha ingreso', 'Sede actual',
                            'Turno habitual', 'Día descanso', 'Área', 'Puesto/Subárea', 'Cargo principal',
                            'Estado', 'Jornada semanal', 'Otros cargos']
        self.assertEqual(ESSENTIAL_WORKER_COLUMNS, expected_headers)
        export = load_workbook(io.BytesIO(admin.get('/api/horarios/exportar-trabajadores').data))
        self.assertEqual([c.value for c in export.active[1]], expected_headers)
        admin_dnis = [str(row[2]) for row in export.active.iter_rows(min_row=2, values_only=True)]
        self.assertIn(own['dni'], admin_dnis)
        self.assertIn(other['dni'], admin_dnis)
        local_export = load_workbook(io.BytesIO(local.get('/api/horarios/exportar-trabajadores').data))
        self.assertEqual([c.value for c in local_export.active[1]], expected_headers)
        local_dnis = [str(row[2]) for row in local_export.active.iter_rows(min_row=2, values_only=True)]
        self.assertIn(own['dni'], local_dnis)
        self.assertNotIn(other['dni'], local_dnis)
        molde = load_workbook(io.BytesIO(local.get('/api/horarios/molde-trabajadores').data))
        self.assertEqual([c.value for c in molde.active[1]], expected_headers)
        catalogs = {row[0]: row[1] for row in molde['Catalogos'].iter_rows(min_row=2, values_only=True)}
        self.assertIn('Uno', str(catalogs['Sede']))
        self.assertNotIn('Dos', str(catalogs['Sede']))

    def test_site_admin_imports_only_own_site_essential_upsert(self):
        own = self.worker()
        other = self.worker(site=2, wid=991123, dni='87654321')
        local = self.client('local')
        data = self.data()
        area = data['areas'][0]
        subarea = next((s for s in data['subareas'] if str(s.get('areaId')) == str(area['id'])), data['subareas'][0])
        cargo = data['cargos'][0]
        turno = data['turnos'][0]
        headers = ['Nombre', 'Apellido', 'DNI', 'Celular', 'Cumpleaños', 'Fecha ingreso', 'Sede actual',
                   'Turno habitual', 'Día descanso', 'Área', 'Puesto/Subárea', 'Cargo principal',
                   'Estado', 'Jornada semanal', 'Otros cargos']
        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        ws.append(['Ana', 'Prueba', own['dni'], '987654321', '1990-05-06', '2024-01-02', 'Uno', turno['nombre'],
                   'Lunes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 45, ''])
        ws.append(['Nuevo', 'Trabajador', '55667788', '912345678', '', '', 'Uno', turno['nombre'],
                   'Martes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 40, ''])
        ws.append(['Ajeno', 'Otra Sede', '44332211', '', '', '', 'Dos', turno['nombre'],
                   'Lunes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 40, ''])
        ws.append(['Otro', 'Existente', other['dni'], '900000000', '', '', 'Uno', turno['nombre'],
                   'Lunes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 40, ''])
        ws.append(['Inválido', 'Sede', '33445566', '', '', '', 'Sede inventada', turno['nombre'],
                   'Lunes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 40, ''])
        ws.append(['Inválido', 'Turno', '22334455', '', '', '', 'Uno', 'Turno inventado',
                   'Lunes', area['nombre'], subarea['nombre'], cargo['nombre'], 'activo', 40, ''])
        file = io.BytesIO(); wb.save(file); file.seek(0)
        result = local.post('/api/horarios/importar-trabajadores', data={'archivo': (file, 'esenciales.xlsx'), 'revision': data['_revision']}).get_json()
        self.assertEqual((result['creados'], result['actualizados'], len(result['errores'])), (1, 1, 4), result)
        motivos = ' '.join(item['motivo'] for item in result['errores'])
        self.assertIn('otra sede', motivos)
        self.assertIn('Sede inválida', motivos)
        self.assertIn('Turno inválido', motivos)
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == own['id'])
        self.assertEqual((saved['telefono'], saved['fechaNacimiento'], saved['fechaIngreso']), ('987654321', '1990-05-06', '2024-01-02'))
        self.assertEqual((saved['jornadaSemanalHoras'], saved['diaDescanso']), (45, 1))
        self.assertEqual((saved['banco'], saved['numeroCuenta'], saved['cci']), ('Banco privado', '0123456789', '001122'))
        self.assertEqual(str(saved['cargos'][0]), str(cargo['id']))
        created = next((x for x in self.data()['trabajadores'] if x.get('dni') == '55667788'), None)
        self.assertIsNotNone(created)
        self.assertEqual((created['sedeId'], created['nombre'], created['jornadaSemanalHoras']), (1, 'Nuevo', 40))
        self.assertIsNone(next((x for x in self.data()['trabajadores'] if x.get('dni') == '44332211'), None))
        self.assertIsNone(next((x for x in self.data()['trabajadores'] if x.get('dni') == '33445566'), None))
        unchanged = next(x for x in self.data()['trabajadores'] if x['id'] == other['id'])
        self.assertNotEqual(unchanged.get('telefono'), '900000000')

    def test_rrhh_can_export_and_import_confidential_excel(self):
        w = self.worker()
        self.add_rrhh()
        rrhh = self.client('rrhh')
        export = load_workbook(io.BytesIO(rrhh.get('/api/horarios/exportar-confidenciales').data))
        self.assertEqual([c.value for c in export.active[1]][:5], ['DNI', 'Nombre', 'Apellido', 'Banco', 'N.° de cuenta'])
        self.assertEqual(len([c.value for c in export.active[1]]), 21)
        wb = Workbook()
        ws = wb.active
        ws.append(['DNI', 'Sueldo', 'CTS'])
        ws.append([w['dni'], '3000', '4500.5'])
        file = io.BytesIO(); wb.save(file); file.seek(0)
        result = rrhh.post('/api/horarios/importar-confidenciales', data={'archivo': (file, 'priv.xlsx'), 'revision': self.data()['_revision']}).get_json()
        self.assertEqual((result['creados'], result['actualizados'], len(result['errores'])), (0, 1, 0), result)
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual((saved['sueldo'], saved['cts'], saved['numeroCuenta']), ('3000', '4500.5', '0123456789'))

    def test_confidential_excel_full_columns_and_template_role_gate(self):
        w = self.worker()
        self.add_rrhh()
        admin = self.client()
        rrhh = self.client('rrhh')
        local = self.client('local')
        row = db.session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json)
        worker = next(x for x in data['trabajadores'] if x['id'] == w['id'])
        worker.update({
            'tipoContrato': 'Plazo fijo', 'pension': 'AFP', 'sueldo': '2800', 'cts': '1200.50',
            'direccion': 'Av. Prueba 123', 'correoPersonal': 'ana@correo.com',
            'emergenciaNombre': 'Luis Prueba', 'emergenciaParentesco': 'Hermano',
            'emergenciaNumero': '999111222', 'estadoCivil': 'Soltero/a', 'cargaFamiliar': 'si',
            'tallaUniforme': 'M', 'gradoProfesional': 'Técnico', 'profesion': 'Contadora',
            'institucionEstudios': 'Instituto Prueba',
        })
        row.datos_json = json.dumps(data)
        db.session.commit()
        expected_headers = [
            'DNI', 'Nombre', 'Apellido', 'Banco', 'N.° de cuenta', 'CCI', 'Tipo de contrato',
            'Régimen / Pensión', 'Sueldo / Tarifa', 'CTS', 'Dirección', 'Correo personal',
            'Nombre contacto de emergencia', 'Parentesco', 'Celular de emergencia', 'Estado civil',
            'Carga familiar / Hijos', 'Talla de uniforme', 'Grado profesional', 'Profesión',
            'Institución de estudios',
        ]
        self.assertEqual(local.get('/api/horarios/molde-confidenciales').status_code, 403)
        for client in (admin, rrhh):
            template = load_workbook(io.BytesIO(client.get('/api/horarios/molde-confidenciales').data))
            self.assertEqual([c.value for c in template['Confidenciales'][1]], expected_headers)
            self.assertEqual(template['Catalogos']['A1'].value, 'Campo')
        export = load_workbook(io.BytesIO(admin.get('/api/horarios/exportar-confidenciales').data))
        self.assertEqual([c.value for c in export.active[1]], expected_headers)
        exported = next(r for r in export.active.iter_rows(min_row=2, values_only=True) if str(r[0]) == w['dni'])
        self.assertEqual(exported[7], 'AFP')
        self.assertEqual(exported[-1], 'Instituto Prueba')
        wb = Workbook(); ws = wb.active
        ws.append(expected_headers)
        ws.append([w['dni'], 'Ana', 'Prueba', 'BCP', '555444333', 'CCI-FULL', 'Indefinido', 'ONP',
                   '3500', '1800.75', 'Jr. Nueva 456', 'nueva@correo.com', 'Rosa Prueba', 'Madre',
                   '988777666', 'Casado/a', 'Sí', 'L', 'Titulado', 'Administradora', 'Universidad Nueva'])
        file = io.BytesIO(); wb.save(file); file.seek(0)
        result = admin.post('/api/horarios/importar-confidenciales', data={'archivo': (file, 'priv.xlsx'), 'revision': self.data()['_revision']}).get_json()
        self.assertEqual((result['creados'], result['actualizados'], len(result['errores'])), (0, 1, 0), result)
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual(saved['tipoContrato'], 'Indefinido')
        self.assertEqual(saved['pension'], 'ONP')
        self.assertEqual(saved['sueldo'], '3500')
        self.assertEqual(saved['cts'], '1800.75')
        self.assertEqual(saved['direccion'], 'Jr. Nueva 456')
        self.assertEqual(saved['correoPersonal'], 'nueva@correo.com')
        self.assertEqual(saved['emergenciaNombre'], 'Rosa Prueba')
        self.assertEqual(saved['emergenciaParentesco'], 'Madre')
        self.assertEqual(saved['emergenciaNumero'], '988777666')
        self.assertEqual(saved['estadoCivil'], 'Casado/a')
        self.assertEqual(saved['cargaFamiliar'], 'si')
        self.assertEqual(saved['tallaUniforme'], 'L')
        self.assertEqual(saved['gradoProfesional'], 'Titulado')
        self.assertEqual(saved['profesion'], 'Administradora')
        self.assertEqual(saved['institucionEstudios'], 'Universidad Nueva')
        self.assertEqual(saved['nombre'], 'Ana')

    def test_site_admin_direct_assignment_and_transfer_approval_moves_worker(self):
        w = self.worker()
        other = self.worker(site=2, wid=991123, dni='87654321')
        local = self.client('local')
        admin = self.client()
        path = f"/api/horarios/trabajadores/{w['id']}"
        profile = local.get(path + '/perfil').get_json()
        self.assertTrue(profile['puede_asignar'])
        self.assertFalse(profile['puede_cambiar_sede_directo'])
        self.assertTrue(profile['puede_solicitar_traslado'])
        self.assertFalse(profile['puede_editar'])
        # El admin de sede guarda turno y descanso al instante, sin motivo ni aprobación.
        direct = local.put(path + '/asignacion', json={'revision': self.data()['_revision'], 'turnoId': 1, 'diaDescanso': 3, 'sedeId': 1})
        self.assertEqual(direct.status_code, 200, direct.get_json())
        self.assertEqual(direct.get_json()['tipo'], 'asignacion')
        self.assertIn('estado_hoy', direct.get_json())
        saved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual((saved['sedeId'], saved['turnoId'], saved['diaDescanso']), (1, 1, 3))
        self.assertEqual(local.put(f"/api/horarios/trabajadores/{other['id']}/asignacion", json={'revision': self.data()['_revision'], 'turnoId': 1, 'diaDescanso': 1}).status_code, 403)
        # Cambiar de sede NO traslada de inmediato: genera solicitud con stepper 1 -> 2 -> 3.
        requested = local.put(path + '/asignacion', json={'revision': self.data()['_revision'], 'turnoId': 1, 'diaDescanso': 3, 'sedeId': 2, 'motivo': 'Necesidad operativa en sede Dos'})
        self.assertEqual(requested.status_code, 200, requested.get_json())
        body = requested.get_json()
        self.assertEqual(body['tipo'], 'traslado')
        self.assertIn('traslado', body)
        steps = body['traslado']['pasos']
        self.assertEqual([s['label'] for s in steps], ['En proceso', 'Visto', 'Aprobado / Rechazado'])
        self.assertEqual([s['state'] for s in steps], ['current', 'pending', 'pending'])
        self.assertEqual(next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])['sedeId'], 1)
        duplicate = local.post(path + '/traslado', json={'revision': self.data()['_revision'], 'sedeId': 2, 'motivo': 'Duplicado'})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.get_json()['error'], 'pending_transfer')
        pending_profile = local.get(path + '/perfil').get_json()
        self.assertEqual(pending_profile['traslado']['estado'], 'Enviada')
        self.assertEqual([s['key'] for s in pending_profile['traslado']['pasos']], ['en_proceso', 'visto', 'resolucion'])
        inbox_local = local.get('/api/horarios/bandeja').get_json()
        transfer_item = next(x for x in inbox_local['solicitudes'] if x['tipo'] == 'traslado' and x['id_solicitud'] == body['traslado']['id_solicitud'])
        self.assertFalse(transfer_item['puede_resolver'])
        self.assertEqual(len(transfer_item['pasos']), 3)
        # RR. HH. / Admin General ve la solicitud y la aprueba.
        inbox = admin.get('/api/horarios/bandeja').get_json()
        item = next(x for x in inbox['solicitudes'] if x['id_solicitud'] == body['traslado']['id_solicitud'])
        self.assertTrue(item['puede_resolver'])
        self.assertEqual((item['tipo'], item['sede'], item['sede_destino']), ('traslado', 'Uno', 'Dos'))
        approved = admin.post(f"/api/horarios/bandeja/sql/{body['traslado']['id_solicitud']}/resolver", json={'accion': 'aprobar', 'motivo': 'Aprobado por RR. HH.'})
        self.assertEqual(approved.status_code, 200, approved.get_json())
        resolved = approved.get_json()
        self.assertEqual(resolved['traslado']['estado'], 'Aprobada')
        self.assertEqual(resolved['traslado']['pasos'][-1]['state'], 'done')
        self.assertEqual(resolved['traslado']['pasos'][-1]['label'], 'Aprobado')
        self.assertEqual(resolved['traslado']['revisado_rol'], 'Admin General')
        moved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual(moved['sedeId'], 2)
        self.assertEqual(FichaTrabajador.query.filter_by(dni=w['dni']).one().id_sede, 2)
        # El admin de la sede anterior deja de verlo; la sede nueva sí lo ve.
        old_site = local.get('/api/horarios/datos').get_json()['datos']['trabajadores']
        self.assertNotIn(w['id'], [x['id'] for x in old_site])
        self.assertEqual(local.get(path + '/perfil').status_code, 403)
        admin_workers = admin.get('/api/horarios/datos').get_json()['datos']['trabajadores']
        self.assertEqual(next(x for x in admin_workers if x['id'] == w['id'])['sedeId'], 2)
        # Rechazo: no mueve al trabajador y permite reintentar.
        w2 = self.worker(site=1, wid=991124, dni='77665544')
        first = local.post(f"/api/horarios/trabajadores/{w2['id']}/traslado", json={'revision': self.data()['_revision'], 'sedeId': 2, 'motivo': 'Primer intento'})
        self.assertEqual(first.status_code, 200, first.get_json())
        sid = first.get_json()['traslado']['id_solicitud']
        rejected = admin.post(f"/api/horarios/bandeja/sql/{sid}/resolver", json={'accion': 'rechazar', 'motivo': 'No procede'})
        self.assertEqual(rejected.status_code, 200, rejected.get_json())
        self.assertEqual(rejected.get_json()['traslado']['estado'], 'Rechazada')
        self.assertEqual(rejected.get_json()['traslado']['pasos'][-1]['state'], 'rejected')
        self.assertEqual(next(x for x in self.data()['trabajadores'] if x['id'] == w2['id'])['sedeId'], 1)
        retry = local.post(f"/api/horarios/trabajadores/{w2['id']}/traslado", json={'revision': self.data()['_revision'], 'sedeId': 2, 'motivo': 'Segundo intento'})
        self.assertEqual(retry.status_code, 200, retry.get_json())

    def test_worker_today_status_realtime_states(self):
        from horarios_service import agenda_today
        w = self.worker()
        admin = self.client()
        today = agenda_today()
        iso = today.isoformat()
        rest_today = (today.weekday() + 1) % 7
        work_day = (rest_today + 1) % 7
        path = f"/api/horarios/trabajadores/{w['id']}"
        # Hoy le toca trabajar y aún no tiene asistencia registrada.
        first = admin.put(path + '/asignacion', json={'revision': self.data()['_revision'], 'fecha': iso, 'sedeId': 1, 'turnoId': 1, 'diaDescanso': work_day, 'motivo': 'Programación de hoy'})
        self.assertEqual(first.status_code, 200, first.get_json())
        self.assertEqual(first.get_json()['estado_hoy']['code'], 'aun_no_llega')
        profile = admin.get(path + '/perfil').get_json()
        self.assertEqual((profile['estado_hoy']['label'], profile['estado_hoy']['color']), ('Aún no llega', '#fef3c7'))
        # Con asistencia registrada hoy cambia a Trabajando.
        marked = admin.post('/api/asistencia/marcaciones', json=self.mark(w, iso, 1))
        self.assertEqual(marked.status_code, 200, marked.get_json())
        profile = admin.get(path + '/perfil').get_json()
        self.assertEqual(profile['estado_hoy']['code'], 'trabajando')
        self.assertEqual((profile['estado_hoy']['label'], profile['estado_hoy']['color']), ('Trabajando', '#d8f5e3'))
        # Si hoy es su día de descanso, prevalece En descanso.
        rest = admin.put(path + '/asignacion', json={'revision': self.data()['_revision'], 'fecha': iso, 'sedeId': 1, 'turnoId': 1, 'diaDescanso': rest_today, 'motivo': 'Descanso de hoy'})
        self.assertEqual(rest.status_code, 200, rest.get_json())
        self.assertEqual(rest.get_json()['estado_hoy']['code'], 'en_descanso')
        self.assertEqual((rest.get_json()['estado_hoy']['label'], rest.get_json()['estado_hoy']['color']), ('En descanso', '#e5ebf1'))
        # Permiso / Vacaciones aprobados prevalecen sobre el descanso.
        data = self.data()
        data['planificacionDias'] = [{'id': 915, 'trabajadorId': w['id'], 'sedeId': 1, 'turnoId': 1, 'fecha': iso, 'estado': 'permiso', 'estadoAprobacion': 'en_proceso'}]
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data)
        db.session.commit()
        pending = admin.get(path + '/perfil').get_json()
        self.assertEqual(pending['estado_hoy']['code'], 'en_descanso')
        data['planificacionDias'][0]['estadoAprobacion'] = 'aprobado'
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data)
        db.session.commit()
        permiso = admin.get(path + '/perfil').get_json()['estado_hoy']
        self.assertEqual((permiso['label'], permiso['color']), ('Permiso', '#dbeafe'))
        data['planificacionDias'][0]['estado'] = 'vacaciones'
        db.session.get(AgendaPersistencia, 1).datos_json = json.dumps(data)
        db.session.commit()
        vacaciones = admin.get(path + '/perfil').get_json()['estado_hoy']
        self.assertEqual((vacaciones['label'], vacaciones['color']), ('Vacaciones', '#ede9fe'))

    def _temp_instance(self):
        self.app.instance_path = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.app.instance_path, True)

    def test_real_photo_only_admin_general_and_rrhh_with_media_and_preservation(self):
        self._temp_instance()
        self.add_rrhh()
        w = self.worker()
        png = b'\x89PNG\r\n\x1a\n' + bytes(range(16))
        path = f"/api/horarios/trabajadores/{w['id']}/foto-real"
        admin, local, rrhh = self.client(), self.client('local'), self.client('rrhh')
        self.assertTrue(admin.get(f"/api/horarios/trabajadores/{w['id']}/perfil").get_json()['puede_editar_foto_real'])
        self.assertTrue(rrhh.get(f"/api/horarios/trabajadores/{w['id']}/perfil").get_json()['puede_editar_foto_real'])
        self.assertFalse(local.get(f"/api/horarios/trabajadores/{w['id']}/perfil").get_json()['puede_editar_foto_real'])
        # Admin de sede y el propio trabajador no pueden subir la foto real.
        own_local = next(x for x in self.data()['trabajadores'] if x.get('usuarioId') == 'local')
        for worker_id in (w['id'], own_local['id']):
            target_path = f"/api/horarios/trabajadores/{worker_id}/foto-real"
            denied = local.post(target_path, data={'archivo': (io.BytesIO(png), 'foto.png'), 'revision': self.data()['_revision']})
            self.assertEqual(denied.status_code, 403)
            self.assertNotIn('fotoOficial', next(x for x in self.data()['trabajadores'] if x['id'] == worker_id))
        invalid = admin.post(path, data={'archivo': (io.BytesIO(b'no-es-imagen'), 'foto.txt'), 'revision': self.data()['_revision']})
        self.assertEqual((invalid.status_code, invalid.get_json()['error']), (400, 'invalid_file'))
        stale = admin.post(path, data={'archivo': (io.BytesIO(png), 'foto.png'), 'revision': 'revision-vieja'})
        self.assertEqual((stale.status_code, stale.get_json()['error']), (409, 'conflict'))
        uploaded = admin.post(path, data={'archivo': (io.BytesIO(png), 'foto.png'), 'revision': self.data()['_revision']})
        self.assertEqual(uploaded.status_code, 200, uploaded.get_json())
        first = uploaded.get_json()
        self.assertTrue(first['ok'])
        self.assertTrue(first['fotoOficial'].startswith('/horarios-media/trabajador/'))
        self.assertTrue(first['fotoOficial'].endswith('.png'))
        self.assertEqual(next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])['fotoOficial'], first['fotoOficial'])
        self.assertEqual(AgendaAuditoria.query.filter_by(accion='editar_foto_real').count(), 1)
        # La imagen se sirve solo con sesión y con cabeceras seguras.
        served = admin.get(first['fotoOficial'])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.data, png)
        self.assertEqual(served.headers['Cache-Control'], 'private, max-age=86400')
        self.assertEqual(served.headers['X-Content-Type-Options'], 'nosniff')
        self.assertIn(self.app.test_client().get(first['fotoOficial']).status_code, (302, 401))
        served.close()
        self.assertEqual(admin.get('/horarios-media/trabajador/../../secret.png').status_code, 404)
        # El guardado genérico no puede sobrescribir ni borrar la foto oficial.
        workers = self.data()['trabajadores']
        target = next(x for x in workers if x['id'] == w['id'])
        target['fotoOficial'] = '/horarios-media/trabajador/' + 'f' * 32 + '.png'
        target['nombre'] = 'Ana Guardada'
        self.assertEqual(self.save({'trabajadores': workers})[1], 200)
        preserved = next(x for x in self.data()['trabajadores'] if x['id'] == w['id'])
        self.assertEqual((preserved['fotoOficial'], preserved['nombre']), (first['fotoOficial'], 'Ana Guardada'))
        # RR. HH. también puede editar y la imagen anterior se elimina.
        old_name = first['fotoOficial'].rsplit('/', 1)[-1]
        updated = rrhh.post(path, data={'archivo': (io.BytesIO(png), 'nueva.png'), 'revision': self.data()['_revision']})
        self.assertEqual(updated.status_code, 200, updated.get_json())
        second = updated.get_json()['fotoOficial']
        self.assertNotEqual(second, first['fotoOficial'])
        self.assertFalse(os.path.exists(os.path.join(self.app.instance_path, 'worker-photos', old_name)))
        self.assertTrue(os.path.exists(os.path.join(self.app.instance_path, 'worker-photos', second.rsplit('/', 1)[-1])))

    def test_cubrir_falta_filters_other_sites_available_compatible_staff(self):
        w = self.worker()
        data = self.data()
        data['turnos'] = [
            {'id': 1, 'id_global': 'MANANA', 'nombre': 'Manana', 'horaInicio': '08:00', 'horaFin': '17:00', 'estado': 'activo'},
            {'id': 2, 'id_global': 'NOCHE', 'nombre': 'Noche', 'horaInicio': '17:00', 'horaFin': '01:00', 'estado': 'activo'},
        ]

        def staff(wid, nombre, site, cargos, otros, turno, descanso, dni, **extra):
            item = {'id': wid, 'nombre': nombre, 'apellido': 'Prueba', 'dni': dni, 'sedeId': site,
                    'turnoId': turno, 'areaId': 2, 'subareaId': 2, 'estado': 'activo',
                    'cargos': cargos, 'otrosCargos': otros, 'diaDescanso': descanso}
            item.update(extra)
            data['trabajadores'].append(item)
            return item

        desc = staff(990101, 'Ana', 2, [2], [], 1, 1, '71000101', fotoOficial='/horarios-media/trabajador/' + 'a' * 32 + '.png')
        otros = staff(990102, 'Beto', 2, [3], [2], 2, 2, '71000102', areaId=3, subareaId=3)
        staff(990103, 'Carla', 2, [2], [], 1, 2, '71000103')  # ya programada en el mismo turno
        staff(990104, 'Dora', 2, [2], [], 2, 2, '71000104')  # vacaciones aprobadas
        staff(990105, 'Eva', 2, [2], [], 2, 2, '71000105')  # permiso aprobado
        staff(990106, 'Flor', 1, [2], [], 2, 1, '71000106')  # misma sede solicitante
        staff(990107, 'Gino', 2, [3], [], 2, 2, '71000107', areaId=3, subareaId=3)  # cargo no compatible
        data['planificacionDias'] = [
            {'id': 9501, 'trabajadorId': 990104, 'sedeId': 2, 'turnoId': 2, 'fecha': '2026-12-28', 'estado': 'vacaciones', 'estadoAprobacion': 'aprobado'},
            {'id': 9502, 'trabajadorId': 990105, 'sedeId': 2, 'turnoId': 2, 'fecha': '2026-12-28', 'estado': 'permiso', 'estadoAprobacion': 'aprobado'},
        ]
        row = db.session.get(AgendaPersistencia, 1)
        row.datos_json = json.dumps(data)
        db.session.commit()
        admin, local = self.client(), self.client('local')
        url = '/api/horarios/cubrir-falta?fecha=2026-12-28&puestoId=2&sedeId=1&turnoId=1&deficit=1'
        response = admin.get(url)
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertEqual((body['puesto']['id'], body['puesto']['nombre'], body['sede']['nombre'], body['turno']['nombre']), (2, 'sala_general', 'Uno', 'Manana'))
        self.assertEqual((body['fecha'], body['deficit'], body['total'], len(body['candidatos'])), ('2026-12-28', 1, 2, 2))
        self.assertEqual([c['trabajadorId'] for c in body['candidatos']], [desc['id'], otros['id']])
        first, second = body['candidatos']
        self.assertEqual((first['disponibilidadLabel'], first['disponibilidadCodigo']), ('En descanso hoy', 'en_descanso'))
        self.assertEqual((first['fotoOficial'], first['sedeOrigen'], first['cargoPrincipal'], first['otrosCargos'], first['coincidePrincipal']),
                         (desc['fotoOficial'], 'Dos', 'Admin Sala', [], True))
        self.assertEqual((second['disponibilidadLabel'], second['disponibilidadCodigo'], second['turnoActual']), ('Otro turno', 'otro_turno', 'Noche'))
        self.assertEqual((second['cargoPrincipal'], second['otrosCargos'], second['coincidePrincipal']), ('Rrhh', ['Admin Sala'], False))
        self.assertEqual(admin.get('/api/horarios/cubrir-falta?fecha=bad&puestoId=2&sedeId=1&turnoId=1').status_code, 400)
        payload = {'trabajadorId': otros['id'], 'puestoId': 2, 'sedeId': 1, 'turnoId': 1,
                   'fecha': '2026-12-28', 'deficit': 1, 'revision': body['revision']}
        self.assertEqual(local.post('/api/horarios/cubrir-falta/solicitar', json={**payload, 'revision': 'vieja'}).status_code, 409)
        not_available = local.post('/api/horarios/cubrir-falta/solicitar', json={**payload, 'trabajadorId': 990103})
        self.assertEqual((not_available.status_code, not_available.get_json()['error']), (409, 'not_available'))
        created = local.post('/api/horarios/cubrir-falta/solicitar', json=payload)
        self.assertEqual(created.status_code, 200, created.get_json())
        result = created.get_json()
        self.assertEqual((result['ok'], result['tipo'], result['estado']), (True, 'apoyo', 'Enviada'))
        request_id = result['solicitud']['id_solicitud']
        db.session.expire_all()
        row_request = db.session.get(SolicitudLaboral, request_id)
        self.assertEqual((row_request.tipo, row_request.estado, row_request.id_sede_origen, row_request.id_sede_destino,
                          row_request.fecha_inicio, row_request.fecha_fin, row_request.solicitado_por),
                         ('apoyo', 'Enviada', 2, 1, date(2026, 12, 28), date(2026, 12, 28), 'local'))
        stored = json.loads(row_request.payload_json)
        self.assertEqual((stored['origen'], stored['trabajadorId'], stored['puestoId']), ('cubrir_falta', otros['id'], 2))
        self.assertEqual(row_request.id_ficha_solicitante, FichaTrabajador.query.filter_by(dni=otros['dni']).one().id_ficha)
        duplicate = local.post('/api/horarios/cubrir-falta/solicitar', json=payload)
        self.assertEqual((duplicate.status_code, duplicate.get_json()['error']), (409, 'pending_support'))
        second_request = local.post('/api/horarios/cubrir-falta/solicitar', json={**payload, 'trabajadorId': desc['id']})
        self.assertEqual(second_request.status_code, 200, second_request.get_json())
        inbox = admin.get('/api/horarios/bandeja').get_json()
        item = next(x for x in inbox['solicitudes'] if x['id_solicitud'] == request_id)
        self.assertEqual(item['tipo'], 'apoyo')
        self.assertTrue(item['puede_resolver'])
        resolved = admin.post(f'/api/horarios/bandeja/sql/{request_id}/resolver', json={'accion': 'aprobar', 'revision': inbox['revision']})
        self.assertEqual(resolved.status_code, 200, resolved.get_json())
        db.session.expire_all()
        self.assertEqual(db.session.get(SolicitudLaboral, request_id).estado, 'Aprobada')

    def test_mi_cuenta_avatar_password_and_readonly_calendar(self):
        self._temp_instance()
        self.worker()
        data = self.data()
        admin_worker = next(x for x in data['trabajadores'] if x.get('usuarioId') == 'admin')
        official = '/horarios-media/trabajador/' + 'b' * 32 + '.png'
        admin_worker.update({'nombre': 'Rosa', 'apellido': 'Admin', 'dni': '40123456', 'fechaIngreso': '2024-03-01',
                             'diaDescanso': 1, 'fotoOficial': official, 'areaId': 1, 'subareaId': 1, 'cargos': [1], 'otrosCargos': []})
        row = db.session.get(AgendaPersistencia, 1)
        row.datos_json = json.dumps(data)
        self.admin.nombres, self.admin.apellidos, self.admin.dni = 'Rosa', 'Admin', '40123456'
        self.admin.foto_perfil_url = '/media/profile/old.png'
        db.session.commit()
        admin = self.client()
        body = admin.get('/api/horarios/mi-cuenta').get_json()
        self.assertTrue(body['solo_lectura'])
        self.assertEqual((body['cuenta']['id_usuario'], body['cuenta']['foto_perfil_url']), ('admin', '/media/profile/old.png'))
        real = body['perfil_real']
        self.assertEqual((real['nombreCompleto'], real['dni'], real['sede'], real['area'], real['puesto'], real['cargoPrincipal']),
                         ('Rosa Admin', '40123456', 'Uno', 'administracion', 'administracion_general', 'Admin General'))
        self.assertEqual((real['turno'], real['diaDescansoLabel'], real['fechaIngreso'], real['fotoOficial'], real['iniciales']),
                         ('Manana', 'Lunes', '2024-03-01', official, 'RA'))
        self.assertEqual(set(body['kpis']), {'asistencias', 'tardanzas', 'descansos'})
        calendar = admin.get('/api/horarios/mi-cuenta/calendario?desde=2026-12-01&hasta=2026-12-28')
        self.assertEqual(calendar.status_code, 200, calendar.get_json())
        self.assertTrue(calendar.get_json()['solo_lectura'])
        self.assertEqual((len(calendar.get_json()['dias']), calendar.get_json()['dias'][0]['fecha']), (28, '2026-12-01'))
        for bad in ('?desde=2026-12-01&hasta=2027-03-01', '?desde=bad&hasta=bad', ''):
            invalid = admin.get('/api/horarios/mi-cuenta/calendario' + bad)
            self.assertEqual((invalid.status_code, invalid.get_json()['error']), (400, 'invalid_range'))
        # El avatar de usuario es propio y no toca la foto oficial de RR. HH.
        png = b'\x89PNG\r\n\x1a\n' + bytes(range(16))
        avatar = admin.post('/api/horarios/mi-cuenta/avatar', data={'archivo': (io.BytesIO(png), 'avatar.png')})
        self.assertEqual(avatar.status_code, 200, avatar.get_json())
        avatar_url = avatar.get_json()['foto_perfil_url']
        self.assertTrue(avatar_url.startswith('/media/profile/') and avatar_url.endswith('.png'))
        self.assertIn('no fue modificada', avatar.get_json()['message'])
        self.assertEqual(admin.post('/api/horarios/mi-cuenta/avatar', data={'archivo': (io.BytesIO(b'texto'), 'a.txt')}).status_code, 400)
        self.assertIn(self.app.test_client().post('/api/horarios/mi-cuenta/avatar').status_code, (302, 401))
        db.session.expire_all()
        self.assertEqual(db.session.get(Usuario, 'admin').foto_perfil_url, avatar_url)
        refreshed = admin.get('/api/horarios/mi-cuenta').get_json()
        self.assertEqual((refreshed['cuenta']['foto_perfil_url'], refreshed['perfil_real']['fotoOficial']), (avatar_url, official))
        self.assertEqual(next(x for x in self.data()['trabajadores'] if x.get('usuarioId') == 'admin')['fotoOficial'], official)
        # Cambiar contraseña: valida actual, confirmación y fortaleza.
        password_url = '/api/horarios/mi-cuenta/password'
        self.assertTrue(all('error' in r.get_json() for r in [
            admin.post(password_url, json={'actual': 'mal', 'nueva': 'NuevaClave123', 'confirmacion': 'NuevaClave123'}),
            admin.post(password_url, json={'actual': 'test', 'nueva': 'NuevaClave123', 'confirmacion': 'OtraClave123'}),
            admin.post(password_url, json={'actual': 'test', 'nueva': 'abcdefgh', 'confirmacion': 'abcdefgh'}),
        ]))
        changed = admin.post(password_url, json={'actual': 'test', 'nueva': 'NuevaClave123', 'confirmacion': 'NuevaClave123'})
        self.assertEqual(changed.status_code, 200, changed.get_json())
        self.assertTrue(changed.get_json()['ok'])
        db.session.expire_all()
        self.assertTrue(check_password_hash(db.session.get(Usuario, 'admin').password_hash, 'NuevaClave123'))
        # Solo se sirven los assets permitidos de Mi perfil.
        self.app.template_folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates')
        css = admin.get('/mi-cuenta/assets/css/mi-cuenta.css')
        self.assertEqual(css.status_code, 200)
        self.assertIn(b'.mi-cuenta-app', css.data)
        self.assertEqual(admin.get('/mi-cuenta/assets/js/mi-cuenta.js').status_code, 200)
        self.assertEqual(admin.get('/mi-cuenta/assets/css/style.css').status_code, 404)
        # /mi-cuenta queda unificado en /perfil mediante redireccion.
        redirect = admin.get('/mi-cuenta')
        self.assertEqual(redirect.status_code, 302)
        self.assertEqual(redirect.headers['Location'], '/perfil')

    def test_bad_input_is_json_and_session_is_required(self):
        client=self.client()
        response=client.post('/api/asistencia/marcaciones',json={'id_ficha':'x','fecha':'bad','tipo':'entrada','marca_timestamp':'bad','id_sede':'x'})
        self.assertEqual(response.status_code,400); self.assertTrue(response.is_json)
        self.assertIn(self.app.test_client().get('/api/horarios/bandeja').status_code,(302,401))
