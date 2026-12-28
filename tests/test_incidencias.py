import json
import os
import unittest
from datetime import date
from io import BytesIO

from PIL import Image
from werkzeug.datastructures import MultiDict

from database import (
    db, AgendaAuditoria, AgendaPersistencia, CatalogoMerma, Incidencia, IncidenciaDetalle, Merma,
    InventarioSede, Producto, RevisionAprobacion,
)
from incidencias_module import register_incidencias
from mermas_module import register_mermas
from tests import test_horarios_service as fixture

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class IncidenciasTest(unittest.TestCase):
    def setUp(self):
        fixture.HorariosServiceTest.setUp(self)
        from flask import g

        @self.app.before_request
        def fresh_login_user():
            g.pop('_login_user', None)

        register_mermas(self.app, lambda user: [], lambda: ('Forbidden', 403), date.today)
        register_incidencias(self.app, lambda user: [], lambda: ('Forbidden', 403), date.today)
        self.app.template_folder = os.path.join(ROOT, 'templates')
        row = db.session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json)
        for worker, (nombre, apellido) in zip(data.get('trabajadores', []), [('Ana', 'Uno'), ('Beto', 'Dos')]):
            worker['nombre'], worker['apellido'] = nombre, apellido
        row.datos_json = json.dumps(data)
        db.session.add(Producto(id_producto='P1', nombre_producto='Papa', unidad='kg', costo_unitario=1.5, estado='Activo'))
        db.session.flush()
        db.session.add(InventarioSede(id_sede=1, id_producto='P1', stock_actual=45))
        db.session.add(InventarioSede(id_sede=2, id_producto='P1', stock_actual=10))
        db.session.commit()
        self.client = self.app.test_client()
        self.login('admin')

    def tearDown(self):
        fixture.HorariosServiceTest.tearDown(self)

    def login(self, user_id):
        with self.client.session_transaction() as session:
            session['_user_id'] = user_id
            session['_fresh'] = True

    def add_site_two_worker(self, wid=9901, nombre='Luis'):
        row = db.session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json)
        data['trabajadores'].append({
            'id': wid, 'nombre': nombre, 'apellido': 'Sede Dos',
            'sedeId': 2, 'turnoId': 'MANANA', 'estado': 'activo',
        })
        row.datos_json = json.dumps(data)
        db.session.commit()

    def payload(self, **changes):
        workers = self.client.get('/incidencias/personal?sede=1&turno=MANANA').json
        data = MultiDict({
            'clave_envio': 'inc-test-once', 'fecha': '2026-12-28', 'hora': '13:15',
            'sede': '1', 'turno': 'MANANA', 'incidencia': 'Tardanza', 'gravedad': 'Media',
            'area_id': '1', 'subarea_id': '1', 'descuento': 'si', 'monto': '1.50',
            'descripcion': 'Llegó tarde sin aviso.',
        })
        data.setlist('responsables', [worker['id'] for worker in workers[:2]])
        for key, value in changes.items():
            data[key] = value
        return data

    def merma_payload(self, **changes):
        workers = self.client.get('/mermas/personal?sede=1&turno=MANANA').json
        data = MultiDict({
            'clave_envio': 'mer-test-once', 'fecha': '2026-12-28', 'hora': '13:15',
            'sede': '1', 'turno': 'MANANA', 'id_producto': 'P1', 'area_id': '1',
            'subarea_id': '1', 'cantidad': '1', 'tipo_merma': 'Deteriorado',
            'descuento': 'si', 'monto': '1.50',
        })
        data.setlist('responsables', [worker['id'] for worker in workers[:2]])
        for key, value in changes.items():
            data[key] = value
        return data

    def png(self):
        image = BytesIO()
        Image.new('RGB', (3, 3), 'white').save(image, 'PNG')
        image.seek(0)
        return image

    def test_save_real_workers_split_description_and_idempotency(self):
        data = self.payload()
        response = self.client.post('/incidencias', data=data)
        self.assertEqual(response.status_code, 200, response.json)
        incidencia = db.session.get(Incidencia, response.json['id'])
        detail = db.session.get(IncidenciaDetalle, incidencia.id_incidencia)
        self.assertEqual((incidencia.id_usuario, incidencia.id_sede, incidencia.encargado), ('admin', 1, 'admin'))
        self.assertEqual((incidencia.incidencia, incidencia.proceso, incidencia.bloqueada), ('Tardanza', 'evaluacion', True))
        self.assertEqual((detail.hora, detail.turno, detail.gravedad), ('13:15', 'MANANA', 'Media'))
        self.assertEqual((detail.id_area, detail.id_subarea), (1, 1))
        self.assertEqual([p['monto'] for p in json.loads(detail.responsables_json)], ['0.75', '0.75'])
        people = json.loads(detail.responsables_json)
        self.assertTrue(all(p['cargo'] for p in people), 'Involucrados con cargo real')
        revision = RevisionAprobacion.query.filter_by(tipo='incidencia', id_referencia=incidencia.id_incidencia).one()
        self.assertEqual(revision.estado, 'registrada')
        repeat = self.client.post('/incidencias', data=data)
        self.assertEqual(repeat.json['id'], incidencia.id_incidencia)
        self.assertEqual(Incidencia.query.count(), 1)

    def test_reject_invalid_payloads_atomically(self):
        cases = (
            {'responsables': 'inventado'}, {'subarea_id': '2'}, {'incidencia': 'Inventada'},
            {'gravedad': 'Extrema'}, {'monto': '0'}, {'fecha': '2026-13-40'}, {'hora': '25:99'},
            {'descripcion': ''}, {'descripcion': 'x' * 5001}, {'clave_envio': ''},
            {'monto': 'Infinity'}, {'area_id': 'abc'},
        )
        for index, patch in enumerate(cases):
            patch = dict(patch)
            token = patch.pop('clave_envio', f'case-{index}')
            data = self.payload(**patch)
            data['clave_envio'] = token
            response = self.client.post('/incidencias', data=data)
            self.assertEqual(response.status_code, 400, (patch, response.json))
            self.assertFalse(response.json['ok'])
            self.assertTrue(response.json['message'])
        self.assertEqual(Incidencia.query.count(), 0)

    def test_no_discount_and_photo_private_permissions(self):
        response = self.client.post('/incidencias', data=self.payload(clave_envio='no-discount', descuento='no', monto='999'))
        self.assertEqual(response.status_code, 200, response.json)
        detail = db.session.get(IncidenciaDetalle, response.json['id'])
        self.assertEqual([p['monto'] for p in json.loads(detail.responsables_json)], ['0.00', '0.00'])
        self.assertEqual(float(db.session.get(Incidencia, response.json['id']).monto), 0.0)

        photo = self.png()
        with_photo = self.payload(clave_envio='with-photo', descripcion='Con evidencia')
        with_photo['foto'] = (photo, 'foto.png')
        saved = self.client.post('/incidencias', data=with_photo)
        self.assertEqual(saved.status_code, 200, saved.json)
        inc_id = saved.json['id']
        image = self.client.get(f'/incidencias/{inc_id}/evidencia')
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.mimetype, 'image/jpeg')
        self.assertIn('no-store', image.headers['Cache-Control'])
        image.close()
        bad = self.payload(clave_envio='bad-photo')
        bad['foto'] = (BytesIO(b'not an image'), 'bad.jpg')
        self.assertEqual(self.client.post('/incidencias', data=bad).status_code, 400)

        self.login('local')
        self.assertEqual(self.client.get(f'/incidencias/{inc_id}/evidencia').status_code, 200)
        self.add_site_two_worker()
        self.login('admin')
        site_two = self.payload(clave_envio='site-two-photo', sede='2', responsables='agenda:9901')
        site_two['foto'] = (self.png(), 'foto2.png')
        saved_two = self.client.post('/incidencias', data=site_two)
        self.assertEqual(saved_two.status_code, 200, saved_two.json)
        other_id = saved_two.json['id']
        self.assertEqual(db.session.get(Incidencia, other_id).id_sede, 2)
        self.login('local')
        self.assertEqual(self.client.get(f'/incidencias/{other_id}/evidencia').status_code, 403)
        db.session.add(self.rrhh)
        db.session.commit()
        self.login('rrhh')
        self.assertEqual(self.client.get(f'/incidencias/{other_id}/evidencia').status_code, 200)

    def test_site_fixed_for_local_and_admin_general_can_choose(self):
        self.login('local')
        workers = self.client.get('/incidencias/personal?sede=1&turno=MANANA').json
        self.assertTrue(workers)
        self.assertTrue(all(str(worker['sedeId']) == '1' for worker in workers))
        self.assertEqual(self.client.get('/incidencias/personal?sede=2').json, [])
        response = self.client.post('/incidencias', data=self.payload(clave_envio='local-site', sede='2'))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(db.session.get(Incidencia, response.json['id']).id_sede, 1)

        self.login('admin')
        self.add_site_two_worker()
        chosen = self.payload(clave_envio='admin-site-two', sede='2', responsables='agenda:9901')
        saved = self.client.post('/incidencias', data=chosen)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(db.session.get(Incidencia, saved.json['id']).id_sede, 2)

    def test_catalogs_permissions_and_private_assets(self):
        catalogos = self.client.get('/incidencias/catalogos')
        self.assertEqual(catalogos.status_code, 200)
        data = catalogos.json
        self.assertIn('administracion_general', [item['nombre'] for item in data['subareas']])
        self.assertTrue({'id', 'areaId', 'nombre'} <= set(data['subareas'][0]))
        self.assertIn('Tardanza', data['tipos'])
        self.assertEqual(data['gravedades'], ['Leve', 'Media', 'Grave'])
        self.assertIn('Tardanza sin aviso', data['quick_texts'])
        asset = self.client.get('/incidencias/controles/custom-select.js')
        self.assertEqual(asset.status_code, 200)
        asset.close()
        self.assertEqual(self.client.get('/incidencias/controles/private.txt').status_code, 404)
        db.session.add(self.rrhh)
        db.session.commit()
        self.login('rrhh')
        for path in ['/incidencias/personal', '/incidencias/catalogos']:
            self.assertEqual(self.client.get(path).status_code, 403)

    def test_custom_incidence_type_persists_and_deduplicates(self):
        response = self.client.post('/incidencias/tipos', json={'nombre': '  acoso   LABORAL  '})
        self.assertEqual(response.status_code, 200, response.get_json())
        data = response.get_json()
        self.assertEqual((data['tipo'], data['created']), ('Acoso laboral', True))
        self.assertIn('Acoso laboral', data['tipos'])
        self.assertEqual(CatalogoMerma.query.filter_by(categoria='tipo_incidencia').count(), 1)

        duplicate = self.client.post('/incidencias/tipos', json={'nombre': 'ACOSO   laboral'}).get_json()
        self.assertEqual((duplicate['tipo'], duplicate['created']), ('Acoso laboral', False))
        self.assertEqual(CatalogoMerma.query.filter_by(categoria='tipo_incidencia').count(), 1)

        builtin = self.client.post('/incidencias/tipos', json={'nombre': '  tardanza '}).get_json()
        self.assertEqual((builtin['tipo'], builtin['created']), ('Tardanza', False))
        self.assertEqual(CatalogoMerma.query.filter_by(categoria='tipo_incidencia').count(), 1)

        for invalid in ('', '   ', 'Otro', 'otro'):
            bad = self.client.post('/incidencias/tipos', json={'nombre': invalid})
            self.assertEqual(bad.status_code, 400, (invalid, bad.get_json()))
            self.assertFalse(bad.get_json()['ok'])

        catalogos = self.client.get('/incidencias/catalogos').get_json()
        self.assertIn('Acoso laboral', catalogos['tipos'])
        self.assertEqual(catalogos['tipos'][-1], 'Otro')
        self.assertEqual(catalogos['tipos'].count('Acoso laboral'), 1)

        saved = self.client.post('/incidencias', data=self.payload(clave_envio='custom-type', incidencia='Acoso laboral'))
        self.assertEqual(saved.status_code, 200, saved.get_json())
        self.assertEqual(db.session.get(Incidencia, saved.json['id']).incidencia, 'Acoso laboral')

        db.session.add(self.rrhh)
        db.session.commit()
        self.login('rrhh')
        denied = self.client.post('/incidencias/tipos', json={'nombre': 'Permiso'})
        self.assertEqual(denied.status_code, 403)

    def test_bandeja_timeline_vista_and_resolution_flow(self):
        with_photo = self.payload(clave_envio='flow-inc', descripcion='Incidente con evidencia')
        with_photo['foto'] = (self.png(), 'evidencia.png')
        inc_id = self.client.post('/incidencias', data=with_photo).json['id']
        mer_id = self.client.post('/mermas', data=self.merma_payload(clave_envio='flow-mer')).json['id']

        inbox = self.client.get('/api/horarios/bandeja').get_json()
        doc_inc = next(item for item in inbox['solicitudes'] if item.get('es_documento') and item['tipo'] == 'incidencia' and item['id_solicitud'] == inc_id)
        self.assertEqual(doc_inc['codigo'], f'INC-{inc_id:05d}')
        self.assertEqual(doc_inc['estado'], 'Registrada')
        self.assertEqual(doc_inc['estado_key'], 'registrada')
        self.assertEqual([p['key'] for p in doc_inc['pasos']], ['registrada', 'vista', 'resolucion'])
        self.assertEqual([p['label'] for p in doc_inc['pasos']], [
            'Registrada / En proceso', 'Vista por RR. HH. / Admin', 'Resuelta: Aprobada / Rechazada',
        ])
        self.assertEqual([p['icon'] for p in doc_inc['pasos']], ['fa-file-lines', 'fa-eye', 'fa-circle-check'])
        self.assertEqual([p['done'] for p in doc_inc['pasos']], [True, False, False])
        self.assertEqual(doc_inc['monto_por_persona'], 'S/ 0.75 c/u')
        self.assertEqual(doc_inc['evidencias'], [{'url': f'/incidencias/{inc_id}/evidencia', 'nombre': 'Evidencia fotográfica'}])
        self.assertEqual([person['cargo'] for person in doc_inc['involucrados'] if person['cargo']], [p['cargo'] for p in doc_inc['involucrados'] if p['cargo']])

        doc_mer = next(item for item in inbox['solicitudes'] if item.get('es_documento') and item['tipo'] == 'merma' and item['id_solicitud'] == mer_id)
        self.assertEqual(doc_mer['codigo'], f'MER-{mer_id:05d}')
        self.assertEqual(doc_mer['producto']['nombre'], 'Papa')
        self.assertEqual(doc_mer['producto']['cantidad'], 1.0)
        self.assertEqual(doc_mer['producto']['costo_total_texto'], 'S/ 1.50')
        self.assertEqual(doc_mer['monto_por_persona'], 'S/ 0.75 c/u')
        self.assertEqual(doc_mer['estado'], 'Registrada')

        blocked = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/resolver', json={'accion': 'aprobar'})
        self.assertEqual(blocked.status_code, 409, blocked.get_json())
        self.assertEqual(blocked.get_json()['error'], 'not_viewed')

        viewed = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/ver', json={})
        self.assertEqual(viewed.status_code, 200, viewed.get_json())
        self.assertFalse(viewed.get_json()['ya_vista'])
        doc = viewed.get_json()['documento']
        self.assertEqual(doc['estado'], 'Vista')
        self.assertTrue(doc['pasos'][1]['done'])
        self.assertEqual((doc['pasos'][1]['actor'], doc['pasos'][1]['rol']), ('admin', 'Admin General'))
        self.assertTrue(doc['pasos'][1]['fecha'])
        revision = RevisionAprobacion.query.filter_by(tipo='incidencia', id_referencia=inc_id).one()
        self.assertEqual((revision.estado, revision.visto_por), ('vista', 'admin'))
        self.assertIsNotNone(revision.visto_en)
        self.assertEqual(db.session.get(Incidencia, inc_id).proceso, 'visto')
        self.assertTrue(self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/ver', json={}).get_json()['ya_vista'])

        no_reason = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/resolver', json={'accion': 'rechazar'})
        self.assertEqual(no_reason.status_code, 400)
        self.assertEqual(no_reason.get_json()['error'], 'reason_required')

        approved = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/resolver', json={'accion': 'aprobar', 'motivo': 'Procede descuento'})
        self.assertEqual(approved.status_code, 200, approved.get_json())
        doc = approved.get_json()['documento']
        self.assertEqual((doc['estado'], doc['estado_key']), ('Aprobada', 'aprobada'))
        self.assertEqual(doc['pasos'][2]['state'], 'done')
        self.assertTrue(doc['pasos'][2]['done'])
        self.assertEqual(doc['pasos'][2]['resultado'], 'Aprobada')
        self.assertEqual((doc['pasos'][2]['actor'], doc['pasos'][2]['rol']), ('admin', 'Admin General'))
        self.assertTrue(doc['pasos'][2]['fecha'])
        self.assertEqual(doc['motivo_resolucion'], 'Procede descuento')
        self.assertFalse(doc['puede_resolver'])
        self.assertEqual(db.session.get(Incidencia, inc_id).proceso, 'aprobado')
        revision = RevisionAprobacion.query.filter_by(tipo='incidencia', id_referencia=inc_id).one()
        self.assertEqual((revision.estado, revision.resuelto_por), ('aprobada', 'admin'))
        self.assertIsNotNone(revision.resuelto_en)
        actions = {item.accion for item in AgendaAuditoria.query.all()}
        self.assertIn('marcar_vista_incidencia', actions)
        self.assertIn('aprobar_incidencia', actions)
        again = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_id}/resolver', json={'accion': 'aprobar'})
        self.assertEqual(again.status_code, 409)
        history = self.client.get('/api/horarios/bandeja').get_json()
        resolved_inc = next(item for item in history['solicitudes'] if item.get('es_documento') and item['tipo'] == 'incidencia' and item['id_solicitud'] == inc_id)
        self.assertTrue(resolved_inc['resuelto'])
        self.assertEqual((resolved_inc['estado'], resolved_inc['revisado_rol']), ('Aprobada', 'Admin General'))
        self.assertTrue(resolved_inc['revisado_en'])

        db.session.add(self.rrhh)
        db.session.commit()
        self.login('rrhh')
        blocked_m = self.client.post(f'/api/horarios/bandeja/merma/{mer_id}/resolver', json={'accion': 'aprobar'})
        self.assertEqual(blocked_m.status_code, 409)
        viewed_m = self.client.post(f'/api/horarios/bandeja/merma/{mer_id}/ver', json={})
        self.assertEqual(viewed_m.status_code, 200, viewed_m.get_json())
        self.assertEqual((viewed_m.get_json()['documento']['estado'], viewed_m.get_json()['documento']['pasos'][1]['actor']), ('Vista', 'rrhh'))
        rejected = self.client.post(f'/api/horarios/bandeja/merma/{mer_id}/resolver', json={'accion': 'rechazar', 'motivo': 'Sin sustento suficiente'})
        self.assertEqual(rejected.status_code, 200, rejected.get_json())
        doc = rejected.get_json()['documento']
        self.assertEqual((doc['estado'], doc['estado_key']), ('Rechazada', 'rechazada'))
        self.assertEqual(doc['pasos'][2]['state'], 'rejected')
        self.assertTrue(doc['pasos'][2]['done'])
        self.assertEqual(doc['pasos'][2]['resultado'], 'Rechazada')
        self.assertEqual((doc['pasos'][2]['actor'], doc['pasos'][2]['rol']), ('rrhh', 'RR. HH.'))
        self.assertEqual(doc['motivo_resolucion'], 'Sin sustento suficiente')
        revision = RevisionAprobacion.query.filter_by(tipo='merma', id_referencia=mer_id).one()
        self.assertEqual((revision.estado, revision.resuelto_por), ('rechazada', 'rrhh'))
        self.assertIn('rechazar_merma', {item.accion for item in AgendaAuditoria.query.all()})

    def test_site_scope_and_non_hr_cannot_resolve_documents(self):
        inc_site_one = self.client.post('/incidencias', data=self.payload(clave_envio='scope-one')).json['id']
        self.add_site_two_worker()
        inc_site_two = self.client.post('/incidencias', data=self.payload(clave_envio='scope-two', sede='2', responsables='agenda:9901')).json['id']
        self.login('local')
        inbox = self.client.get('/api/horarios/bandeja').get_json()
        docs = [item for item in inbox['solicitudes'] if item.get('es_documento')]
        self.assertEqual([item['id_solicitud'] for item in docs if item['tipo'] == 'incidencia'], [inc_site_one])
        self.assertEqual(self.client.post(f'/api/horarios/bandeja/incidencia/{inc_site_two}/ver', json={}).status_code, 403)
        viewed = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_site_one}/ver', json={})
        self.assertEqual(viewed.status_code, 200, viewed.get_json())
        doc = viewed.get_json()['documento']
        self.assertFalse(doc['puede_resolver'])
        self.assertEqual((doc['pasos'][1]['actor'], doc['pasos'][1]['rol']), ('local', 'Admin Sala'))
        denied = self.client.post(f'/api/horarios/bandeja/incidencia/{inc_site_one}/resolver', json={'accion': 'aprobar'})
        self.assertEqual(denied.status_code, 403)

    def test_legacy_incidencia_without_detail_supports_vista_and_history(self):
        legacy = Incidencia(
            fecha=date(2026, 12, 27), mes='2026-12', incidencia='Tardanza', descripcion='Registro histórico',
            responsable='Ana Uno', encargado='admin', descuento=False, monto=0.0,
            proceso='evaluacion', id_sede=1, id_usuario='admin', bloqueada=True,
        )
        db.session.add(legacy)
        db.session.commit()
        inbox = self.client.get('/api/horarios/bandeja').get_json()
        doc = next(item for item in inbox['solicitudes'] if item.get('es_documento') and item['tipo'] == 'incidencia' and item['id_solicitud'] == legacy.id_incidencia)
        self.assertEqual(doc['estado'], 'Registrada')
        self.assertEqual(doc['involucrados'][0]['nombre'], 'Ana Uno')
        self.assertEqual(doc['clasificacion']['gravedad'], 'No especificada')
        self.assertEqual(doc['monto_por_persona'], '')
        self.assertEqual(doc['evidencias'], [])
        viewed = self.client.post(f'/api/horarios/bandeja/incidencia/{legacy.id_incidencia}/ver', json={})
        self.assertEqual(viewed.status_code, 200, viewed.get_json())
        self.assertEqual(db.session.get(Incidencia, legacy.id_incidencia).proceso, 'visto')
        self.assertEqual(RevisionAprobacion.query.filter_by(tipo='incidencia', id_referencia=legacy.id_incidencia).one().estado, 'vista')
        approved = self.client.post(f'/api/horarios/bandeja/incidencia/{legacy.id_incidencia}/resolver', json={'accion': 'aprobar'})
        self.assertEqual(approved.status_code, 200, approved.get_json())
        self.assertEqual(db.session.get(Incidencia, legacy.id_incidencia).proceso, 'aprobado')
        self.assertEqual(approved.get_json()['documento']['estado'], 'Aprobada')


if __name__ == '__main__':
    unittest.main()
