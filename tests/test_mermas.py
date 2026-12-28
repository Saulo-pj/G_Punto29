import json
import os
import unittest
from datetime import date
from decimal import Decimal
from io import BytesIO
from PIL import Image
from werkzeug.datastructures import MultiDict
from tests import test_horarios_service as fixture
from database import db, Producto, InventarioSede, Merma, MermaDetalle, MovimientoInventario, AgendaPersistencia
from mermas_module import register_mermas
from mermas_service import reparto


class MermasTest(unittest.TestCase):
    def setUp(self):
        fixture.HorariosServiceTest.setUp(self)
        from flask import g
        @self.app.before_request
        def fresh_login_user(): g.pop('_login_user', None)
        register_mermas(self.app, lambda user: [], lambda: ('Forbidden', 403), date.today)
        db.session.add(Producto(id_producto='P1', nombre_producto='Papa', unidad='kg', costo_unitario=1.5, estado='Activo'))
        db.session.flush()
        db.session.add(InventarioSede(id_sede=1, id_producto='P1', stock_actual=45))
        db.session.add(InventarioSede(id_sede=2, id_producto='P1', stock_actual=10))
        db.session.commit()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True

    def tearDown(self):
        fixture.HorariosServiceTest.tearDown(self)

    def payload(self, **changes):
        workers = self.client.get('/mermas/personal?sede=1&turno=MANANA').json
        data = MultiDict({'clave_envio': 'test-once', 'fecha': '2026-12-28', 'hora': '13:15',
                          'sede': '1', 'turno': 'MANANA', 'id_producto': 'P1', 'area_id': '1',
                          'subarea_id': '1', 'cantidad': '1', 'tipo_merma': 'Deteriorado',
                          'descuento': 'si', 'monto': '1.50', 'id_usuario': 'forged', 'costo_unitario': '999'})
        data.setlist('responsables', [w['id'] for w in workers[:2]])
        for key, value in changes.items(): data[key] = value
        return data

    def test_save_real_workers_split_stock_and_idempotency(self):
        data = self.payload()
        response = self.client.post('/mermas', data=data)
        self.assertEqual(response.status_code, 200, response.json)
        merma = db.session.get(Merma, response.json['id'])
        detail = db.session.get(MermaDetalle, merma.id_merma)
        self.assertEqual(merma.id_usuario, 'admin')
        self.assertEqual(merma.costo_total, 1.5)
        self.assertEqual([p['monto'] for p in json.loads(detail.responsables_json)], ['0.75', '0.75'])
        self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 44)
        self.assertEqual(self.client.post('/mermas', data=data).json['id'], merma.id_merma)
        self.assertEqual(Merma.query.count(), 1)
        self.assertEqual(MovimientoInventario.query.count(), 1)

    def test_reject_fake_worker_bad_area_nan_and_stock_atomically(self):
        for patch in ({'responsables':'inventado'}, {'subarea_id':'2'}, {'cantidad':'NaN'}, {'cantidad':'46'}, {'monto':'Infinity'}):
            response = self.client.post('/mermas', data=self.payload(**patch))
            self.assertEqual(response.status_code, 400, response.json)
            self.assertEqual(Merma.query.count(), 0)
            self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 45)

    def test_site_scope_is_fixed_and_roster_has_only_persisted_workers(self):
        row = db.session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json)
        data['trabajadores'].append({'id':999, 'nombre':'Otra', 'apellido':'Sede', 'sedeId':2, 'turnoId':'MANANA', 'estado':'activo'})
        row.datos_json = json.dumps(data); db.session.commit()
        with self.client.session_transaction() as session: session['_user_id'] = 'local'
        workers = self.client.get('/mermas/personal?sede=2').json
        self.assertTrue(workers)
        self.assertTrue(all(str(w['sedeId']) == '1' for w in workers))
        response = self.client.post('/mermas', data=self.payload(sede='2'))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(db.session.get(Merma, response.json['id']).id_sede, 1)

    def test_photo_verified_stored_and_private(self):
        image = BytesIO(); Image.new('RGB', (2,2)).save(image, 'PNG'); image.seek(0)
        data = self.payload(); data['foto'] = (image, 'foto.png')
        response = self.client.post('/mermas', data=data)
        self.assertEqual(response.status_code, 200, response.json)
        photo = self.client.get(f"/mermas/{response.json['id']}/evidencia")
        self.assertEqual(photo.status_code, 200)
        self.assertEqual(photo.mimetype, 'image/jpeg')
        self.assertIn('no-store', photo.headers['Cache-Control'])
        bad = self.payload(clave_envio='bad-photo'); bad['foto'] = (BytesIO(b'not an image'), 'bad.jpg')
        self.assertEqual(self.client.post('/mermas', data=bad).status_code, 400)
        self.assertEqual(Merma.query.count(), 1)

    def test_no_discount_and_rounding_preserve_total(self):
        result = reparto(Decimal('1.00'), 3)
        self.assertEqual(result, [Decimal('.34'), Decimal('.33'), Decimal('.33')])
        response = self.client.post('/mermas', data=self.payload(descuento='no', monto='999'))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(db.session.get(MermaDetalle, response.json['id']).monto, Decimal('0'))

    def test_new_product_total_auto_discount_without_stock_movement(self):
        data = self.payload(clave_envio='new-product', id_producto='__nuevo__', nombre_producto_nuevo='Salsa especial',
                            unidad='kg', costo_unitario='2.50', cantidad='2', monto='', descuento='si')
        response = self.client.post('/mermas', data=data)
        self.assertEqual(response.status_code, 200, response.json)
        merma = db.session.get(Merma, response.json['id'])
        detail = db.session.get(MermaDetalle, merma.id_merma)
        product = db.session.get(Producto, merma.id_producto)
        self.assertEqual((product.nombre_producto, product.unidad, product.costo_unitario), ('Salsa especial', 'kg', 2.5))
        self.assertEqual((merma.costo_total, merma.cantidad, merma.unidad), (5.0, 2.0, 'kg'))
        self.assertEqual(detail.monto, Decimal('5.00'))
        self.assertEqual([p['monto'] for p in json.loads(detail.responsables_json)], ['2.50', '2.50'])
        self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 45)
        self.assertEqual(MovimientoInventario.query.count(), 0)

    def test_admin_general_site_scope_and_stock_per_site(self):
        row = db.session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json)
        data['trabajadores'].append({'id': 9901, 'nombre': 'Luis', 'apellido': 'Sede Dos', 'sedeId': 2, 'turnoId': 'MANANA', 'estado': 'activo'})
        row.datos_json = json.dumps(data); db.session.commit()
        products = self.client.get('/mermas/productos?sede=2').json
        self.assertEqual(next(p for p in products if p['id'] == 'P1')['stock'], 10)
        response = self.client.post('/mermas', data=self.payload(clave_envio='site-two', sede='2', responsables='agenda:9901'))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(db.session.get(Merma, response.json['id']).id_sede, 2)
        self.assertEqual(db.session.get(InventarioSede, (2, 'P1')).stock_actual, 9)
        self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 45)
        movement = MovimientoInventario.query.one()
        self.assertEqual(movement.id_sede, 2)

    def test_clear_validation_messages_do_not_touch_stock(self):
        cases = ({'fecha': ''}, {'fecha': '2026-13-40'}, {'hora': ''}, {'hora': '25:99'}, {'area_id': 'abc'},
                 {'sede': 'abc'}, {'observaciones': 'x' * 5001},
                 {'id_producto': '__nuevo__', 'nombre_producto_nuevo': ''})
        for index, patch in enumerate(cases):
            response = self.client.post('/mermas', data=self.payload(clave_envio=f'case-{index}', **patch))
            self.assertEqual(response.status_code, 400, (patch, response.json))
            self.assertFalse(response.json['ok'])
            self.assertTrue(response.json['message'])
        self.assertEqual(Merma.query.count(), 0)
        self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 45)

    def test_permissions_catalogs_and_private_assets(self):
        db.session.add(self.rrhh); db.session.commit()
        with self.client.session_transaction() as session: session['_user_id'] = 'rrhh'
        for path in ['/mermas/personal', '/mermas/productos', '/mermas/catalogos']:
            self.assertEqual(self.client.get(path).status_code, 403)
        with self.client.session_transaction() as session: session['_user_id'] = 'admin'
        subareas = self.client.get('/mermas/catalogos').json['subareas']
        self.assertIn('administracion_general', [item['nombre'] for item in subareas])
        self.assertTrue(all({'id', 'areaId', 'nombre'} <= set(item) for item in subareas))
        self.app.template_folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates')
        asset = self.client.get('/mermas/controles/custom-select.js')
        self.assertEqual(asset.status_code, 200)
        asset.close()
        self.assertEqual(self.client.get('/mermas/controles/private.txt').status_code, 404)


if __name__ == '__main__': unittest.main()
