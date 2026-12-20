"""Workflow regression tests: isolated SQLite only, no external services."""
import base64
import json
import unittest
import subprocess
import os
import tempfile
from io import BytesIO
from pathlib import Path
from datetime import date, datetime
from unittest.mock import Mock, patch
from types import SimpleNamespace
from openpyxl import load_workbook

from database import (db, Rol, PermisoRol, Usuario, ArqueoCaja,
                      ArqueoComprobante, ArqueoComprobanteLinea,
                      ArqueoComprobanteHistorial, ArqueoCamaraVinculo,
                      ArqueoCajaHistorial, CatalogoConceptoEgreso,
                      Proveedor, Turno)
import test_arqueo_admin as fixtures


class TestArqueoStages(unittest.TestCase):
    setUpClass = classmethod(fixtures.TestArqueoAdmin.setUpClass.__func__)
    client_for = fixtures.TestArqueoAdmin.client_for

    def setUp(self):
        fixtures.TestArqueoAdmin.setUp(self)
        with self.app.app_context():
            db.session.add(Rol(id_rol=3, nombre_rol='caja'))
            db.session.add(PermisoRol(id_rol=3, modulo='arqueo', lectura=True, escritura=True))
            db.session.add(Usuario(id_usuario='cash', username='cash', password_hash='unused',
                                   id_rol=3, id_sede=2, id_turno='NOCHE'))
            db.session.commit()
        self.cash = self.client_for('cash')
        self.url = '/arqueo?sede=2&turno=NOCHE'
        clock = patch('app._get_operation_date', return_value=datetime(2026, 9, 16, 12))
        clock.start()
        self.addCleanup(clock.stop)


    def post(self, section='partial', fields=None, stage=None, client=None, status=200):
        if section == 'confirmar_operacion' and status == 200:
            state = (client or self.cash).get('/api/arqueo/comprobantes?sede=2&turno=NOCHE&estado=1').json
            for kind, key in [('egreso', 'egresos'), ('ingreso', 'ingresos')]:
                if state['active_stage'] == 2 and not state[key + '_detallados_confirmados']:
                    self.post('confirmar_detallado', {'tipo_movimiento': kind}, 2, client=client)
        payload = {'section': section, 'fields': fields or {}}
        if stage is not None:
            payload['stage'] = stage
        response = (client or self.cash).post(self.url, json=payload,
                                             headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        return response.json

    def operation(self):
        self.post('apertura', {'monto_inicial': 200})
        self.post(fields={'efectivo': 500, 'venta_sistema': 320, 'observaciones': 'Turno noche'}, stage=2)

    def test_income_outbox_items_accumulate_replay_and_edit_before_explicit_close(self):
        import uuid
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}
        fields = {'tipo_movimiento': 'ingreso', 'concepto': 'Venta',
                  'tipo_comprobante': 'Boleta', 'medio_pago': 'efectivo', 'importe': '12.00'}
        ids = []
        for _ in range(50):
            payload = {'client_uuid': str(uuid.uuid4()), 'fields': fields}
            saved = self.cash.post(url, json=payload, headers=headers)
            self.assertEqual(saved.status_code, 201, saved.json)
            ids.append(saved.json['item']['id'])
            replayed = self.cash.post(url, json=payload, headers=headers)
            self.assertEqual(replayed.json['item']['id'], ids[-1])
        edited = self.cash.post(url, json={'client_uuid': str(uuid.uuid4()), 'fields': {
            **fields, 'id_comprobante': str(ids[0]), 'importe': '15.00',
        }}, headers=headers)
        self.assertEqual(edited.status_code, 200, edited.json)
        with self.app.app_context():
            self.assertEqual(ArqueoComprobante.query.count(), 50)
            self.assertEqual(db.session.get(ArqueoComprobante, ids[0]).importe, 15)
        self.assertEqual(len(self.cash.get(url).json['items']), 50)
        self.post('confirmar_detallado', {'tipo_movimiento': 'ingreso'}, 2)
        rejected = self.cash.post(url, json={'client_uuid': str(uuid.uuid4()), 'fields': fields}, headers=headers)
        self.assertEqual(rejected.status_code, 409)

    def test_empty_detail_sections_require_explicit_closure(self):
        self.operation()
        self.post('confirmar_operacion', status=409)
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertFalse(closure.egresos_detallados_confirmados)
            self.assertFalse(closure.ingresos_detallados_confirmados)
        self.post('confirmar_detallado', {'tipo_movimiento': 'egreso'}, 2)
        self.post('confirmar_operacion', status=409)
        self.post('confirmar_detallado', {'tipo_movimiento': 'ingreso'}, 2)
        self.post('confirmar_operacion')

    def test_receipt_grid_accepts_fifty_expense_lines(self):
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        lines = [
            {'concepto': f'Producto {index}', 'cantidad_medida': '1 unidad',
             'importe': '1.00', 'destino_nombre': 'Cocina'}
            for index in range(50)
        ]
        response = self.cash.post(url, data={
            'tipo_movimiento': 'egreso',
            'proveedor_nombre': 'Bodega',
            'proveedor_doc': '00000000',
            'tipo_comprobante': 'Sin Comprobante',
            'destino_nombre': 'Cocina',
            'medio_pago': 'efectivo',
            'line_items_json': json.dumps(lines),
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        self.assertEqual(len(response.json['item']['line_items']), 50)
        self.assertEqual(response.json['item']['importe'], 50)

    def test_other_cashier_can_only_complete_shared_closure_audit_and_close(self):
        import uuid
        self.post('apertura', {'monto_inicial': 200})
        self.post(fields={'efectivo': 500, 'venta_sistema': 320}, stage=2)
        with self.app.app_context():
            db.session.add(Usuario(
                id_usuario='sala-2', username='sala-2', password_hash='unused',
                id_rol=2, id_sede=2, id_turno='NOCHE',
            ))
            db.session.commit()
        fields = {
            'tipo_movimiento': 'ingreso', 'concepto': 'Venta compartida',
            'tipo_comprobante': 'Boleta', 'medio_pago': 'efectivo', 'importe': '12.00',
        }
        saved = self.cash.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', json={
            'client_uuid': str(uuid.uuid4()), 'fields': fields,
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(saved.status_code, 201, saved.get_data(as_text=True))
        self.post('confirmar_operacion')
        other_cashier = self.client_for('sala-2')
        page = other_cashier.get('/arqueo?sede=2&turno=NOCHE')
        self.assertEqual(page.status_code, 200)
        self.assertIn('var canCompleteSharedClosure = true;', page.get_data(as_text=True))
        receipts = other_cashier.get('/api/arqueo/comprobantes?sede=2&turno=NOCHE')
        self.assertEqual(receipts.status_code, 200, receipts.get_data(as_text=True))
        self.assertEqual(receipts.json['items'][0]['concepto'], 'Venta compartida')
        rejected_write = other_cashier.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', json={
            'client_uuid': str(uuid.uuid4()), 'fields': fields,
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(rejected_write.status_code, 403)
        rejected_operation_edit = other_cashier.post(self.url, json={
            'section': 'partial', 'stage': 2, 'fields': {'efectivo': 510},
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(rejected_operation_edit.status_code, 403)
        for field in ('efectivo_entregado', 'efectivo_dejado_caja_real'):
            response = other_cashier.post(self.url, json={
                'section': 'partial', 'stage': 3, 'fields': {field: 0},
            }, headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
            if field == 'efectivo_entregado':
                duplicate_audit_edit = other_cashier.post(self.url, json={
                    'section': 'partial', 'stage': 3, 'fields': {field: 10},
                }, headers={'X-CSRFToken': 'test-token'})
                self.assertEqual(duplicate_audit_edit.status_code, 403)
        audit = other_cashier.post(self.url, json={
            'section': 'confirmar_auditoria', 'stage': 3, 'fields': {},
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(audit.status_code, 200, audit.get_data(as_text=True))
        self.assertEqual(audit.json['active_stage'], 4)
        close = other_cashier.post(self.url, json={
            'section': 'confirmar_cierre', 'stage': 4, 'fields': {},
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(close.status_code, 200, close.get_data(as_text=True))
        self.assertTrue(close.json['closure_complete'])
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertEqual(closure.cerrado_por, 'sala-2')

    def test_partial_expense_snapshots_preserve_other_ids_for_admin(self):
        self.post('apertura', {'monto_inicial': 200})
        for item_id in ('a', 'b'):
            self.post(fields={'gastos': [{'id': item_id, 'nombre': item_id, 'monto': 10}]},
                      stage=2, client=self.general)
        saved = self.post(fields={'gastos': [{'id': 'a', 'nombre': 'Editado', 'monto': 15}]},
                          stage=2, client=self.general)
        self.assertEqual({item['id']: item['monto'] for item in saved['gastos']}, {'a': 15, 'b': 10})

    def test_opening_empty_zero_and_persisted_readonly(self):
        self.post('apertura', status=400)
        self.post('apertura', {'monto_inicial': 0})
        readiness = self.cash.get('/api/arqueo/comprobantes?sede=2&turno=NOCHE&estado=1').json
        self.assertTrue(readiness['egresos_detallados_listos'])
        self.assertTrue(readiness['ingresos_detallados_listos'])
        self.assertFalse(readiness['egresos_con_registros'])
        self.assertFalse(readiness['ingresos_con_registros'])
        self.post(fields={'efectivo': 0, 'venta_sistema': 0}, stage=2)
        self.post('confirmar_operacion', status=409)
        self.post(fields={'efectivo': 1}, stage=2)
        self.post('confirmar_operacion')
        self.post('confirmar_operacion')
        page = self.cash.get(self.url).get_data(as_text=True)
        self.assertIn('var activeStage = 3;', page)
        self.assertIn('var stageConfirmed = [false, true, true, false, false]', page)
        state = self.cash.get('/api/arqueo/comprobantes?sede=2&turno=NOCHE&estado=1').json
        self.assertTrue(state['egresos_detallados_confirmados'])
        self.assertTrue(state['ingresos_detallados_confirmados'])
        self.assertEqual(state['active_stage'], 3)
        self.post(fields={'efectivo': 999}, stage=2, status=409)
        self.post('editar_etapa', stage=2)
        self.post(fields={'efectivo': 999}, stage=2)
        self.post('confirmar_edicion_etapa', stage=2)
        self.post('editar_etapa', stage=2, client=self.sala, status=403)
        self.post('apertura', {'monto_inicial': 100}, status=409)
        with self.app.app_context():
            self.assertEqual(ArqueoCaja.query.one().monto_inicial, 0)
            self.assertEqual(ArqueoCaja.query.one().efectivo, 999)

    def test_next_register_requires_closing_the_previous_date(self):
        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-12-10'

        self.post('apertura', {'monto_inicial': 200})
        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-12-11'

        blocked = self.cash.post(
            self.url,
            json={'section': 'apertura', 'fields': {'monto_inicial': 150}},
            headers={'X-CSRFToken': 'test-token'},
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn('10/12/2026', blocked.json['message'])
        self.assertIn('aún no está cerrada', blocked.json['message'])
        page = self.cash.get(self.url).get_data(as_text=True)
        self.assertIn('value="2026-12-11"', page)
        self.assertIn('10/12/2026', page)
        with self.app.app_context():
            self.assertEqual(
                ArqueoCaja.query.filter_by(id_sede=2, id_turno='NOCHE').count(),
                1,
            )
            previous = ArqueoCaja.query.filter_by(
                id_sede=2, id_turno='NOCHE', fecha=date(2026, 12, 10),
            ).one()
            previous.cerrado_en = datetime(2026, 12, 10, 23, 0)
            db.session.commit()

        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-12-11'
        opened = self.cash.post(
            self.url,
            json={'section': 'apertura', 'fields': {'monto_inicial': 150}},
            headers={'X-CSRFToken': 'test-token'},
        )
        self.assertEqual(opened.status_code, 200, opened.get_data(as_text=True))
        self.assertTrue(opened.json['ok'])

    def test_pre_enforcement_unclosed_registers_do_not_block_new_openings(self):
        with self.app.app_context():
            db.session.add(ArqueoCaja(
                id_sede=2, id_turno='NOCHE', id_usuario='cash',
                fecha=date(2026, 3, 15), apertura_confirmada_en=datetime(2026, 3, 15, 8),
            ))
            db.session.commit()
        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-12-10'

        page = self.cash.get(self.url).get_data(as_text=True)
        self.assertIn('value="2026-12-10"', page)
        opened = self.cash.post(
            self.url,
            json={'section': 'apertura', 'fields': {'monto_inicial': 150}},
            headers={'X-CSRFToken': 'test-token'},
        )
        self.assertEqual(opened.status_code, 200, opened.get_data(as_text=True))
        self.assertTrue(opened.json['ok'])

    def test_cash_date_picker_keeps_selected_date_when_prior_shift_is_open(self):
        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-12-10'
        self.post('apertura', {'monto_inicial': 200})

        changed = self.cash.post(
            '/set-app-date',
            data={'app_date': '2026-12-11', 'csrf_token': 'test-token'},
            headers={'Referer': '/arqueo'},
        )
        self.assertEqual(changed.status_code, 302)
        page = self.cash.get(changed.headers['Location']).get_data(as_text=True)
        self.assertIn('value="2026-12-11"', page)
        self.assertIn('10/12/2026', page)

    def test_admin_can_reopen_operation_after_detailed_receipt_confirmation(self):
        self.operation()
        self.post(
            'confirmar_detallado',
            fields={'tipo_movimiento': 'egreso'},
            stage=2,
        )
        url = '/arqueo?sede=2&turno=NOCHE&etapa=2'
        page = self.general.get(url).get_data(as_text=True)
        edit_button = page.split('data-edit-stage="2"', 1)[1].split('>', 1)[0]
        self.assertNotIn('hidden', edit_button)
        self.assertIn('Editar Operación', page)

        edited = self.post('editar_etapa', stage=2, client=self.general)
        self.assertEqual(edited['etapa_edicion'], 2)

    def test_general_admin_can_open_a_date_while_another_register_is_open(self):
        with self.app.app_context():
            db.session.add(ArqueoCaja(
                id_sede=1, id_turno='NA', id_usuario='general',
                fecha=date(2026, 9, 16), apertura_confirmada_en=datetime(2026, 9, 16, 8),
            ))
            db.session.commit()
        with self.general.session_transaction() as session:
            session['app_date'] = '2026-09-17'

        response = self.general.post(
            '/arqueo?sede=1&turno=NA',
            json={'section': 'apertura', 'fields': {'monto_inicial': 300}},
            headers={'X-CSRFToken': 'test-token'},
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertTrue(response.json['ok'])
        page = self.general.get('/arqueo?sede=1&turno=NA').get_data(as_text=True)
        self.assertNotIn('id="arqueo-opening-blocked"', page)

    def test_channels_stay_locked_until_both_detail_sections_are_confirmed(self):
        self.post('apertura', {'monto_inicial': 200})
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            for kind in ('egreso', 'ingreso'):
                db.session.add(ArqueoComprobante(
                    id_arqueo=closure.id_arqueo,
                    tipo_movimiento=kind,
                    fecha_operacion=closure.fecha,
                    concepto='Prueba',
                    medio_pago='efectivo',
                    importe=10,
                    estado='activo',
                    id_usuario='cash',
                ))
            db.session.commit()
        self.post(fields={'efectivo': 500}, stage=2, status=409)
        self.post('confirmar_operacion', status=409)
        self.post('confirmar_detallado', {'tipo_movimiento': 'egreso'}, stage=2)
        self.post(fields={'efectivo': 500}, stage=2, status=409)
        receipt_state = self.cash.get('/api/arqueo/comprobantes').json
        self.assertTrue(receipt_state['egresos_detallados_confirmados'])
        self.assertFalse(receipt_state['ingresos_detallados_confirmados'])
        self.post('confirmar_detallado', {'tipo_movimiento': 'ingreso'}, stage=2)
        self.post(fields={'efectivo': 500, 'venta_sistema': 500}, stage=2)
        self.post('confirmar_operacion')
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertTrue(closure.egresos_detallados_confirmados)
            self.assertTrue(closure.ingresos_detallados_confirmados)
            self.assertTrue(closure.seccion_1_guardada)

    def test_confirmed_detail_type_rejects_later_receipt_changes(self):
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}
        self.post('confirmar_detallado', {'tipo_movimiento': 'egreso'}, stage=2)
        rejected_expense = self.cash.post(url, data={'tipo_movimiento': 'egreso'}, headers=headers)
        self.assertEqual(rejected_expense.status_code, 409)

        income = self.cash.post(url, data={
            'tipo_movimiento': 'ingreso',
            'concepto': 'Venta de prueba',
            'tipo_comprobante': 'Boleta',
            'medio_pago': 'efectivo',
            'importe': '12.00',
        }, headers=headers)
        self.assertEqual(income.status_code, 201, income.get_data(as_text=True))
        receipt_id = income.json['item']['id']
        self.post('confirmar_detallado', {'tipo_movimiento': 'ingreso'}, stage=2)
        rejected_income = self.cash.post(url, data={
            'accion': 'anular', 'id_comprobante': str(receipt_id),
        }, headers=headers)
        self.assertEqual(rejected_income.status_code, 409)

    @patch('app._get_operation_date', return_value=datetime(2026, 9, 16, 12))
    def test_queued_expense_and_attachment_are_separately_idempotent(self, _):
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}
        origin = '00000000-0000-4000-8000-000000000001'
        payload = {'client_uuid': origin, 'fields': {
            'tipo_movimiento': 'egreso', 'concepto': 'Verduras', 'tipo_comprobante': 'Factura',
            'medio_pago': 'efectivo', 'importe': '12.00', 'proveedor_nombre': 'Proveedor',
            'proveedor_doc': '12345678901', 'destino_nombre': 'Cocina',
        }}
        image = (Path(__file__).resolve().parents[1] / 'static' / 'img' / 'LogoBlanco.png').read_bytes()

        def upload():
            return self.cash.post(url, data={
                'accion': 'adjuntar_pendiente', 'egreso_uuid': origin,
                'client_uuid': '00000000-0000-4000-8000-000000000002',
                'adjunto': (BytesIO(image), 'comprobante.png'),
            }, headers=headers)

        drive = Mock(return_value='test_drive_id')
        drive_module = SimpleNamespace(upload_private_file=drive, DriveConfigurationError=RuntimeError,
                                       DriveStorageError=ValueError)
        with patch.dict('sys.modules', {'storage_drive': drive_module}):
            original = self.cash.post(url, json=payload, headers=headers)
            self.assertEqual(original.status_code, 201, original.get_data(as_text=True))
            self.assertEqual(original.json['item']['comprobante_url'], '')
            drive.assert_not_called()
            self.post('confirmar_detallado', {'tipo_movimiento': 'egreso'}, stage=2)
            replay = self.cash.post(url, json=payload, headers=headers)
            self.assertEqual(replay.json['item']['id'], original.json['item']['id'])
            for _ in range(2):
                response = upload()
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
                self.assertIn('test_drive_id', response.json['item']['comprobante_url'])
            drive.assert_called_once()
        with self.app.app_context():
            self.assertEqual(ArqueoComprobante.query.count(), 1)

    def test_receipt_attachment_without_drive_reports_warning(self):
        self.post('apertura', {'monto_inicial': 200})
        image_path = Path(__file__).resolve().parents[1] / 'static' / 'img' / 'LogoBlanco.png'
        response = self.cash.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', data={
            'tipo_movimiento': 'ingreso',
            'concepto': 'Ingreso con adjunto',
            'tipo_comprobante': 'Boleta',
            'medio_pago': 'efectivo',
            'importe': '12.00',
            'adjunto': (BytesIO(image_path.read_bytes()), 'recibo.png'),
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        self.assertIn('almacenamiento de adjuntos no está disponible', response.json['warning'])

    def test_income_attachment_removal_is_persisted_and_audited(self):
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}
        created = self.general.post(url, data={
            'tipo_movimiento': 'ingreso',
            'tipo_comprobante': 'Boleta',
            'concepto': 'Ingreso con foto',
            'medio_pago': 'efectivo',
            'importe': '12.00',
        }, headers=headers)
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        receipt_id = created.json['item']['id']
        with self.app.app_context():
            item = db.session.get(ArqueoComprobante, receipt_id)
            item.comprobante_url = '/media/drive/test-photo'
            db.session.commit()

        updated = self.general.post(url, data={
            'accion': 'guardar',
            'id_comprobante': str(receipt_id),
            'tipo_movimiento': 'ingreso',
            'tipo_comprobante': 'Boleta',
            'concepto': 'Ingreso con foto',
            'medio_pago': 'efectivo',
            'importe': '12.00',
            'quitar_adjunto': '1',
        }, headers=headers)
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))
        self.assertEqual(updated.json['item']['comprobante_url'], '')
        with self.app.app_context():
            history = ArqueoComprobanteHistorial.query.filter_by(
                id_comprobante=receipt_id,
                accion='ACTUALIZADO',
            ).one()
            self.assertEqual(json.loads(history.cambios_json)['adjunto'], ['/media/drive/test-photo', ''])

    def test_expense_invoice_grid_saves_lines_and_supplier_defaults(self):
        from app import _seed_catalogs

        with self.app.app_context():
            _seed_catalogs()
            self.assertEqual(
                Proveedor.query.filter_by(doc_numero='20508565934').one().tipo_comprobante_habitual,
                'Factura',
            )
            self.assertEqual(
                Proveedor.query.filter_by(doc_numero='20100070970').one().nombre_razon_social,
                'Plaza Vea',
            )
        self.post('apertura', {'monto_inicial': 200})
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        response = self.cash.post(url, data={
            'tipo_movimiento': 'egreso',
            'proveedor_nombre': 'Bodega',
            'proveedor_doc': '00000000',
            'tipo_comprobante': 'Sin Comprobante',
            'serie_correlativo': 'BOD-01',
            'destino_nombre': 'Cocina',
            'medio_pago': 'efectivo',
            'line_items_json': json.dumps([
                {'concepto': 'Papa María', 'cantidad_medida': '10 kg', 'importe': '12.50', 'destino_nombre': 'Cocina'},
                {'concepto': 'Leche', 'cantidad_medida': '4 litros', 'importe': '8.25', 'destino_nombre': 'Barra nueva'},
            ]),
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        self.assertEqual(response.json['item']['importe'], 20.75)
        self.assertEqual(len(response.json['item']['line_items']), 2)
        self.assertEqual(response.json['item']['line_items'][0]['cantidad_medida'], '10 kg')
        self.assertEqual([line['destino_nombre'] for line in response.json['item']['line_items']], ['Cocina', 'Barra nueva'])
        loaded = self.cash.get(url).json['items'][0]
        self.assertEqual(loaded['line_items'][1]['destino_nombre'], 'Barra nueva')
        suggestions = self.cash.get('/api/arqueo/catalogos?tipo=destino&q=Barra').json['items']
        self.assertTrue(any(item['label'] == 'Barra nueva' for item in suggestions))
        incomplete = self.cash.post(url, data={'accion': 'guardar', 'id_comprobante': str(response.json['item']['id'])}, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(incomplete.status_code, 400, 'An open receipt is editable but still requires valid fields')
        rejected_pos = self.cash.post(url, data={
            'tipo_movimiento': 'egreso',
            'concepto': 'Compra',
            'importe': '5.00',
            'proveedor_nombre': 'Bodega',
            'proveedor_doc': '00000000',
            'tipo_comprobante': 'Sin Comprobante',
            'destino_nombre': 'Cocina',
            'medio_pago': 'pos',
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(rejected_pos.status_code, 400)
        with self.app.app_context():
            self.assertEqual(len(ArqueoComprobante.query.filter_by(tipo_movimiento='egreso').one().lineas), 2)
            self.assertEqual(Proveedor.query.filter_by(doc_numero='00000000').one().tipo_comprobante_habitual, 'Sin Comprobante')
            self.assertEqual(
                {row.nombre for row in CatalogoConceptoEgreso.query.all()},
                {'Papa María', 'Leche'},
            )
        export = self.cash.get(
            '/arqueo/export_report?tipo=comprobantes&period=custom'
            '&date_start=2026-09-16&date_end=2026-09-16'
        )
        self.assertEqual(export.status_code, 200)
        workbook = load_workbook(BytesIO(export.data), read_only=True)
        expense_sheet = next(name for name in workbook.sheetnames if name.startswith('Egresos '))
        exported_lines = workbook[expense_sheet]['B2'].value
        self.assertIn('Papa María (10 kg)', exported_lines)
        self.assertIn('Leche (4 litros)', exported_lines)

    @patch('app._get_operation_date', return_value=datetime(2026, 9, 16, 12))
    def test_phone_camera_pairing_routes_multiple_photos_and_rejects_other_sessions(self, _):
        self.post('apertura', {'monto_inicial': 200})
        headers = {'X-CSRFToken': 'test-token'}
        pairing_url = '/api/arqueo/camara/vinculo'
        scope = {'sede': 2, 'turno': 'NOCHE', 'fecha': '2026-09-16'}
        pairing = self.cash.post(pairing_url, json=scope, headers=headers)
        self.assertEqual(pairing.status_code, 200)
        invite = {'X-Camera-Token': pairing.json['enlace'].split('#')[1]}
        device = {'X-Camera-Token': 'd' * 43}
        mobile = self.app.test_client()
        self.assertEqual(mobile.get('/arqueo/camara').status_code, 200)
        self.assertEqual(mobile.post('/api/arqueo/camara/emparejar', json={'dispositivo': 'd' * 43},
                                     headers=invite).status_code, 200)
        self.assertEqual(mobile.post('/api/arqueo/camara/emparejar', json={'dispositivo': 'e' * 43},
                                     headers=invite).status_code, 410)
        pc = {**headers, 'X-Camera-Token': pairing.json['token']}
        another_pc = self.client_for('cash')
        with another_pc.session_transaction() as session:
            session['_csrf_token'] = 'another-session'
        for number in (1, 2):
            job = {'fila_id': f'fila-{number}', 'captura_id': f'00000000-0000-4000-8000-{number:012}'}
            receive = '/api/arqueo/camara/recibir?captura_id=' + job['captura_id']
            self.assertEqual(self.cash.post('/api/arqueo/camara/solicitar', json=job, headers=pc).status_code, 200)
            pending = mobile.get('/api/arqueo/camara/pendiente', headers=device).json
            self.assertEqual({key: pending[key] for key in job}, job)
            presence = self.cash.get(receive, headers=pc).json['conexion']
            self.assertTrue(presence['conectado'])
            self.assertEqual(presence['usuario'], 'cash')
            self.assertIn('PC', presence['pc'])
            self.assertIn('Celular', presence['movil'])
            self.assertEqual(another_pc.get(receive, headers=pc).status_code, 410)
            for _ in range(2):
                uploaded = mobile.post('/api/arqueo/camara/captura', data={
                    'captura_id': job['captura_id'],
                    'foto': (BytesIO(b'\xff\xd8\xffcamera'), 'caja.jpg', 'image/jpeg'),
                }, headers=device)
                self.assertEqual(uploaded.status_code, 200)
            delivered = self.cash.get(receive, headers=pc)
            self.assertEqual(delivered.json['fila_id'], job['fila_id'])
            self.assertEqual(base64.b64decode(delivered.json['data']), b'\xff\xd8\xffcamera')
            self.assertEqual(self.cash.post('/api/arqueo/camara/confirmar', json=job, headers=pc).status_code, 200)
        self.cash.get('/logout')
        self.assertEqual(mobile.get('/api/arqueo/camara/pendiente', headers=device).status_code, 410)

    @patch('app._get_operation_date', return_value=datetime(2026, 9, 16, 12))
    def test_flexible_shift_blocks_afternoon_and_preserves_history_after_revocation(self, _):
        headers = {'X-CSRFToken': 'test-token'}
        morning_url = '/arqueo?sede=2&turno=MANANA'
        with self.app.app_context():
            db.session.get(Rol, 3).nombre_rol = 'cajera'
            if not db.session.get(Turno, 'MANANA'):
                db.session.add(Turno(id_turno='MANANA', nombre_turno='Mañana'))
            db.session.commit()
        payload = {'section': 'apertura', 'fields': {'monto_inicial': 200}}
        self.assertEqual(self.cash.post(morning_url, json=payload, headers=headers).status_code, 403)
        with self.app.app_context():
            db.session.get(Usuario, 'cash').puede_cambiar_turno = True
            db.session.commit()
        self.assertEqual(self.cash.post(morning_url, json=payload, headers=headers).status_code, 200)
        blocked = self.cash.post(self.url, json=payload, headers=headers)
        self.assertEqual(blocked.status_code, 409)
        self.assertIn('turno de la Mañana', blocked.json['message'])
        self.assertIn('turno=MANANA', blocked.json['redirect_url'])
        with self.app.app_context():
            morning = ArqueoCaja.query.filter_by(id_turno='MANANA', id_usuario='cash').one()
            morning.cerrado_en = datetime(2026, 9, 16, 17)
            history_url = f'/arqueo?cierre_id={morning.id_arqueo}&fecha=2026-09-16'
            db.session.get(Usuario, 'cash').puede_cambiar_turno = False
            db.session.commit()
        self.assertIn('Ver cierre', self.cash.get(history_url).get_data(as_text=True))
        self.assertEqual(self.sala.get(history_url).status_code, 403)
        self.assertEqual(self.cash.post(self.url, json=payload, headers=headers).status_code, 200)

    def test_cash_recommendations_never_negative_when_delivery_exceeds_cash(self):
        self.operation()
        self.post('confirmar_operacion')
        self.post(fields={'efectivo_entregado': 900, 'efectivo_dejado_caja_real': 0}, stage=3)
        with self.app.app_context():
            closure = ArqueoCaja.query.filter_by(id_usuario='cash').one()
            self.assertEqual(closure.efectivo_dejado_caja_recomendado, 0)
            self.assertEqual(closure.diferencia_efectivo_dejado, 0)
        page = self.cash.get(self.url).get_data(as_text=True)
        self.assertRegex(page, r'id="efectivo-dejado-recomendado">0\.00<')
        self.assertRegex(page, r'id="ticket-efectivo-dejado-recomendado">0\.00<')
        self.assertRegex(page, r'id="cash-label-left-recommended">0\.00<')

    def test_receipt_writes_rejected_after_operation_confirmation(self):
        self.operation()
        self.post('confirmar_operacion')
        for action in ('guardar', 'anular'):
            response = self.cash.post('/api/arqueo/comprobantes', data={'accion': action},
                                      headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 409)

    def test_explicit_admin_edit_audited_without_losing_later_data(self):
        self.operation()
        self.post('confirmar_operacion')
        self.post(fields={'efectivo_entregado': 300, 'efectivo_dejado_caja_real': 200}, stage=3)
        self.post('confirmar_auditoria')
        self.post('confirmar_cierre')
        self.post(fields={'efectivo': 510}, stage=2, client=self.general, status=409)
        self.post('editar_etapa', stage=2, client=self.general)
        self.post(fields={'efectivo': 510}, stage=2, status=409)
        saved = self.post(fields={'efectivo': 510}, stage=2, client=self.general)
        self.assertEqual(saved['resumen']['diferencia'], -10)
        self.post('confirmar_edicion_etapa', stage=2, client=self.general)
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertEqual(closure.efectivo_entregado, 300)
            self.assertEqual(closure.efectivo_dejado_caja_real, 200)
            self.assertEqual(closure.efectivo_dejado_caja_recomendado, 210)
            self.assertEqual(closure.diferencia_efectivo_dejado, -10)
            self.assertIsNotNone(closure.cerrado_en)
            self.assertIsNone(closure.etapa_edicion)
            logs = ArqueoCajaHistorial.query.filter_by(usuario_id='general').all()
            self.assertTrue(any(log.campo_o_seccion_afectada == 'efectivo' for log in logs))
            self.assertTrue(any(log.tipo_evento == 'EDICION_ETAPA_INICIADA' for log in logs))
            self.assertTrue(any(log.tipo_evento == 'EDICION_ETAPA_FINALIZADA' for log in logs))

    def test_closed_cash_is_readonly_and_admin_receipt_edits_are_audited(self):
        self.operation()
        self.post('confirmar_operacion')
        self.post(fields={'efectivo_entregado': 300, 'efectivo_dejado_caja_real': 200}, stage=3)
        self.post('confirmar_auditoria')
        self.post('confirmar_cierre')
        reclosed = self.post('confirmar_cierre', client=self.general)
        self.assertTrue(reclosed['closure_complete'])
        self.assertTrue(reclosed.get('already_confirmed'))
        self.assertIn('Ver cierre · Solo lectura', self.cash.get(self.url).get_data(as_text=True))
        receipt_url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}

        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertEqual(closure.cerrado_por, 'cash')
            closure_id = closure.id_arqueo

        expense = self.cash.post(receipt_url, data={
            'tipo_movimiento': 'egreso',
            'tipo_comprobante': 'Factura',
            'concepto': 'Compra posterior',
            'proveedor_nombre': 'Proveedor',
            'proveedor_doc': '12345678',
            'destino_nombre': 'Caja',
            'medio_pago': 'efectivo',
            'importe': '10.00',
        }, headers=headers)
        self.assertEqual(expense.status_code, 409)

        viewed = self.general.get('/arqueo?sede=2&turno=NOCHE')
        self.assertEqual(viewed.status_code, 200)
        self.assertIn('<strong>Resp:</strong> <span>cash</span>', viewed.get_data(as_text=True))
        with self.app.app_context():
            self.assertEqual(db.session.get(ArqueoCaja, closure_id).cerrado_por, 'cash')

        self.post('editar_etapa', stage=2, client=self.general)
        expense = self.general.post(receipt_url, data={
            'tipo_movimiento': 'egreso',
            'tipo_comprobante': 'Factura',
            'concepto': 'Compra de caja',
            'proveedor_nombre': 'Proveedor',
            'proveedor_doc': '12345678',
            'destino_nombre': 'Caja',
            'medio_pago': 'efectivo',
            'importe': '10.00',
        }, headers=headers)
        self.assertEqual(expense.status_code, 201, expense.get_data(as_text=True))
        self.assertEqual(expense.json['item']['tipo_comprobante'], 'Factura')

        income = self.general.post(receipt_url, data={
            'tipo_movimiento': 'ingreso',
            'tipo_comprobante': 'Nota de Venta',
            'concepto': 'Ingreso de caja',
            'medio_pago': 'efectivo',
            'importe': '12.00',
        }, headers=headers)
        self.assertEqual(income.status_code, 201, income.get_data(as_text=True))
        self.assertEqual(income.json['item']['tipo_comprobante'], 'Nota de Venta')

        internal_income = self.general.post(receipt_url, data={
            'tipo_movimiento': 'ingreso',
            'tipo_comprobante': 'Documento interno',
            'concepto': 'Ingreso documentado internamente',
            'medio_pago': 'efectivo',
            'importe': '8.00',
        }, headers=headers)
        self.assertEqual(internal_income.status_code, 201, internal_income.get_data(as_text=True))
        self.assertEqual(internal_income.json['item']['tipo_comprobante'], 'Documento interno')

        edited_income = self.general.post(receipt_url, data={
            'accion': 'guardar',
            'id_comprobante': str(income.json['item']['id']),
            'tipo_movimiento': 'ingreso',
            'tipo_comprobante': 'Boleta',
            'concepto': 'Ingreso corregido',
            'medio_pago': 'efectivo',
            'importe': '13.00',
        }, headers=headers)
        self.assertEqual(edited_income.status_code, 200, edited_income.get_data(as_text=True))
        self.assertEqual(edited_income.json['item']['edited_by'], 'general')
        self.assertRegex(edited_income.json['item']['edited_at'], r'\d{2}:\d{2}:\d{2}')
        self.assertNotEqual(edited_income.json['item']['tipo_comprobante'], 'Sin Comprobante')

        with self.app.app_context():
            self.assertEqual(db.session.get(ArqueoCaja, closure_id).cerrado_por, 'cash')
            self.assertTrue(ArqueoComprobanteHistorial.query.filter_by(
                id_comprobante=income.json['item']['id'],
                id_usuario='general',
                accion='ACTUALIZADO',
            ).first())
            self.assertTrue(ArqueoCajaHistorial.query.filter_by(
                id_arqueo=closure_id,
                usuario_id='general',
                tipo_evento='EDICION_COMPROBANTE',
            ).first())

        self.post(fields={'efectivo': 510}, stage=2, client=self.general)
        self.post('confirmar_edicion_etapa', stage=2, client=self.general)
        reconfirmed = self.post('confirmar_operacion', client=self.general)
        self.assertTrue(reconfirmed.get('already_confirmed'))
        page = self.general.get('/arqueo?sede=2&turno=NOCHE').get_data(as_text=True)
        self.assertIn('Cierre editado por general', page)
        self.assertIn('role-admin-general', page)
        self.assertNotIn('Ver cierre · Solo lectura', page)

    def test_scope_and_read_permission(self):
        self.operation()
        self.post('confirmar_operacion')
        for suffix in ('?sede=1&turno=NOCHE', '?sede=2&turno=NA'):
            response = self.sala.post('/arqueo' + suffix, json={'section': 'editar_etapa', 'stage': 2},
                                      headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 403)
        with self.app.app_context():
            db.session.get(PermisoRol, (3, 'arqueo')).escritura = False
            db.session.commit()
        self.post('editar_etapa', stage=2, status=403)
        self.assertEqual(self.cash.get(self.url).status_code, 200)

    def test_receipts_scoped_and_both_comparisons_rendered(self):
        self.operation()
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            closure.gastos_json = json.dumps([{'id': 'legacy', 'monto': 10, 'nombre': 'Antiguo'}])
            db.session.add(Turno(id_turno='DIA', nombre_turno='Día'))
            other = ArqueoCaja(id_sede=2, id_turno='DIA', id_usuario='sala', fecha=date(2026, 9, 16))
            db.session.add(other)
            db.session.flush()
            for parent, kind, amount, state in ((closure, 'ingreso', 310, 'activo'),
                                               (other, 'ingreso', 999, 'activo'),
                                               (closure, 'ingreso', 100, 'anulado'),
                                               (closure, 'egreso', 20, 'activo')):
                db.session.add(ArqueoComprobante(id_arqueo=parent.id_arqueo, tipo_movimiento=kind,
                    fecha_operacion=parent.fecha, concepto='Prueba', medio_pago='efectivo',
                    importe=amount, estado=state, id_usuario='sala'))
            db.session.add(ArqueoComprobante(id_arqueo=closure.id_arqueo, tipo_movimiento='ingreso',
                fecha_operacion=date(2026, 9, 15), concepto='Otro día', medio_pago='efectivo',
                importe=888, estado='activo', id_usuario='sala'))
            db.session.commit()
            from app import _detailed_income_total, _detailed_expenses_total, _calc_cierre_operativo
            self.assertEqual(_detailed_income_total(closure.id_arqueo), 310)
            result = _calc_cierre_operativo(200, 0, 0, 0, 500, 320,
                json.loads(closure.gastos_json), _detailed_expenses_total(closure.id_arqueo))
            self.assertEqual(result['diferencia'], 10)
        page = self.cash.get(self.url).get_data(as_text=True)
        for prefix in ('comparison', 'ticket-comparison'):
            self.assertIn(f'id="{prefix}-operational-difference"', page)
            self.assertIn(f'id="{prefix}-receipts-difference"', page)
        self.assertIn('Cuadre por Arqueo vs. Sistema', page)
        self.assertIn('Arqueo vs Sist.', page)
        self.assertIn('Cuadre por Comprobantes vs. Sistema', page)
        self.assertIn('Comprob. vs Sist.', page)
        receipts = self.cash.get('/api/arqueo/comprobantes').json['items']
        self.assertNotIn(999, [item['importe'] for item in receipts])
        self.assertNotIn(888, [item['importe'] for item in receipts])

    def test_numeric_validation_and_stage_boundary(self):
        self.operation()
        for value in ('NaN', 'Infinity', '-1', True):
            self.post(fields={'efectivo': value}, stage=2, status=400)
        self.post(fields={'efectivo': 20, 'efectivo_entregado': 10}, status=400)
        self.post('confirmar_auditoria', status=409)
        self.post('confirmar_cierre', status=409)

    def test_legacy_completed_closure_and_midnight_context_are_preserved(self):
        with self.app.app_context():
            closure = ArqueoCaja(id_sede=2, id_turno='NOCHE', id_usuario='cash', fecha=date(2026, 9, 16),
                monto_inicial=200, efectivo=500, efectivo_entregado_guardado=True,
                efectivo_dejado_guardado=True, gastos_json='[{"id":"old","monto":30}]')
            db.session.add(closure)
            db.session.commit()
        from zoneinfo import ZoneInfo
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 17, 1, tzinfo=ZoneInfo('America/Lima'))):
            page = self.cash.get(self.url).get_data(as_text=True)
            self.assertIn('var activeStage = 4;', page)
            self.assertIn('var stageConfirmed = [false, true, true, true, false]', page)
            self.post('apertura', {'monto_inicial': 0}, status=409)
            self.post('editar_etapa', stage=2, client=self.general)
        self.post(fields={'gastos': []}, stage=2, client=self.general)
        with self.app.app_context():
            self.assertEqual(ArqueoCaja.query.one().fecha, date(2026, 9, 16))
            self.assertEqual(json.loads(ArqueoCaja.query.one().gastos_json)[0]['monto'], 30)
        with self.cash.session_transaction() as session:
            session['app_date'] = '2026-09-17'
        self.assertIn('var activeStage = 1;', self.cash.get(self.url).get_data(as_text=True))

    def test_historical_amounts_do_not_implicitly_close_an_open_register(self):
        with self.app.app_context():
            closure = ArqueoCaja(
                id_sede=2, id_turno='NOCHE', id_usuario='cash', fecha=date(2026, 9, 16),
                monto_inicial=200, efectivo=500, venta_sistema=320,
                efectivo_entregado=300, efectivo_dejado_caja_real=200,
                gastos_json='[{"id":"legacy","tipo":"Comida","nombre":"Cena","monto":20,"bloqueado":true}]',
                campos_bloqueados_json='[]',
            )
            db.session.add(closure)
            db.session.commit()
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 17)):
            page = self.cash.get(self.url).get_data(as_text=True)
            self.assertIn('var activeStage = 2;', page)
            self.assertIn('var stageConfirmed = [false, true, false, false, false]', page)
            self.post(fields={'efectivo': 999}, stage=2)
            response = self.cash.post('/api/arqueo/comprobantes', data={'accion': 'guardar'},
                                      headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 400)
            result = self.post(fields={'efectivo': 510}, stage=2, client=self.general)
            self.assertEqual(result['resumen']['diferencia'], 10)
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertEqual(closure.efectivo, 510)
            self.assertEqual(closure.efectivo_entregado, 300)
            self.assertEqual(closure.efectivo_dejado_caja_real, 200)

    def test_additive_local_schema_preserves_legacy_rows(self):
        from sqlalchemy import create_engine, text, inspect
        from sqlalchemy.schema import CreateTable
        from app import create_app
        with tempfile.TemporaryDirectory() as directory:
            uri = 'sqlite:///' + (Path(directory) / 'migration.sqlite').as_posix()
            engine = create_engine(uri)
            with engine.begin() as conn:
                for table in db.metadata.sorted_tables:
                    sql = str(CreateTable(table).compile(engine))
                    if table.name == 'arqueo_caja':
                        sql = sql.replace('etapa_edicion INTEGER,', '')
                    conn.exec_driver_sql(sql)
                conn.execute(text("INSERT INTO arqueo_caja (id_arqueo, id_sede, id_turno, id_usuario, fecha, monto_inicial, gastos_json) VALUES (77, 2, 'NOCHE', 'old', '2026-09-16', 200, :gastos)"), {'gastos': json.dumps([{'id': 'old', 'monto': 30}])})
            engine.dispose()
            with patch.dict(os.environ, DATABASE_URL=uri, SECRET_KEY='isolated-migration'):
                migrated = create_app()
            with migrated.app_context():
                self.assertIn('etapa_edicion', {c['name'] for c in inspect(db.engine).get_columns('arqueo_caja')})
                row = db.session.get(ArqueoCaja, 77)
                self.assertEqual(row.monto_inicial, 200)
                self.assertEqual(json.loads(row.gastos_json), [{'id': 'old', 'monto': 30}])
                self.assertIsNone(row.etapa_edicion)
                db.session.remove()
                db.engine.dispose()

    def test_export_controls_stay_inside_dropdowns(self):
        css = (Path('static/css/design-system.css')).read_text(encoding='utf-8')
        dropdown_button = css.split(
            '.arqueo-more-options > button.p29-download-button,',
            1,
        )[1].split('}', 1)[0]
        dropdown_badge = css.split(
            '.arqueo-more-options > button.p29-download-button .p29-download-button__download,',
            1,
        )[1].split('}', 1)[0]
        trigger_badge = css.split(
            '.arqueo-export-menu > summary.p29-download-button .p29-download-button__download {',
            1,
        )[1].split('}', 1)[0]
        modal_badge = css.split(
            '.arqueo-modal-actions button.p29-download-button--modal .p29-download-button__download {',
            1,
        )[1].split('}', 1)[0]
        self.assertIn('display: block;', dropdown_button)
        self.assertIn('width: 100%;', dropdown_button)
        self.assertIn('transform: translateX(-8px);', dropdown_badge)
        self.assertIn('.arqueo-export-options > button.p29-download-button', css)
        self.assertIn('display: none;', trigger_badge)
        self.assertIn('display: none;', modal_badge)
        self.assertIn('min-width: min(100%, 160px);', css)
        style = Path('static/css/style.css').read_text(encoding='utf-8')
        self.assertIn('.comprobante-upload-buttons > #receipt-camera-select svg', style)
        self.assertNotRegex(css, r'(?m)^\s*\.p29-download-button__(docs|download)\b')

    def test_rendered_dom_navigation_and_export(self):
        page = self.cash.get(self.url).get_data(as_text=True)
        result = subprocess.run(['node', 'tests/arqueo_dom_test.js'],
            input=json.dumps({'html': page}), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run(['node', 'tests/login_password_toggle_test.js'],
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.operation()
        self.post('confirmar_operacion')
        page = self.cash.get(self.url).get_data(as_text=True)
        result = subprocess.run(['node', 'tests/arqueo_dom_test.js'],
            input=json.dumps({'html': page, 'mode': 'readonly'}), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reloaded_completed_operation_can_continue_to_audit(self):
        self.operation()
        self.post('confirmar_detallado', {'tipo_movimiento': 'egreso'}, 2)
        self.post('confirmar_detallado', {'tipo_movimiento': 'ingreso'}, 2)
        page = self.cash.get(self.url + '&etapa=2').get_data(as_text=True)
        result = subprocess.run(['node', 'tests/arqueo_dom_test.js'],
            input=json.dumps({'html': page, 'mode': 'resume-operation', 'active_stage': 2}),
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_receipt_image_optimization_uses_background_worker(self):
        result = subprocess.run(['node', 'tests/image_compression_test.js'],
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_other_stage_edit_explains_receipt_lock(self):
        self.operation()
        self.post('editar_etapa', stage=1, client=self.general)
        page = self.general.get(self.url + '&etapa=2').get_data(as_text=True)
        result = subprocess.run(['node', 'tests/arqueo_dom_test.js'],
            input=json.dumps({'html': page, 'mode': 'locked-other-stage'}), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
