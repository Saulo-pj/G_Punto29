"""Auditoría y propinas: integración con SQLite aislado, sin datos existentes."""
import json
import re
import unittest
import subprocess
import uuid
from datetime import date, datetime
from unittest.mock import patch
from io import BytesIO

from openpyxl import load_workbook
from database import db, ArqueoCaja, ArqueoPropina, ArqueoComprobante
import test_arqueo_admin as fixtures


class TestArqueoPropinas(unittest.TestCase):
    setUpClass = classmethod(fixtures.TestArqueoAdmin.setUpClass.__func__)
    setUp = fixtures.TestArqueoAdmin.setUp
    client_for = fixtures.TestArqueoAdmin.client_for
    headers = {'X-CSRFToken': 'test-token'}
    url = '/arqueo?sede=2&turno=NOCHE&fecha=2026-09-16'
    tips_url = '/api/arqueo/propinas?sede=2&turno=NOCHE&fecha=2026-09-16'

    def post(self, section, fields=None, status=200):
        payload = {'section': section, 'fields': fields or {}}
        if section == 'confirmar_detallado':
            payload['stage'] = 2
        response = self.sala.post(self.url, json=payload, headers=self.headers)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def opening(self):
        self.post('apertura', {'monto_inicial': 200})

    def tip(self, delivered=False, **changes):
        payload = dict(client_uuid=str(uuid.uuid4()), monto='10', medio_pago='yape',
                       mesero='Ana', comprobante='B001-10', entregada=delivered)
        payload.update(changes)
        response = self.sala.post(self.tips_url, json=payload, headers=self.headers)
        return payload, response

    def operation(self, cash):
        response = self.sala.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', json={
            'client_uuid': str(uuid.uuid4()), 'fields': {'tipo_movimiento': 'ingreso',
            'concepto': 'Venta con propina', 'tipo_comprobante': 'Boleta',
            'medio_pago': 'yape', 'importe': '110', 'serie_correlativo': 'B001-10'}}, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        for kind in ('egreso', 'ingreso'):
            self.post('confirmar_detallado', {'tipo_movimiento': kind})
        self.post('partial', {'efectivo': cash, 'yape': 110, 'venta_sistema': 100})

    def assert_case(self, cash, pending):
        self.operation(cash)
        page = self.sala.get(self.url).get_data(as_text=True)
        self.assertIn('id="sum-subtotal">100.00</span>', page)
        self.assertRegex(page, r'id="ticket-efectivo">\s*' + ('-10.00' if cash == 190 else '0.00'))
        self.assertIn('id="comparison-receipts-total">S/ 100.00', page)
        self.assertIn('id="ticket-subtotal">100.00', page)
        report = self.general.get('/arqueo/export_report?period=day&date_start=2026-09-16&sede=2&turno=NOCHE')
        self.assertEqual(report.status_code, 200)
        workbook = load_workbook(BytesIO(report.data))
        sheet = workbook['Arqueos Detalle']
        values = dict(zip([cell.value for cell in sheet[1]], [cell.value for cell in sheet[2]]))
        self.assertEqual(values['Total Operativo'], 100)
        self.assertEqual(values['Comprobantes netos'], 100)
        self.assertEqual(values['Propinas pendientes'], pending)
        self.assertEqual(values['Gastos Totales'], 0)
        self.assertEqual(workbook['Propinas']['G2'].value, 10)
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            self.assertEqual(closure.yape, 110)
            self.assertEqual(closure.efectivo, cash)
            self.assertEqual(ArqueoComprobante.query.one().importe, 110)
            self.assertEqual(closure.gastos_json, '[]')

    def test_delivered_case_screen_ticket_excel_and_channels(self):
        self.opening()
        _, response = self.tip(delivered=True)
        self.assertEqual(response.status_code, 201, response.json)
        self.assert_case(190, 0)

    def test_pending_case_screen_ticket_excel_and_channels(self):
        self.opening()
        _, response = self.tip()
        self.assertEqual(response.status_code, 201, response.json)
        self.assert_case(200, 10)

    def test_delivery_updates_one_record_without_changing_channels(self):
        self.opening()
        _, response = self.tip()
        self.operation(200)
        tip_id = response.json['item']['id']
        for _ in range(2):
            response = self.sala.post(self.tips_url, json={'accion': 'entregar', 'id': tip_id}, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json['pendiente'], 0)
        with self.app.app_context():
            self.assertEqual(ArqueoPropina.query.count(), 1)
            self.assertTrue(ArqueoPropina.query.one().entregada)
            closure = ArqueoCaja.query.one()
            self.assertEqual((closure.yape, closure.efectivo, closure.gastos_json), (110, 200, '[]'))
        self.post('partial', {'efectivo': 190})
        page = self.sala.get(self.url).get_data(as_text=True)
        self.assertIn('id="sum-subtotal">100.00</span>', page)

    def test_retries_are_idempotent_and_conflicting_payload_is_rejected(self):
        self.opening()
        payload, first = self.tip()
        replay = self.sala.post(self.tips_url, json=payload, headers=self.headers)
        self.assertEqual(replay.status_code, 200, replay.json)
        self.assertEqual(first.json['item']['id'], replay.json['item']['id'])
        payload['monto'] = '20'
        conflict = self.sala.post(self.tips_url, json=payload, headers=self.headers)
        self.assertEqual(conflict.status_code, 409)
        with self.app.app_context():
            self.assertEqual(ArqueoPropina.query.count(), 1)

    def test_required_fields_and_invalid_amounts(self):
        self.opening()
        for change in ({'monto': '0'}, {'monto': '-1'}, {'monto': 'NaN'}, {'monto': '1.001'},
                       {'medio_pago': 'efectivo'}, {'mesero': ''}, {'comprobante': ''}, {'entregada': 'no'}):
            with self.subTest(change=change):
                _, response = self.tip(**change)
                self.assertEqual(response.status_code, 400, response.json)
                self.assertTrue(response.json['message'])
        with self.app.app_context():
            self.assertEqual(ArqueoPropina.query.count(), 0)

    def test_expense_route_and_legacy_expenses_reject_new_tips(self):
        self.opening()
        response = self.post('partial', {'gastos': [{'id': 'new', 'tipo': 'Propina', 'nombre': 'Ana', 'monto': 10}]}, 400)
        self.assertIn('+ Propina', response['message'])
        response = self.sala.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', json={
            'client_uuid': str(uuid.uuid4()), 'fields': {'tipo_movimiento': 'egreso',
            'concepto': 'Entrega de propinas', 'tipo_comprobante': 'Vale interno',
            'medio_pago': 'efectivo', 'importe': '10', 'proveedor_nombre': 'Ana'}}, headers=self.headers)
        self.assertEqual(response.status_code, 400, response.json)
        self.assertIn('+ Propina', response.json['message'])

    def test_read_does_not_normalize_old_expenses_or_write_history(self):
        self.opening()
        original = '[{"tipo":"Propina","nombre":"Anterior","monto":10}]'
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            closure.gastos_json = original
            db.session.commit()
        self.assertEqual(self.sala.get(self.url).status_code, 200)
        with self.app.app_context():
            self.assertEqual(ArqueoCaja.query.one().gastos_json, original)
            self.assertEqual(ArqueoPropina.query.count(), 0)

    def test_audit_is_blank_until_entered_and_explicit_zero_can_close(self):
        self.opening()
        self.operation(200)
        self.post('confirmar_operacion')
        for client in (self.sala, self.general):
            page = client.get(self.url).get_data(as_text=True)
            for name in ('efectivo_entregado', 'efectivo_dejado_caja_real'):
                self.assertRegex(page, 'name="' + name + '" value=""')
        missing = self.post('confirmar_auditoria', status=409)
        self.assertIn('efectivo_entregado', missing['fields'])
        self.assertIn('escribe 0', missing['message'])
        self.post('partial', {'efectivo_entregado': 0, 'efectivo_dejado_caja_real': 0})
        self.assertEqual(self.post('confirmar_auditoria')['active_stage'], 4)
        self.assertTrue(self.post('confirmar_cierre')['closure_complete'])

    def test_open_box_accepts_tips_after_midnight_but_closed_box_rejects(self):
        self.opening()
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 17, 1)):
            _, response = self.tip()
            self.assertEqual(response.status_code, 201, response.json)
            page = self.sala.get(self.url).get_data(as_text=True)
            self.assertIn('canDeliver: true', page)
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            closure.cerrado_en = datetime(2026, 9, 17, 2)
            db.session.commit()
        response = self.general.post(self.tips_url,
            json={'accion': 'registrar'}, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.json)

    def test_tip_cannot_target_a_different_box_id(self):
        self.opening()
        response = self.sala.post(self.tips_url + '&arqueo_id=99999',
            json={'accion': 'registrar'}, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.json)

    def test_other_user_cannot_register_tip(self):
        self.opening()
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            closure.id_usuario = 'general'
            db.session.commit()
        _, response = self.tip()
        self.assertEqual(response.status_code, 403, response.json)

    def test_propina_form_and_live_totals_in_rendered_dom(self):
        self.opening()
        self.operation(200)
        page = self.sala.get(self.url).get_data(as_text=True)
        result = subprocess.run(['node', 'tests/arqueo_propinas_dom_test.js'],
                                input=json.dumps({'html': page}), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
