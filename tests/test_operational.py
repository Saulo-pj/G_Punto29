import io
import json
import os
import unittest
from datetime import datetime
from unittest.mock import patch
from database import (db, Rol, Sede, Turno, Usuario, Producto, InventarioSede,
                      ChecklistPedido, DetallePedido, PermisoRol, OperacionLocal, Area, AreaSede, AreaSedeRol)


class OperationalRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, DATABASE_URL='sqlite:///:memory:', SECRET_KEY='operational-tests'):
            from app import create_app
            cls.app = create_app()
        cls.app.config['TESTING'] = True

    def setUp(self):
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            db.session.add_all([Rol(id_rol=1, nombre_rol='admin_general'), Rol(id_rol=2, nombre_rol='cocinero'), Rol(id_rol=3, nombre_rol='admin_almacen'), Sede(id_sede=1, nombre_sede='Almacén'), Sede(id_sede=2, nombre_sede='Restaurante'), Turno(id_turno='NA', nombre_turno='N/A')])
            db.session.flush()
            db.session.add_all([Usuario(id_usuario='general', username='general', password_hash='x', id_rol=1, id_sede=1, id_turno='NA'), Usuario(id_usuario='chef', username='chef', password_hash='x', id_rol=2, id_sede=2, id_turno='NA'), Usuario(id_usuario='warehouse', username='warehouse', password_hash='x', id_rol=3, id_sede=1, id_turno='NA'), Producto(id_producto='P1', nombre_producto='Arroz', unidad='kg', area='cocina', id_area='Abarrotes'), Producto(id_producto='P2', nombre_producto='Zanahoria', unidad='kg', area='cocina', id_area='Verduras')])
            db.session.flush()
            db.session.add_all([InventarioSede(id_sede=1, id_producto='P1', stock_actual=20), InventarioSede(id_sede=2, id_producto='P1', stock_actual=3), ChecklistPedido(id_pedido=1, id_sede=2, id_turno='NA', id_usuario='chef', fecha=datetime(2026,10,15), estado_general='Finalizado')])
            db.session.flush()
            db.session.add(DetallePedido(id_detalle=1, id_pedido=1, id_usuario='chef', id_producto='P1', cantidad_pedida=2, cantidad_entregada=2))
            db.session.commit()
        self.general, self.chef, self.warehouse = [self.client(owner) for owner in ('general','chef','warehouse')]

    def client(self, owner):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(_user_id=owner, _fresh=True, _csrf_token='token', app_date='2026-10-15')
        return client

    def post(self, client, url, data, operation=None):
        headers = {'X-CSRFToken':'token', 'X-Requested-With':'XMLHttpRequest'}
        if operation: headers['X-Operation-ID'] = operation
        return client.post(url, data=data, headers=headers)

    def prepare_dispatch(self):
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).estado_general = 'Pendiente'
            db.session.get(DetallePedido, 1).cantidad_entregada = 0
            db.session.add(DetallePedido(id_detalle=2, id_pedido=1, id_usuario='chef',
                                         id_producto='P2', cantidad_pedida=4, cantidad_entregada=0))
            db.session.add(InventarioSede(id_sede=1, id_producto='P2', stock_actual=10))
            db.session.commit()

    def test_print_reads_live_selection_without_saving_dispatch(self):
        self.prepare_dispatch()
        for selected in (True, False):
            response = self.post(self.warehouse, '/pedidos/1/imprimir', {
                'formato': '80mm', 'dispatch_lines': json.dumps([
                    {'id_detalle': '1', 'selected': selected, 'cantidad_entregada': '2'},
                    {'id_detalle': '2', 'selected': selected, 'cantidad_entregada': '4'},
                ])})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
            text = response.get_data(as_text=True)
            self.assertIn('No hay productos pendientes por falta de stock.' if selected else 'No hay productos enviados.', text)
        with self.app.app_context():
            self.assertEqual(db.session.get(DetallePedido, 1).cantidad_entregada, 0)
            self.assertEqual(db.session.get(ChecklistPedido, 1).estado_general, 'Pendiente')

    def test_dispatch_saves_live_selection_and_send_atomically_with_idempotent_retry(self):
        self.prepare_dispatch()
        data = {'action': 'mark_sent', 'id_pedido': '1', 'dispatch_lines': json.dumps([
            {'id_detalle': '1', 'selected': True, 'cantidad_entregada': '3'},
            {'id_detalle': '2', 'selected': True, 'cantidad_entregada': '5'},
        ])}
        for _ in range(2):
            response = self.post(self.warehouse, '/pedidos', data, 'dispatch-snapshot')
            self.assertEqual(response.status_code, 204, response.get_data(as_text=True))
        with self.app.app_context():
            self.assertEqual(db.session.get(ChecklistPedido, 1).estado_general, 'Enviado')
            self.assertEqual(db.session.get(ChecklistPedido, 1).id_ultimo_usuario, 'warehouse')
            self.assertIsNotNone(db.session.get(ChecklistPedido, 1).actualizado_en)
            self.assertEqual(db.session.get(DetallePedido, 1).cantidad_entregada, 3)
            self.assertEqual(db.session.get(DetallePedido, 2).cantidad_entregada, 5)
            self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 17)
            self.assertEqual(db.session.get(InventarioSede, (1, 'P2')).stock_actual, 5)
        late = self.post(self.warehouse, '/pedidos', {'action': 'save_dispatch_line', 'id_detalle': '1',
                                                     'cantidad_entregada': '0'}, 'late-dispatch')
        self.assertEqual(late.status_code, 409)


    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_open_site_shift_reuses_one_list_and_pending_edits_survive_confirmation(self, _):
        self.prepare_dispatch()
        first = self.post(self.chef, '/checklist?fecha=2026-10-16', {'action': 'new_list'})
        second = self.post(self.chef, '/checklist?fecha=2026-10-16', {'action': 'new_list'})
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(first.location, second.location)
        self.assertEqual(self.chef.get(first.location).status_code, 200)
        self.assertEqual(self.chef.get(second.location).status_code, 200)
        self.assertEqual(self.post(self.chef, '/checklist?pedido_id=1', {
            'action': 'qty_set', 'id_detalle': '1', 'cantidad_pedida': '5'
        }).status_code, 204)
        self.assertEqual(self.post(self.warehouse, '/pedidos', {
            'action': 'mark_sent', 'id_pedido': '1', 'dispatch_lines': json.dumps([
                {'id_detalle': '1', 'selected': True, 'cantidad_entregada': '5'},
                {'id_detalle': '2', 'selected': False, 'cantidad_entregada': '4'},
            ])
        }, 'confirm-independent').status_code, 204)
        self.assertEqual(self.post(self.chef, '/checklist?pedido_id=1', {
            'action': 'qty_set', 'id_detalle': '1', 'cantidad_pedida': '7'
        }).status_code, 409)
        third = self.post(self.chef, '/checklist', {'action': 'new_list'})
        self.assertEqual(third.status_code, 302)
        old = self.chef.get('/checklist?pedido_id=1').get_data(as_text=True)
        self.assertIn('receive-form', old)
        self.assertNotIn('qty-counter-form', old)
        for operation in ('receive-1', 'receive-retry'):
            response = self.post(self.chef, '/checklist?pedido_id=1', {
                'action': 'confirm_item', 'id_detalle': '1',
            }, operation)
            self.assertEqual(response.status_code, 204, response.get_data(as_text=True))
        with self.app.app_context():
            self.assertEqual(db.session.get(ChecklistPedido, 1).estado_general, 'Finalizado')
            self.assertEqual(db.session.get(InventarioSede, (2, 'P1')).stock_actual, 8)
            self.assertEqual(ChecklistPedido.query.count(), 2)

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 16, 12))
    def test_pending_previous_day_accepts_offline_edit_and_receipt(self, _):
        self.prepare_dispatch()
        response = self.post(self.chef, '/checklist?pedido_id=1&fecha=2026-10-15', {
            'action': 'qty_set', 'id_detalle': '1', 'cantidad_pedida': '3',
        }, 'delayed-edit')
        self.assertEqual(response.status_code, 204)
        self.assertIn('qty-counter-form', self.chef.get('/checklist?pedido_id=1&fecha=2026-10-15').get_data(as_text=True))
        self.assertEqual(self.post(self.chef, '/checklist?fecha=2026-10-15', {'action': 'new_list'}).status_code, 409)

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_calendar_change_drops_previous_order_selection(self, _):
        response = self.chef.post('/set-app-date', data={'app_date': '2026-10-16'}, headers={
            'X-CSRFToken': 'token', 'Referer': 'http://localhost/checklist?pedido_id=1&fecha=2026-10-15',
        })
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('pedido_id', response.location)
        self.assertEqual(self.chef.get(response.location).status_code, 200)

    def test_missing_dispatch_is_an_error_even_without_offline_operation_id(self):
        response = self.post(self.warehouse, '/pedidos', {'action': 'mark_sent', 'id_pedido': '999'})
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json['ok'])

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_cook_cannot_select_or_edit_another_site_order(self, _):
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).id_sede = 1
            db.session.get(ChecklistPedido, 1).estado_general = 'Pendiente'
            db.session.commit()
        self.assertEqual(self.chef.get('/checklist?pedido_id=1').status_code, 403)
        response = self.post(self.chef, '/checklist?pedido_id=1', {
            'action': 'qty_set', 'id_detalle': '1', 'cantidad_pedida': '10',
        })
        self.assertEqual(response.status_code, 403)

    def test_dispatch_invalid_batch_rolls_back_all_lines_inventory_and_receipt(self):
        self.prepare_dispatch()
        for bad_line in [
            {'id_detalle': '2', 'selected': True, 'cantidad_entregada': '999'},
            {'id_detalle': '9999', 'selected': True, 'cantidad_entregada': '1'},
            {'id_detalle': '1', 'selected': True, 'cantidad_entregada': '1'},
            {'id_detalle': '2', 'selected': True, 'cantidad_entregada': 'NaN'},
        ]:
            data = {'action': 'mark_sent', 'id_pedido': '1', 'dispatch_lines': json.dumps([
                {'id_detalle': '1', 'selected': True, 'cantidad_entregada': '3'}, bad_line,
            ])}
            self.assertEqual(self.post(self.warehouse, '/pedidos', data, 'invalid-batch').status_code, 409)
            with self.app.app_context():
                self.assertEqual(db.session.get(ChecklistPedido, 1).estado_general, 'Pendiente')
                self.assertEqual(db.session.get(DetallePedido, 1).cantidad_entregada, 0)
                self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, 20)
                self.assertIsNone(db.session.get(OperacionLocal, 'invalid-batch'))

    def test_dispatch_validates_actual_empty_selection_instead_of_old_server_values(self):
        self.prepare_dispatch()
        with self.app.app_context():
            db.session.get(DetallePedido, 1).cantidad_entregada = 2
            db.session.commit()
        response = self.post(self.warehouse, '/pedidos', {
            'action': 'mark_sent', 'id_pedido': '1', 'dispatch_lines': json.dumps([
                {'id_detalle': '1', 'selected': False, 'cantidad_entregada': '2'},
                {'id_detalle': '2', 'selected': False, 'cantidad_entregada': '4'},
            ]),
        })
        self.assertEqual(response.status_code, 409)
        with self.app.app_context():
            self.assertEqual(db.session.get(ChecklistPedido, 1).estado_general, 'Pendiente')

    def test_final_checklist_admin_edit_and_idempotent_retry(self):
        page = self.general.get('/checklist?pedido_id=1&tab=list').get_data(as_text=True)
        topbar = page.partition('<header class="topbar">')[2].partition('</header>')[0]
        self.assertIn('qty-counter-form', page)
        self.assertIn('id="app-reload" class="p29-refresh-button"', page)
        self.assertNotIn('logo-box', topbar)
        self.assertLess(topbar.index('app-reload-wrap'), topbar.index('date-box-form'))
        self.assertIn('p29-qty-control', page)
        self.assertIn('p29-save-list-button', page)
        self.assertIn('Guardar', page)
        data = dict(action='qty_set', id_detalle='1', pedido_id='1', cantidad_pedida='7', expected_qty='2')
        self.assertEqual(self.post(self.general, '/checklist?pedido_id=1', data, 'one').status_code, 204)
        self.assertEqual(self.post(self.general, '/checklist?pedido_id=1', data, 'one').status_code, 204)
        with self.app.app_context():
            self.assertEqual(db.session.get(DetallePedido,1).cantidad_pedida, 7)
            self.assertEqual(db.session.get(ChecklistPedido,1).estado_general,'Finalizado')
            self.assertEqual(OperacionLocal.query.count(),1)

    def test_checklist_batch_commits_prefix_and_replays_by_uuid(self):
        def change(number, expected, amount):
            return {
                'client_uuid': f'00000000-0000-4000-8000-{number:012}',
                'fields': {'action': 'qty_set', 'id_detalle': '1', 'pedido_id': '1',
                           'expected_qty': str(expected), 'cantidad_pedida': str(amount)},
            }

        changes = [change(1, 2, 5), change(2, 5, 9), change(3, 5, 11)]
        for _ in range(2):
            result = self.general.post('/api/checklist/batch', json={'changes': changes},
                                       headers={'X-CSRFToken': 'token'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['applied'], [entry['client_uuid'] for entry in changes[:2]])
            self.assertIn('otro dispositivo', result.json['message'])
        with self.app.app_context():
            self.assertEqual(db.session.get(DetallePedido, 1).cantidad_pedida, 9)
            self.assertEqual(OperacionLocal.query.count(), 2)

    def test_orders_include_both_shifts_without_repeated_products(self):
        with self.app.app_context():
            db.session.add_all([Turno(id_turno='AM', nombre_turno='Mañana'),
                                Turno(id_turno='PM', nombre_turno='Noche')])
            db.session.flush()
            db.session.get(ChecklistPedido, 1).id_turno = 'AM'
            db.session.add_all([
                ChecklistPedido(id_pedido=2, id_sede=2, id_turno='PM', id_usuario='chef',
                                fecha=datetime(2026, 10, 16, 3), estado_general='Pendiente'),
                ChecklistPedido(id_pedido=3, id_sede=2, id_turno='AM', id_usuario='chef',
                                fecha=datetime(2026, 10, 16), estado_general='Pendiente'),
            ])
            db.session.flush()
            db.session.add(DetallePedido(id_detalle=2, id_pedido=1, id_usuario='chef',
                                         id_producto='P1', cantidad_pedida=4))
            db.session.commit()
        page = self.warehouse.get('/pedidos?sede=2&pedido_id=1').get_data(as_text=True)
        self.assertIn('Mañana', page)
        self.assertIn('Noche', page)
        self.assertNotIn('pedido_id=3', page)
        self.assertEqual(page.count('name="id_detalle"'), 1)
        catalog = self.general.get('/api/offline/bootstrap')
        self.assertEqual(catalog.headers['X-App-Date'], '2026-10-15')
        self.assertIn('/pedidos', catalog.json['modules'])

    def test_duplicate_accounts_are_consolidated_in_orders_and_print(self):
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).estado_general = 'Pendiente'
            db.session.get(DetallePedido, 1).cantidad_entregada = 0
            db.session.add(DetallePedido(
                id_detalle=2,
                id_pedido=1,
                id_usuario='chef',
                id_producto='P1',
                cantidad_pedida=1,
                cantidad_entregada=0,
                area_destino='Cocina',
            ))
            db.session.commit()

        page = self.warehouse.get('/pedidos?pedido_id=1').get_data(as_text=True)
        self.assertEqual(page.count('name="id_detalle"'), 1)
        self.assertIn('data-requested-qty="3"', page)

        response = self.post(self.warehouse, '/pedidos', {
            'action': 'save_dispatch_line',
            'pedido_id': '1',
            'id_detalle': '1',
            'cantidad_entregada': '3',
            'enviar_linea': 'on',
        })
        self.assertEqual(response.status_code, 204)
        with self.app.app_context():
            rows = DetallePedido.query.filter_by(id_pedido=1, id_producto='P1').order_by(DetallePedido.id_detalle).all()
            self.assertEqual(sum(row.cantidad_entregada or 0 for row in rows), 3)

        ticket = self.warehouse.get('/pedidos/1/imprimir?formato=80mm').get_data(as_text=True)
        self.assertIn('Arroz', ticket)
        sending_end = ticket.find('NO ENVIADO - SIN STOCK')
        sending_section = ticket[:sending_end]
        missing_section = ticket[sending_end:]
        self.assertEqual(sending_section.count('Arroz'), 1)
        self.assertNotIn('Arroz', missing_section)

    def test_orders_and_tickets_include_all_site_accounts_and_areas(self):
        from flask import template_rendered

        with self.app.app_context():
            db.session.add(Rol(id_rol=4, nombre_rol='admin_sala'))
            db.session.flush()
            db.session.add_all([
                PermisoRol(id_rol=role_id, modulo='pedidos', lectura=True, escritura=True)
                for role_id in (2, 4)
            ])
            db.session.add(Usuario(id_usuario='sala', username='sala', password_hash='x',
                                   id_rol=4, id_sede=2, id_turno='NA'))
            for index, area in enumerate(('Salón', 'Barra', 'Oficina'), start=3):
                db.session.add(Producto(id_producto=f'P{index}', nombre_producto=f'Producto {area}',
                                        unidad='kg', area=area, id_area='Otros'))
            db.session.flush()
            for index, area in enumerate(('Salón', 'Barra', 'Oficina'), start=3):
                db.session.add(DetallePedido(id_pedido=1, id_usuario='sala', id_producto=f'P{index}',
                                             cantidad_pedida=index, cantidad_entregada=1, area_destino=area))
            db.session.add(DetallePedido(id_pedido=1, id_usuario='sala', id_producto='P1',
                                         cantidad_pedida=5, cantidad_entregada=1, area_destino='Salón'))
            # Different site, date and shift must not contribute to this order.
            db.session.add(Turno(id_turno='PM', nombre_turno='Noche'))
            db.session.flush()
            for order_id, site, shift, day in ((2, 1, 'NA', 15), (3, 2, 'NA', 16), (4, 2, 'PM', 15)):
                db.session.add(ChecklistPedido(id_pedido=order_id, id_sede=site, id_turno=shift,
                                               id_usuario='sala', fecha=datetime(2026, 10, day),
                                               estado_general='Finalizado'))
                db.session.flush()
                db.session.add(DetallePedido(id_pedido=order_id, id_usuario='sala', id_producto='P1',
                                             cantidad_pedida=100, cantidad_entregada=100))
            db.session.commit()

        contexts = []
        def capture(sender, template, context, **extra):
            contexts.append(context)

        expected = {'P1': (7, 3), 'P3': (3, 1), 'P4': (4, 1), 'P5': (5, 1)}
        with template_rendered.connected_to(capture, self.app):
            for client in (self.warehouse,):
                for url, key in (('/pedidos?sede=2&pedido_id=1', 'selected_items'),
                                 ('/pedidos/1/imprimir?formato=A4', 'items'),
                                 ('/pedidos/1/imprimir?formato=80mm', 'items')):
                    response = client.get(url)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual({p.id_producto: (d.cantidad_pedida, d.cantidad_entregada)
                                      for d, p in contexts[-1][key]}, expected)
                    for name in ('Arroz', 'Producto Salón', 'Producto Barra', 'Producto Oficina'):
                        self.assertIn(name, response.get_data(as_text=True))
        self.assertEqual(self.chef.get('/pedidos?pedido_id=2').status_code, 403)
        self.assertEqual(self.chef.get('/pedidos/2/imprimir').status_code, 403)
        self.assertEqual(self.client('sala').get('/pedidos?sede=2&pedido_id=1').status_code, 403)

    def test_conflicting_quantity_stops_sync_without_receipt(self):
        data = dict(action='qty_set', id_detalle='1', pedido_id='1', cantidad_pedida='7', expected_qty='5')
        self.assertEqual(self.post(self.general,'/checklist?pedido_id=1',data,'conflict').status_code,409)
        with self.app.app_context():
            self.assertEqual(db.session.get(DetallePedido,1).cantidad_pedida,2)
            self.assertEqual(OperacionLocal.query.count(),0)

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_cook_calendar_and_warehouse_commit_are_enforced_by_the_server(self, _):
        day = '2026-10-16'
        with self.app.app_context():
            order = db.session.get(ChecklistPedido, 1)
            order.estado_general = 'Borrador'
            db.session.commit()
        self.assertEqual(self.chef.get('/checklist?fecha=' + day).status_code, 200)
        self.assertEqual(self.chef.get('/checklist?fecha=2026-10-17').status_code, 409)
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).estado_general = 'Pendiente'
            db.session.commit()
        self.assertEqual(self.chef.get('/checklist?fecha=' + day).status_code, 200)
        self.assertEqual(self.post(self.warehouse, '/pedidos', {'action': 'mark_sent', 'id_pedido': '1'}).status_code, 204)
        page = self.chef.get('/checklist').get_data(as_text=True)
        self.assertIn('Bloqueado por Almacén', page)
        self.assertNotIn('qty-counter-form', page)
        self.assertEqual(self.chef.post('/api/checklist/batch', json={'changes': [{
            'client_uuid': '10000000-0000-4000-8000-000000000001',
            'fields': {'action': 'qty_set', 'id_detalle': '1', 'cantidad_pedida': '3'},
        }]}, headers={'X-CSRFToken': 'token'}).json['applied'], [])
        historical = self.post(self.chef, '/checklist?fecha=2026-10-14', {'action': 'send_list'})
        self.assertEqual(historical.status_code, 403)

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_csrf_is_required_for_upload_and_session_refresh(self, _):
        self.assertEqual(self.chef.get('/api/session/csrf').json,dict(token='token',user='chef'))
        invalid = self.chef.post('/checklist', data={'action':'import_template', 'template_file':(io.BytesIO(b'[]'),'template.json')}, headers={'X-Requested-With':'XMLHttpRequest'})
        self.assertEqual(invalid.status_code,403)
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).estado_general = 'Borrador'
            db.session.commit()
        valid = self.chef.post('/checklist', data={'action':'import_template', 'csrf_token':'token', 'template_file':(io.BytesIO(b'["P1"]'),'template.json')})
        self.assertEqual(valid.status_code,302)
        self.assertIn('name="csrf_token"',self.chef.get('/checklist?tab=edit').get_data(as_text=True))

    def test_inventory_rows_are_scoped_and_catalog_keeps_site_stock(self):
        inventory_page = self.general.get('/inventario').get_data(as_text=True)
        self.assertIn('title="Descargar plantilla .xlsx"', inventory_page)
        self.assertIn('id="btn-open-inv-import"', inventory_page)
        self.assertIn('/inventario/export', inventory_page)
        from app import _inventory_query_for_user, _get_checklist_catalog
        with self.app.test_request_context('/inventario'):
            user = db.session.get(Usuario,'warehouse')
            self.assertEqual(len(_inventory_query_for_user(user).all()),1)
            self.assertEqual({p.id_producto for p in _get_checklist_catalog(user)}, {'P1','P2'})
        data=dict(action='upsert_product',id_producto='P1',nombre_producto='Arroz integral', unidad='kg',area='cocina',id_area='Abarrotes',stock_actual='25',id_sede='1')
        self.assertEqual(self.post(self.warehouse,'/inventario',data).status_code,200)
        with self.app.app_context():
            self.assertEqual(db.session.get(Producto,'P1').nombre_producto,'Arroz integral')
            self.assertEqual(db.session.get(InventarioSede,(2,'P1')).stock_actual,3)
            self.assertIsNotNone(db.session.get(InventarioSede,(1,'P2')))
            self.assertIsNone(db.session.get(InventarioSede,(2,'P2')))

    def test_inventory_subarea_filter_lists_all_then_only_selected_area_links(self):
        from database import Area, Subarea
        with self.app.app_context():
            cocina = Area(nombre_area='COCINA 1', nombre_normalizado='cocina_1', activo=True)
            sala = Area(nombre_area='sala', nombre_normalizado='sala', activo=True)
            db.session.add_all([cocina, sala])
            db.session.flush()
            db.session.add_all([
                Subarea(id_area=cocina.id_area, nombre_subarea='cocina caliente', nombre_normalizado='cocina_caliente', activo=True),
                Subarea(id_area=sala.id_area, nombre_subarea='barra', nombre_normalizado='barra', activo=True),
            ])
            db.session.commit()
        all_page = self.general.get('/inventario').get_data(as_text=True)
        self.assertIn('value="cocina caliente"', all_page)
        self.assertIn('value="barra"', all_page)
        cocina_page = self.general.get('/inventario?area=COCINA+1').get_data(as_text=True)
        self.assertIn('value="cocina caliente"', cocina_page)
        self.assertNotIn('value="barra"', cocina_page)

    def test_retiring_product_preserves_history_and_removes_catalog(self):
        self.post(self.warehouse,'/inventario',dict(action='delete_product',id_producto='P1'))
        from app import _get_checklist_catalog
        with self.app.app_context():
            self.assertEqual(db.session.get(Producto,'P1').estado,'Inactivo')
            self.assertIsNotNone(db.session.get(DetallePedido,1))
            self.assertEqual(db.session.get(InventarioSede,(2,'P1')).stock_actual,3)
            self.assertNotIn('P1',{p.id_producto for p in _get_checklist_catalog(db.session.get(Usuario,'chef'))})

    def test_general_admin_is_the_only_warehouse_cash_exception(self):
        self.assertEqual(self.general.get('/arqueo?sede=1&turno=NA').status_code,200)
        self.assertEqual(self.general.get('/arqueo?sede=2&turno=NA').status_code,200)
        saved = self.general.post('/arqueo?sede=1&turno=NA',
                                  json={'section': 'apertura', 'fields': {'monto_inicial': '100'}},
                                  headers={'X-CSRFToken': 'token'})
        self.assertEqual(saved.status_code,200)
        self.assertTrue(saved.json['ok'])
        with self.app.app_context():
            db.session.add(PermisoRol(id_rol=3, modulo='arqueo', lectura=True, escritura=True))
            db.session.commit()
            self.assertFalse(db.session.get(Usuario,'warehouse').can_view('arqueo'))
        self.assertNotEqual(self.warehouse.get('/arqueo').status_code,200)

    def test_permission_matrix_and_area_assignment(self):
        with self.app.app_context():
            area = Area(nombre_area='Supervision')
            db.session.add(area)
            db.session.commit()
            role_area_id = area.id_area
        self.assertEqual(self.general.get('/admin/permisos').status_code,200)
        self.assertEqual(self.post(self.general,'/admin/permisos',dict(action='role',nombre='Supervisor',id_area=str(role_area_id))).status_code,200)
        with self.app.app_context(): role_id = Rol.query.filter_by(nombre_rol='supervisor').one().id_rol
        self.assertEqual(self.post(self.general,'/admin/permisos',dict(action='matrix',id_rol=str(role_id),checklist_write='on')).status_code,200)
        self.post(self.general,'/admin/permisos',dict(action='area',id_sede='2',nombre='Preparación'))
        with self.app.app_context():
            area_id=AreaSede.query.one().id_area
            permission=db.session.get(PermisoRol,(role_id,'checklist'))
            self.assertTrue(permission.lectura and permission.escritura)
        self.post(self.general,'/admin/permisos',dict(action='area_roles',id_sede='2',id_area=str(area_id),roles=[str(role_id)]))
        with self.app.app_context(): self.assertIsNotNone(db.session.get(AreaSedeRol,(2,area_id,role_id)))
        self.assertEqual(self.chef.get('/admin/permisos').status_code,403)

    def test_print_selected_items_and_request_metadata(self):
        with self.app.app_context():
            db.session.get(ChecklistPedido, 1).estado_general = 'Pendiente'
            db.session.add_all([
                DetallePedido(id_detalle=2, id_pedido=1, id_usuario='chef', id_producto='P1',
                              cantidad_pedida=1, cantidad_entregada=1, area_destino='Salón'),
                DetallePedido(id_detalle=3, id_pedido=1, id_usuario='chef', id_producto='P2',
                              cantidad_pedida=4, cantidad_entregada=0, area_destino='Cocina'),
            ])
            db.session.commit()
        orders_page = self.warehouse.get('/pedidos?pedido_id=1').get_data(as_text=True)
        self.assertIn('Fecha y Hora Exacta de Subida', orders_page)
        self.assertIn('Último Usuario en Modificar esta Sede', orders_page)
        self.assertIn('Marcar / Desmarcar todos', orders_page)
        self.assertIn('data-qty-step="-1"', orders_page)
        self.assertIn('Confirmar Despacho', orders_page)

        response=self.warehouse.get('/pedidos/1/imprimir?selected=1')
        self.assertEqual(response.status_code,200)
        page=response.get_data(as_text=True)
        self.assertIn('Arroz',page)
        self.assertIn('Cocinero',page)
        self.assertIn('Destino: Cocina',page)
        self.assertIn('@media print',page)
        self.assertIn('break-inside: avoid',page)
        self.assertIn('2026',page)
        self.assertIn('00:00',page)
        ticket=self.warehouse.get('/pedidos/1/imprimir?formato=80mm')
        self.assertEqual(ticket.status_code,200)
        ticket_page = ticket.get_data(as_text=True)
        self.assertIn('@page { size: 80mm auto; margin: 0; }', ticket_page)
        self.assertIn('width: 72mm;', ticket_page)
        self.assertIn('padding: 1.5mm;', ticket_page)
        self.assertIn('font-variant-numeric: tabular-nums;', ticket_page)
        self.assertIn('font-family: Poppins, sans-serif;', ticket_page)
        self.assertIn('font-family: Poppins;', ticket_page)
        font_response = self.warehouse.get('/static/fonts/Poppins-Regular.ttf')
        self.assertEqual(font_response.status_code, 200)
        self.assertTrue(font_response.data.startswith(b'\x00\x01\x00\x00'))
        font_response.close()
        self.assertNotIn('Courier New', ticket_page)
        self.assertIn('PEDIDO SEDE #1', ticket_page)
        self.assertIn('CONSOLIDADO', ticket_page)
        self.assertIn('3 kg', ticket_page)
        self.assertIn('[1 Cal · 1 Sal]', ticket_page)
        self.assertIn('NO ENVIADO - SIN STOCK (1)', ticket_page)
        self.assertIn('Zanahoria', ticket_page)
        self.assertIn('Despachado Almacén', ticket_page)

    def test_editing_preserves_independent_orders_for_the_same_site_and_shift(self):
        from app import _build_checklist_from_template_if_needed, _get_operation_date

        selected_date = _get_operation_date().date()
        with self.app.app_context():
            older = ChecklistPedido(
                id_sede=2, id_turno='NA', id_usuario='chef',
                fecha=datetime.combine(selected_date, datetime.min.time()),
                estado_general='Borrador',
            )
            latest = ChecklistPedido(
                id_sede=2, id_turno='NA', id_usuario='chef',
                fecha=datetime.combine(selected_date, datetime.min.time()),
                estado_general='Pendiente',
            )
            db.session.add_all([older, latest])
            db.session.flush()
            latest_id = latest.id_pedido
            db.session.add_all([
                DetallePedido(id_pedido=older.id_pedido, id_usuario='chef', id_producto='P1', cantidad_pedida=2),
                DetallePedido(id_pedido=older.id_pedido, id_usuario='chef', id_producto='P2', cantidad_pedida=1),
                DetallePedido(id_pedido=latest.id_pedido, id_usuario='chef', id_producto='P1', cantidad_pedida=5),
            ])
            db.session.commit()
            user = db.session.get(Usuario, 'chef')
            _build_checklist_from_template_if_needed(user, selected_date)
            db.session.flush()
            active_orders = ChecklistPedido.query.filter(
                ChecklistPedido.id_sede == 2,
                ChecklistPedido.id_turno == 'NA',
                ChecklistPedido.estado_general.in_(['Borrador', 'Pendiente']),
            ).all()
            details = DetallePedido.query.filter_by(id_pedido=latest_id).all()

            self.assertEqual(len(active_orders), 2)
            self.assertEqual(db.session.get(ChecklistPedido, latest_id).estado_general, 'Pendiente')
            self.assertEqual({detail.id_producto for detail in details}, {'P1'})
            self.assertEqual(
                next(detail.cantidad_pedida for detail in details if detail.id_producto == 'P1'),
                5,
            )
            self.assertEqual(len([detail for detail in details if detail.id_producto == 'P1']), 1)

    def test_warehouse_list_shows_only_latest_order_per_site(self):
        with self.app.app_context():
            db.session.add(ChecklistPedido(id_pedido=2, id_sede=2, id_turno='NA',
                                          id_usuario='chef', fecha=datetime(2026, 10, 15),
                                          estado_general='Pendiente'))
            db.session.commit()
        from flask import template_rendered
        contexts = []
        def capture(sender, template, context, **extra):
            contexts.append(context)
        with template_rendered.connected_to(capture, self.app):
            response = self.warehouse.get('/pedidos')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row[0].id_pedido for row in contexts[-1]['pedido_rows']], [2])
        self.assertEqual(self.warehouse.get('/pedidos?pedido_id=1').status_code, 200)

    def test_order_list_prefers_open_pedido_over_an_empty_draft_duplicate(self):
        with self.app.app_context():
            db.session.add_all([
                ChecklistPedido(id_pedido=2, id_sede=2, id_turno='NA',
                                id_usuario='chef', fecha=datetime(2026, 10, 15),
                                estado_general='Borrador'),
                ChecklistPedido(id_pedido=3, id_sede=2, id_turno='NA',
                                id_usuario='chef', fecha=datetime(2026, 10, 15),
                                estado_general='Pendiente'),
            ])
            db.session.flush()
            db.session.add(DetallePedido(id_pedido=3, id_usuario='chef', id_producto='P2',
                                         cantidad_pedida=1))
            db.session.commit()
        from flask import template_rendered
        contexts = []

        def capture(sender, template, context, **extra):
            contexts.append(context)

        with template_rendered.connected_to(capture, self.app):
            response = self.warehouse.get('/pedidos')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row[0].id_pedido for row in contexts[-1]['pedido_rows']], [3])
        self.assertIn('Lista #3', response.get_data(as_text=True))
        self.assertNotIn('Lista #2', response.get_data(as_text=True))

    def test_direct_pedido_creation_blocks_an_existing_open_site_shift(self):
        with self.app.app_context():
            db.session.add(ChecklistPedido(
                id_pedido=2, id_sede=1, id_turno='NA', id_usuario='warehouse',
                fecha=datetime(2026, 10, 15), estado_general='Pendiente',
            ))
            db.session.commit()
        response = self.post(self.warehouse, '/pedidos', {
            'id_producto': 'P1', 'cantidad_pedida': '1',
        }, 'duplicate-pedido')
        self.assertEqual(response.status_code, 409)
        self.assertIn('Ya existe el pedido #2', response.json['message'])
        with self.app.app_context():
            self.assertEqual(ChecklistPedido.query.filter_by(id_sede=1, id_turno='NA').count(), 1)

    def test_latest_site_orders_are_the_ones_shown_and_printed(self):
        with self.app.app_context():
            db.session.add(Sede(id_sede=3, nombre_sede='Sucursal Norte'))
            db.session.add_all([
                ChecklistPedido(id_pedido=2, id_sede=2, id_turno='NA',
                                id_usuario='chef', fecha=datetime(2026, 10, 15),
                                estado_general='Pendiente'),
                ChecklistPedido(id_pedido=3, id_sede=3, id_turno='NA',
                                id_usuario='chef', fecha=datetime(2026, 10, 15),
                                estado_general='Pendiente'),
                ChecklistPedido(id_pedido=4, id_sede=3, id_turno='NA',
                                id_usuario='chef', fecha=datetime(2026, 10, 15),
                                estado_general='Pendiente'),
            ])
            db.session.flush()
            db.session.add_all([
                DetallePedido(id_pedido=2, id_usuario='chef', id_producto='P1',
                              cantidad_pedida=8, cantidad_entregada=4),
                DetallePedido(id_pedido=4, id_usuario='chef', id_producto='P2',
                              cantidad_pedida=3, cantidad_entregada=2),
            ])
            db.session.commit()

        from flask import template_rendered
        contexts = []

        def capture(sender, template, context, **extra):
            contexts.append(context)

        with template_rendered.connected_to(capture, self.app):
            response = self.warehouse.get('/pedidos')
        self.assertEqual(response.status_code, 200)
        current_orders = contexts[-1]['pedido_rows']
        self.assertEqual([row[0].id_pedido for row in current_orders], [4, 2])
        self.assertEqual(len({row[0].id_sede for row in current_orders}), 2)
        self.assertEqual(contexts[-1]['selected_pedido'].id_pedido, 4)
        self.assertIn('/pedidos/4/imprimir', response.get_data(as_text=True))

        printed = self.warehouse.get('/pedidos/4/imprimir?formato=A4')
        self.assertEqual(printed.status_code, 200)
        print_page = printed.get_data(as_text=True)
        self.assertIn('Pedido #4', print_page)
        self.assertIn('Zanahoria', print_page)
        self.assertNotIn('Arroz', print_page)
        self.assertIn('@media print', print_page)

    def test_inventory_query_budget_is_independent_of_catalog_sizes(self):
        from database import Categoria, Unidad
        from sqlalchemy import event
        with self.app.app_context():
            db.session.add_all([Categoria(nombre_categoria=f'C{i}') for i in range(80)])
            db.session.add_all([Unidad(nombre_unidad=f'U{i}') for i in range(80)])
            db.session.commit()
            engine = db.engine
        statements = []
        def capture(conn, cursor, sql, params, context, many):
            statements.append(sql.lower())
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            response = self.warehouse.get('/inventario')
            self.assertEqual(response.status_code, 200)
            self.assertLess(response.data.count(b'<option'), 400, 'Hidden editors must not duplicate entire catalogs')
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
        self.assertLessEqual(len(statements), 15)
        self.assertFalse(any(sql.lstrip().startswith(('insert', 'update', 'delete')) for sql in statements))

    def test_quantity_taps_do_not_load_catalog_or_templates(self):
        from sqlalchemy import event
        with self.app.app_context(): engine = db.engine
        statements = []
        def capture(conn, cursor, sql, params, context, many): statements.append(sql.lower())
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            response = self.post(self.general, '/checklist?pedido_id=1', dict(action='qty_set', id_detalle='1', cantidad_pedida='5'), 'fast-write')
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
        self.assertEqual(response.status_code, 204)
        self.assertLessEqual(len(statements), 12)
        self.assertFalse(any('plantilla_checklist' in sql or 'categorias' in sql for sql in statements))

    def test_sse_releases_worker_and_keeps_cursor_and_scope(self):
        from database import EventoSistema
        with self.app.app_context():
            db.session.add_all([EventoSistema(modulo='checklist',id_sede=2,id_usuario='general',origen='other-device'), EventoSistema(modulo='checklist',id_sede=1,id_usuario='general',origen='private-device')])
            db.session.commit()
        response = self.chef.get('/api/events?after=0')
        self.assertEqual(response.status_code,200)
        self.assertIsNotNone(response.content_length, 'SSE must be a finite, already-built response')
        text = response.get_data(as_text=True)
        self.assertIn('other-device',text)
        self.assertNotIn('private-device',text)
        self.assertIn('event: cursor',text)

    def test_static_assets_do_not_authenticate_or_query_database(self):
        from sqlalchemy import event
        with self.app.app_context(): engine = db.engine
        statements=[]
        def capture(*args): statements.append(args[2])
        event.listen(engine,'before_cursor_execute',capture)
        try: response=self.warehouse.get('/static/js/local-first.js')
        finally: event.remove(engine,'before_cursor_execute',capture)
        self.assertEqual(response.status_code,200)
        self.assertEqual(statements,[])
        self.assertIn('public', response.headers['Cache-Control'])
        response.close()

    def test_movimientos_with_existing_rows_for_every_authorized_role(self):
        from database import MovimientoInventario
        with self.app.app_context():
            db.session.add_all([
                Rol(id_rol=4,nombre_rol='personal_prod'),
                Usuario(id_usuario='production',username='production',password_hash='x',id_rol=4,id_sede=1,id_turno='NA'),
                MovimientoInventario(id_sede=1,id_producto='P1',id_usuario='warehouse',cantidad=1,tipo='ENTRADA',motivo='Prueba de acceso',fecha=datetime(2026,10,15,17,30)),
                MovimientoInventario(id_sede=2,id_producto='P1',id_usuario='chef',cantidad=1,tipo='ENTRADA',motivo='Otra sede',fecha=datetime(2026,10,15,17,30)),
            ])
            db.session.commit()
        for owner in ('general','warehouse','production'):
            with self.subTest(role=owner):
                response=self.client(owner).get('/movimientos')
                self.assertEqual(response.status_code,200)
                text=response.get_data(as_text=True)
                self.assertIn('15/10/2026 12:30',text)
                self.assertIn('Prueba de acceso',text)
                if owner != 'general': self.assertNotIn('Otra sede',text)

    def test_pedidos_shows_kitchen_salon_and_bar_separate_orders(self):
        with self.app.app_context():
            db.session.add_all([
                Rol(id_rol=4, nombre_rol='admin_sala'),
                Rol(id_rol=5, nombre_rol='bartender'),
                Turno(id_turno='MANANA', nombre_turno='Mañana'),
                Turno(id_turno='T1', nombre_turno='Mañana'),
            ])
            db.session.flush()
            db.session.add_all([
                Usuario(id_usuario='sala', username='sala', password_hash='x', id_rol=4, id_sede=2, id_turno='MANANA'),
                Usuario(id_usuario='bar', username='bar', password_hash='x', id_rol=5, id_sede=2, id_turno='T1'),
                Producto(id_producto='P3', nombre_producto='Hielo', unidad='bolsa', area='barra', id_area='Bebidas'),
            ])
            db.session.flush()
            db.session.add_all([
                ChecklistPedido(id_pedido=10, id_sede=2, id_turno='MANANA', id_usuario='chef',
                                fecha=datetime(2026, 10, 15), estado_general='Pendiente'),
                ChecklistPedido(id_pedido=11, id_sede=2, id_turno='MANANA', id_usuario='sala',
                                fecha=datetime(2026, 10, 15), estado_general='Pendiente'),
                ChecklistPedido(id_pedido=12, id_sede=2, id_turno='T1', id_usuario='bar',
                                fecha=datetime(2026, 10, 15), estado_general='Pendiente'),
                ChecklistPedido(id_pedido=13, id_sede=2, id_turno='MANANA', id_usuario='bar',
                                fecha=datetime(2026, 10, 15), estado_general='Borrador'),
            ])
            db.session.flush()
            db.session.add_all([
                DetallePedido(id_pedido=10, id_usuario='chef', id_producto='P1', cantidad_pedida=3, area_destino='cocina'),
                DetallePedido(id_pedido=11, id_usuario='sala', id_producto='P1', cantidad_pedida=2, area_destino='sala'),
                DetallePedido(id_pedido=12, id_usuario='bar', id_producto='P3', cantidad_pedida=4, area_destino='barra'),
            ])
            db.session.commit()

        from flask import template_rendered
        contexts = []
        def capture(sender, template, context, **extra):
            contexts.append(context)
        with template_rendered.connected_to(capture, self.app):
            response = self.warehouse.get('/pedidos?sede=2')
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        visible_ids = [row[0].id_pedido for row in contexts[-1]['pedido_rows']]
        self.assertTrue({10, 11, 12}.issubset(set(visible_ids)))
        self.assertNotIn(13, visible_ids)
        self.assertNotIn('Lista #13', html)
        self.assertIn('Cocina', html)
        self.assertIn('Salón', html)
        self.assertIn('Barra', html)

        with template_rendered.connected_to(capture, self.app):
            salon_page = self.warehouse.get('/pedidos?sede=2&pedido_id=11')
        self.assertEqual(salon_page.status_code, 200)
        self.assertEqual(contexts[-1]['selected_pedido'].id_pedido, 11)

        with template_rendered.connected_to(capture, self.app):
            bar_page = self.warehouse.get('/pedidos?sede=2&pedido_id=12')
        self.assertEqual(bar_page.status_code, 200)
        self.assertEqual(contexts[-1]['selected_pedido'].id_pedido, 12)

    @patch('app._get_operation_date', return_value=datetime(2026, 10, 15, 12))
    def test_bartender_and_salon_can_order_after_kitchen_sent(self, _):
        from database import PlantillaChecklistItem
        with self.app.app_context():
            db.session.add_all([
                Rol(id_rol=4, nombre_rol='admin_sala'),
                Rol(id_rol=5, nombre_rol='bartender'),
                Producto(id_producto='P3', nombre_producto='Hielo', unidad='bolsa', area='barra', id_area='Bebidas'),
            ])
            db.session.flush()
            db.session.add_all([
                Usuario(id_usuario='sala', username='sala', password_hash='x', id_rol=4, id_sede=2, id_turno='NA'),
                Usuario(id_usuario='bar', username='bar', password_hash='x', id_rol=5, id_sede=2, id_turno='NA'),
                PlantillaChecklistItem(id_usuario='sala', id_sede=2, id_turno='NA', area='sala', id_producto='P1'),
                PlantillaChecklistItem(id_usuario='bar', id_sede=2, id_turno='NA', area='sala', id_producto='P3'),
            ])
            order = db.session.get(ChecklistPedido, 1)
            order.estado_general = 'Enviado'
            order.bloqueado_almacen_en = datetime(2026, 10, 15, 12)
            db.session.commit()

        bar = self.client('bar')
        salon = self.client('sala')
        self.assertEqual(bar.get('/checklist?tab=list').status_code, 200)
        self.assertEqual(salon.get('/checklist?tab=list').status_code, 200)
        with self.app.app_context():
            bar_detail = DetallePedido.query.filter_by(id_usuario='bar', id_producto='P3').first()
            sala_detail = DetallePedido.query.filter_by(id_usuario='sala', id_producto='P1').first()
            self.assertIsNotNone(bar_detail)
            self.assertIsNotNone(sala_detail)
            self.assertEqual(bar_detail.area_destino, 'barra')
            self.assertEqual(sala_detail.area_destino, 'sala')
            bar_detail_id, bar_order_id = bar_detail.id_detalle, bar_detail.id_pedido
            sala_detail_id = sala_detail.id_detalle

        self.assertEqual(self.post(bar, f'/checklist?pedido_id={bar_order_id}', {
            'action': 'qty_set', 'id_detalle': str(bar_detail_id), 'cantidad_pedida': '4',
        }).status_code, 204)
        self.assertEqual(self.post(salon, f'/checklist?pedido_id={bar_order_id}', {
            'action': 'qty_set', 'id_detalle': str(sala_detail_id), 'cantidad_pedida': '2',
        }).status_code, 204)

        page = self.warehouse.get('/pedidos?sede=2').get_data(as_text=True)
        self.assertIn('Cocina', page)
        self.assertIn('Salón', page)
        self.assertIn('Barra', page)

    def test_consolidated_pedido_line_displays_all_areas_and_requesters(self):
        with self.app.app_context():
            db.session.add_all([
                Rol(id_rol=4, nombre_rol='admin_sala'),
                Rol(id_rol=5, nombre_rol='bartender'),
            ])
            db.session.flush()
            db.session.add_all([
                Usuario(id_usuario='sala', username='sala_user', nombre_completo='Ana Salón', password_hash='x', id_rol=4, id_sede=2, id_turno='NA'),
                Usuario(id_usuario='bar', username='bar_user', nombre_completo='Luis Barra', password_hash='x', id_rol=5, id_sede=2, id_turno='NA'),
                DetallePedido(id_pedido=1, id_usuario='sala', id_producto='P1', cantidad_pedida=3, area_destino='sala'),
                DetallePedido(id_pedido=1, id_usuario='bar', id_producto='P1', cantidad_pedida=1, area_destino='barra'),
            ])
            db.session.commit()

        html = self.warehouse.get('/pedidos?sede=2&pedido_id=1').get_data(as_text=True)
        self.assertIn('Barra · Cocina · Salón', html)
        self.assertIn('Ana Salón', html)
        self.assertIn('Luis Barra', html)
        self.assertIn('chef', html)
