import json
import os
import re
import subprocess
import unittest
from urllib.parse import parse_qs, urlsplit
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from database import (
    db, Rol, Sede, Turno, Usuario, ArqueoCaja, ArqueoComprobante,
    ArqueoComprobanteHistorial, CatalogoConceptoIngreso,
)


class TestArqueoAdmin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, DATABASE_URL='sqlite:///:memory:', SECRET_KEY='test-arqueo'):
            from app import create_app
            cls.app = create_app()
        cls.app.config['TESTING'] = True
        cls.template = (Path(__file__).resolve().parents[1] / 'templates/dashboard/arqueo_caja.html').read_text(encoding='utf-8')

    def setUp(self):
        clock = patch('app._get_operation_date', return_value=datetime(2026, 9, 16, 12))
        clock.start()
        self.addCleanup(clock.stop)
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            db.session.add_all([
                Rol(id_rol=1, nombre_rol='admin_general'), Rol(id_rol=2, nombre_rol='admin_sala'),
                Sede(id_sede=1, nombre_sede='Almacen'), Sede(id_sede=2, nombre_sede='Restaurante'),
                Turno(id_turno='NA', nombre_turno='N/A'), Turno(id_turno='NOCHE', nombre_turno='Noche'),
            ])
            db.session.flush()
            db.session.add_all([
                Usuario(id_usuario='general', username='general', password_hash='unused', id_rol=1, id_sede=1, id_turno='NA'),
                Usuario(id_usuario='sala', username='sala', password_hash='unused', id_rol=2, id_sede=2, id_turno='NOCHE'),
            ])
            db.session.commit()
        self.general = self.client_for('general')
        self.sala = self.client_for('sala')

    def client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(_user_id=user, _fresh=True, _csrf_token='test-token', app_date='2026-09-16')
        return client

    def ensure_opening(self, client, url='/arqueo'):
        with self.app.app_context():
            exists = ArqueoCaja.query.filter_by(id_sede=2, id_turno='NOCHE', fecha=date(2026, 9, 16)).first()
        if not exists:
            response = client.post(url, json={'section': 'apertura', 'fields': {'monto_inicial': 0}},
                                   headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 200)

    def action(self, section, stage=None, client=None):
        response = (client or self.sala).post('/arqueo?sede=2&turno=NOCHE',
            json={'section': section, 'stage': stage}, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.json

    def save(self, client, url, fields):
        self.ensure_opening(client, url)
        if {'pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema'}.intersection(fields):
            self.confirm_detail_sections(client, url)
        response = client.post(url, json={'fields': fields, 'event': 'GUARDADO_MANUAL'}, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['ok'])
        return response.json

    def confirm_detail_sections(self, client, url='/arqueo?sede=2&turno=NOCHE'):
        from app import _arqueo_active_stage, _arqueo_detail_confirmations, _get_operation_date

        with client.session_transaction() as session:
            selected_date = date.fromisoformat(session.get('app_date', '2026-09-16'))
        with self.app.app_context():
            cierre = ArqueoCaja.query.filter_by(
                id_sede=2, id_turno='NOCHE', fecha=selected_date,
            ).first()
            if not cierre:
                return
            historical = selected_date < _get_operation_date().date()
            if cierre.etapa_edicion is not None or _arqueo_active_stage(cierre, historical) != 2:
                return
            confirmations = _arqueo_detail_confirmations(cierre, historical)
        for kind, confirmed in (
            ('egreso', confirmations['egresos']),
            ('ingreso', confirmations['ingresos']),
        ):
            if confirmed:
                continue
            response = client.post(url, json={
                'section': 'confirmar_detallado',
                'stage': 2,
                'fields': {'tipo_movimiento': kind},
            }, headers={'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

    def test_excel_report_form_is_nested_in_closed_dialog(self):
        page = self.general.get('/arqueo').get_data(as_text=True)
        dialog = re.search(r'<dialog id="arqueo-report-modal"[^>]*>(.*?)</dialog>', page, re.S)
        self.assertIsNotNone(dialog)
        self.assertIn('<form method="GET"', dialog.group(1))
        self.assertIn('</section>', dialog.group(1))
        self.assertIn('name="turno"', dialog.group(1))
        self.assertIn('Todos los turnos', dialog.group(1))

    def test_privacy_policy_is_public(self):
        response = self.app.test_client().get('/politica-de-privacidad')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Política de privacidad', response.get_data(as_text=True))

    def test_google_drive_oauth_requires_consent_and_displays_token_once_to_admin(self):
        from unittest.mock import Mock, patch

        redirect_uri = 'https://web-production-92072.up.railway.app/admin/google-drive/oauth/callback'
        with patch.dict(os.environ, {
            'GOOGLE_DRIVE_OAUTH_CLIENT_ID': 'client-id',
            'GOOGLE_DRIVE_OAUTH_CLIENT_SECRET': 'client-secret',
            'GOOGLE_DRIVE_OAUTH_REDIRECT_URI': redirect_uri,
        }):
            self.assertEqual(self.sala.get('/admin/google-drive/oauth/authorize').status_code, 403)
            start = self.general.get('/admin/google-drive/oauth/authorize')
            self.assertEqual(start.status_code, 302)
            authorization = parse_qs(urlsplit(start.location).query)
            self.assertEqual(authorization['access_type'], ['offline'])
            self.assertEqual(authorization['prompt'], ['consent'])
            self.assertEqual(authorization['redirect_uri'], [redirect_uri])
            with self.general.session_transaction() as session:
                state = session['google_drive_oauth_state']

            token_response = Mock(status_code=200)
            token_response.json.return_value = {'refresh_token': 'fresh-refresh-token'}
            with patch('requests.post', return_value=token_response) as exchange:
                callback = self.general.get(
                    '/admin/google-drive/oauth/callback?code=one-time-code&state=' + state,
                )
            self.assertEqual(callback.status_code, 200)
            self.assertIn('fresh-refresh-token', callback.get_data(as_text=True))
            self.assertIn('no-store', callback.headers['Cache-Control'])
            self.assertEqual(exchange.call_args.kwargs['data']['redirect_uri'], redirect_uri)
            replay = self.general.get(
                '/admin/google-drive/oauth/callback?code=one-time-code&state=' + state,
            )
            self.assertEqual(replay.status_code, 400, 'OAuth state must be single-use')

    def test_excel_reports_filter_closures_and_receipts_by_shift(self):
        operation_date = date(2026, 9, 16)
        with self.app.app_context():
            db.session.add(Turno(id_turno='MANANA', nombre_turno='Manana'))
            db.session.get(Sede, 2).monto_inicial_base_esperado = 40
            db.session.flush()
            night = ArqueoCaja(
                id_sede=2, id_turno='NOCHE', id_usuario='sala', fecha=operation_date,
                pos_tarjetas=110, yape=20, plin=10, efectivo=60, venta_sistema=200,
                efectivo_entregado=30, efectivo_dejado_caja_real=30,
            )
            morning = ArqueoCaja(
                id_sede=2, id_turno='MANANA', id_usuario='general', fecha=operation_date,
                pos_tarjetas=220, venta_sistema=220,
            )
            october = ArqueoCaja(
                id_sede=2, id_turno='NOCHE', id_usuario='sala', fecha=date(2026, 10, 3),
                pos_tarjetas=50, venta_sistema=50,
            )
            db.session.add_all([night, morning, october])
            db.session.flush()
            db.session.add_all([
                ArqueoComprobante(
                    id_arqueo=night.id_arqueo, tipo_movimiento='ingreso',
                    fecha_operacion=operation_date, tipo_comprobante='BOLETA',
                    serie_correlativo='NOCHE-0001', concepto='Consumo noche',
                    medio_pago='pos', importe=110, id_usuario='sala',
                    comprobante_url='/media/drive/receipt-photo-123',
                ),
                ArqueoComprobante(
                    id_arqueo=morning.id_arqueo, tipo_movimiento='ingreso',
                    fecha_operacion=operation_date, tipo_comprobante='BOLETA',
                    serie_correlativo='MANANA-0001', concepto='Consumo mañana',
                    medio_pago='pos', importe=220, id_usuario='general',
                ),
                ArqueoComprobante(
                    id_arqueo=night.id_arqueo, tipo_movimiento='egreso',
                    fecha_operacion=operation_date, tipo_comprobante='FACTURA',
                    serie_correlativo='NOCHE-E001', concepto='Compra de insumos',
                    medio_pago='efectivo', importe=15, id_usuario='sala',
                    comprobante_url='/media/drive/expense-photo-123',
                ),
                ArqueoComprobante(
                    id_arqueo=night.id_arqueo, tipo_movimiento='ingreso',
                    fecha_operacion=date(2026, 9, 18), tipo_comprobante='BOLETA',
                    serie_correlativo='NOCHE-0002', concepto='Consumo noche',
                    medio_pago='pos', importe=80, id_usuario='sala',
                ),
                ArqueoComprobante(
                    id_arqueo=october.id_arqueo, tipo_movimiento='ingreso',
                    fecha_operacion=date(2026, 10, 3), tipo_comprobante='BOLETA',
                    serie_correlativo='OCTUBRE-0001', concepto='Consumo octubre',
                    medio_pago='pos', importe=50, id_usuario='sala',
                ),
            ])
            db.session.commit()

        base = '/arqueo/export_report?period=day&date_start=2026-09-16&turno=NOCHE'
        arqueos_response = self.general.get(base + '&tipo=arqueos')
        self.assertEqual(arqueos_response.status_code, 200)
        arqueos_book = load_workbook(BytesIO(arqueos_response.data), read_only=True)
        detail_headers = next(arqueos_book['Arqueos Detalle'].iter_rows(min_row=1, values_only=True))
        closure_rows = list(arqueos_book['Arqueos Detalle'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(closure_rows), 1)
        self.assertEqual(closure_rows[0][3], 'Noche')
        self.assertEqual(detail_headers[10], 'Total efectivo contado')
        self.assertEqual(detail_headers[14:18], (
            'Efectivo a entregar (recomendado)',
            'Efectivo entregado (real)',
            'Efectivo en caja (recomendado)',
            'Efectivo en caja (real)',
        ))
        self.assertEqual(closure_rows[0][10], 200)
        self.assertEqual(closure_rows[0][14:18], (20, 30, 30, 30))
        summary_values = {
            row[0]: row[1]
            for row in arqueos_book['Resumen Ejecutivo'].iter_rows(min_row=3, values_only=True)
        }
        self.assertEqual(summary_values['Total efectivo contado'], 200)
        self.assertEqual(summary_values['Efectivo a entregar (recomendado) total'], 20)
        self.assertEqual(summary_values['Efectivo entregado (real) total'], 30)
        self.assertEqual(summary_values['Efectivo en caja (recomendado) total'], 30)
        self.assertEqual(summary_values['Efectivo en caja (real) total'], 30)
        self.assertEqual(
            next(arqueos_book['Comparativo Semanal'].iter_rows(min_row=1, values_only=True))[3],
            'Total efectivo contado',
        )
        self.assertEqual(
            next(arqueos_book['Comparativo Mensual'].iter_rows(min_row=1, values_only=True))[1],
            'Total efectivo contado',
        )
        arqueos_book.close()

        receipts_response = self.general.get(base + '&tipo=comprobantes')
        self.assertEqual(receipts_response.status_code, 200)
        receipts_book = load_workbook(BytesIO(receipts_response.data))
        receipt_sheet = receipts_book['Comprobantes 2026-09']
        receipt_rows = list(receipt_sheet.iter_rows(min_row=2, values_only=True))
        expense_sheet = receipts_book['Egresos 2026-09']
        expense_rows = list(expense_sheet.iter_rows(min_row=2, values_only=True))
        closure_sheet = receipts_book['Arqueos 2026-09']
        summary_rows = list(closure_sheet.iter_rows(min_row=2, values_only=True))
        closure_headers = next(closure_sheet.iter_rows(min_row=1, values_only=True))
        self.assertEqual(len(receipt_rows), 1)
        self.assertEqual(receipt_rows[0][3], 'NOCHE-0001')
        self.assertEqual(receipt_rows[0][8], 'Descargar foto')
        self.assertEqual(
            receipt_sheet.cell(2, 9).hyperlink.target,
            'http://localhost/media/drive/receipt-photo-123?descargar=1',
        )
        self.assertEqual(expense_rows[0][9], 'Descargar foto')
        self.assertEqual(
            expense_sheet.cell(2, 10).hyperlink.target,
            'http://localhost/media/drive/expense-photo-123?descargar=1',
        )
        self.assertEqual(len(summary_rows), 1)
        self.assertEqual(summary_rows[0][2], 'Noche')
        self.assertEqual(closure_headers[8], 'Total efectivo contado')
        self.assertEqual(closure_headers[10:14], (
            'Efectivo a entregar (recomendado)',
            'Efectivo entregado (real)',
            'Efectivo en caja (recomendado)',
            'Efectivo en caja (real)',
        ))
        self.assertEqual(summary_rows[0][8], 200)
        self.assertEqual(summary_rows[0][10:14], (20, 30, 30, 30))
        receipts_book.close()

        multi_month_response = self.general.get(
            '/arqueo/export_report?period=custom&date_start=2026-09-16&date_end=2026-10-03'
            '&turno=NOCHE&tipo=comprobantes',
            headers={'X-Forwarded-Proto': 'https'},
        )
        self.assertEqual(multi_month_response.status_code, 200)
        multi_month_book = load_workbook(BytesIO(multi_month_response.data))
        self.assertIn('Comprobantes 2026-09', multi_month_book.sheetnames)
        self.assertIn('Comprobantes 2026-10', multi_month_book.sheetnames)
        self.assertIn('Egresos 2026-09', multi_month_book.sheetnames)
        monthly_index = multi_month_book['Resumen mensual']
        self.assertEqual(monthly_index['A2'].value, '2026-09')
        self.assertEqual(monthly_index['B2'].value, 2)
        self.assertEqual(monthly_index['B2'].hyperlink.target, "#'Comprobantes 2026-09'!A1")
        self.assertEqual(monthly_index['A3'].value, '2026-10')
        self.assertEqual(monthly_index['B3'].value, 1)
        self.assertTrue(
            multi_month_book['Comprobantes 2026-09']['I2'].hyperlink.target.startswith('https://'),
        )
        self.assertEqual(
            [
                multi_month_book['Comprobantes 2026-09'].cell(row, 2).value
                for row in (2, 3)
            ],
            [datetime(2026, 9, 16), datetime(2026, 9, 18)],
        )
        self.assertEqual(
            multi_month_book['Comprobantes 2026-09']['B2'].value,
            datetime(2026, 9, 16),
        )
        self.assertEqual(
            multi_month_book['Comprobantes 2026-10']['B2'].value,
            datetime(2026, 10, 3),
        )
        multi_month_book.close()

        month_response = self.general.get('/arqueo/export_month?month=2026-09')
        self.assertEqual(month_response.status_code, 200)
        month_book = load_workbook(BytesIO(month_response.data), read_only=True)
        month_sheet = month_book['Restaurante']
        month_headers = next(month_sheet.iter_rows(min_row=1, values_only=True))
        month_rows = list(month_sheet.iter_rows(min_row=2, values_only=True))
        month_night_row = next(row for row in month_rows if row[2] == 'Noche')
        self.assertEqual(month_headers[12], 'Total efectivo contado')
        self.assertEqual(month_headers[13:17], (
            'Efectivo a entregar (recomendado)',
            'Efectivo entregado (real)',
            'Efectivo en caja (recomendado)',
            'Efectivo en caja (real)',
        ))
        self.assertEqual(len(month_rows), 2)
        self.assertEqual(month_night_row[12:17], (200, 20, 30, 30, 30))
        month_book.close()

    def test_admin_saves_rendered_url_to_same_closure_and_history(self):
        initial = self.save(self.sala, '/arqueo', {'efectivo': 500, 'venta_sistema': 500})
        self.action('confirmar_operacion')
        self.save(self.sala, '/arqueo', {'efectivo_entregado': 400, 'efectivo_dejado_caja_real': 100})
        self.action('confirmar_auditoria')
        self.action('confirmar_cierre')
        self.action('editar_etapa', 2, self.general)
        edited = self.save(self.general, '/arqueo?sede=2&turno=NOCHE', {'efectivo': 510, 'observaciones': ''})
        self.action('confirmar_edicion_etapa', 2, self.general)
        with self.app.app_context():
            self.assertEqual(ArqueoCaja.query.count(), 1)
            closure = ArqueoCaja.query.one()
            self.assertEqual((closure.id_sede, closure.id_turno, closure.id_usuario), (2, 'NOCHE', 'sala'))
            self.assertEqual(closure.efectivo, 510)
            self.assertEqual(closure.efectivo_dejado_caja_real, 100)
        self.assertTrue({log['id'] for log in initial['logs']} <= {log['id'] for log in edited['logs']})
        rejected = self.sala.post('/arqueo', json={'fields': {'efectivo': 999}}, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(rejected.status_code, 409)

    def run_js(self, script):
        result = subprocess.run(['node', '-'], input=script, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_past_closure_without_lock_metadata_shows_same_values_for_both_roles(self):
        values = dict(monto_inicial=100, pos_tarjetas=200, yape=0, plin=40,
                      efectivo=500, venta_sistema=660, efectivo_entregado=400,
                      efectivo_dejado_caja_real=100)
        with self.app.app_context():
            db.session.add(ArqueoCaja(
                id_sede=2, id_turno='NOCHE', id_usuario='sala', fecha=date(2026, 9, 15),
                campos_bloqueados_json='[]', venta_sistema_guardada=False,
                efectivo_entregado_guardado=False, efectivo_dejado_guardado=False,
                gastos_json=json.dumps([dict(id='g1', tipo='Comida', nombre='Cena', monto=20, bloqueado=True)]),
                **values,
            ))
            db.session.commit()
        for client in (self.general, self.sala):
            with client.session_transaction() as session:
                session['app_date'] = '2026-09-15'
            with patch('app._get_operation_date', return_value=datetime(2026, 9, 16)):
                page = client.get('/arqueo?sede=2&turno=NOCHE').get_data(as_text=True)
            for name, value in values.items():
                self.assertIn(f'name="{name}" value="{value:.2f}"', page, name)
            self.assertIn('id="sum-total-ingresos">640.00</span>', page)
            self.assertIn('name="gasto_nombre[]" value="Cena"', page)
        # Consultar el historico no modifica montos ni marcas de bloqueo/guardado.
        with self.app.app_context():
            cierre = ArqueoCaja.query.one()
            self.assertEqual(cierre.campos_bloqueados_json, '[]')
            self.assertFalse(cierre.venta_sistema_guardada)
            self.assertFalse(cierre.efectivo_entregado_guardado)
            self.assertFalse(cierre.efectivo_dejado_guardado)
            for name, value in values.items():
                self.assertEqual(getattr(cierre, name), value)

    def test_current_partial_closure_keeps_unsaved_sala_inputs_empty(self):
        self.save(self.sala, '/arqueo', {'pos_tarjetas': '200'})
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 16)):
            page = self.sala.get('/arqueo').get_data(as_text=True)
        self.assertIn('name="pos_tarjetas" value="200.00"', page)
        for name in ('yape', 'plin', 'efectivo', 'venta_sistema',
                     'efectivo_entregado', 'efectivo_dejado_caja_real'):
            self.assertIn(f'name="{name}" value=""', page, name)

    def test_past_date_without_closure_keeps_inputs_empty(self):
        with self.sala.session_transaction() as session:
            session['app_date'] = '2026-09-15'
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 16)):
            page = self.sala.get('/arqueo').get_data(as_text=True)
        self.assertIn('name="pos_tarjetas" value=""', page)
        with self.app.app_context():
            self.assertEqual(ArqueoCaja.query.count(), 0)

    def test_opening_must_be_confirmed_for_current_operation_date(self):
        url = '/arqueo?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token'}
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 16)):
            blocked = self.sala.post(url, json={'fields': {'pos_tarjetas': '100'}}, headers=headers)
            self.assertEqual(blocked.status_code, 409)
            opened = self.sala.post(url, json={'section': 'apertura', 'fields': {'monto_inicial': 0}}, headers=headers)
            self.assertEqual(opened.status_code, 200)
            self.assertTrue(opened.json['apertura_confirmada'])
            saved = self.sala.post(url, json={'fields': {'pos_tarjetas': '100'}}, headers=headers)
            self.assertEqual(saved.status_code, 200)
            self.assertFalse(saved.json['seccion_1_guardada'])
        with self.app.app_context():
            cierre = ArqueoCaja.query.one()
            self.assertEqual((cierre.id_sede, cierre.id_turno), (2, 'NOCHE'))
            self.assertEqual(cierre.apertura_confirmada_por, 'sala')
            self.assertIsNotNone(cierre.apertura_confirmada_en)

    def test_closure_formula_keeps_base_and_site_expected_amount_separate(self):
        from app import _calc_cierre_operativo

        result = _calc_cierre_operativo(
            200, 100, 100, 100, 200, 320,
            [{'monto': 10}], gastos_detallados=20,
        )
        self.assertEqual(result['total_ingresos'], 500)
        self.assertEqual(result['gastos_totales'], 30)
        self.assertEqual(result['subtotal'], 530)
        self.assertEqual(result['subtotal'] - 200, 330)
        self.assertEqual(result['diferencia'], 10)

    def test_income_receipts_do_not_double_add_to_channels_and_can_be_voided(self):
        self.ensure_opening(self.sala, '/arqueo')
        url = '/api/arqueo/comprobantes?sede=2&turno=NOCHE'
        headers = {'X-CSRFToken': 'test-token', 'X-Requested-With': 'XMLHttpRequest'}
        created = self.sala.post(url, data={
            'tipo_movimiento': 'ingreso',
            'concepto': 'Leche de tigre',
            'tipo_comprobante': 'Boleta',
            'serie_correlativo': 'NW01-0001',
            'medio_pago': 'pos',
            'importe': '25.00',
            'sumar_al_canal': 'on',
        }, headers=headers)
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        receipt_id = created.json['item']['id']
        self.assertFalse(created.json['item']['sumado_a_cierre'])
        self.assertEqual(created.json['comparison']['total_comprobantes_ingreso'], 25)
        self.assertEqual(created.json['comparison']['venta_pos'], 0)
        with self.app.app_context():
            self.assertEqual(CatalogoConceptoIngreso.query.one().nombre, 'Leche de tigre')

        edited = self.general.post(url, data={
            'accion': 'guardar',
            'id_comprobante': str(receipt_id),
            'tipo_movimiento': 'ingreso',
            'concepto': 'Consumo salón',
            'tipo_comprobante': 'Boleta',
            'serie_correlativo': 'NW01-0002',
            'medio_pago': 'efectivo',
            'importe': '30.00',
        }, headers=headers)
        self.assertEqual(edited.status_code, 200, edited.get_data(as_text=True))
        self.assertEqual(edited.json['comparison']['total_comprobantes_ingreso'], 30)

        cancelled = self.general.post(url, data={
            'accion': 'anular', 'id_comprobante': str(receipt_id),
        }, headers=headers)
        self.assertEqual(cancelled.status_code, 200, cancelled.get_data(as_text=True))
        self.assertEqual(cancelled.json['item']['estado'], 'anulado')
        self.assertEqual(cancelled.json['comparison']['total_comprobantes_ingreso'], 0)
        self.save(self.sala, '/arqueo', {'pos_tarjetas': '320', 'venta_sistema': '330'})
        with self.app.app_context():
            self.assertEqual(ArqueoComprobante.query.count(), 1)
            self.assertEqual(ArqueoComprobanteHistorial.query.count(), 3)
            self.assertEqual(ArqueoCaja.query.one().pos_tarjetas, 320)

    def test_incomplete_legacy_expense_can_be_edited_without_fabricating_supplier_data(self):
        self.ensure_opening(self.sala, '/arqueo')
        with self.app.app_context():
            cierre = ArqueoCaja.query.one()
            item = ArqueoComprobante(
                id_arqueo=cierre.id_arqueo,
                tipo_movimiento='egreso',
                fecha_operacion=date(2026, 9, 16),
                tipo_comprobante='EGRESO',
                concepto='Gasto antiguo',
                medio_pago='efectivo',
                importe=15,
                id_usuario='sala',
            )
            db.session.add(item)
            db.session.commit()
            item_id = item.id_comprobante
        response = self.general.post('/api/arqueo/comprobantes?sede=2&turno=NOCHE', data={
            'accion': 'guardar',
            'id_comprobante': str(item_id),
            'tipo_movimiento': 'egreso',
            'concepto': 'Gasto antiguo editado',
            'medio_pago': 'efectivo',
            'importe': '16.00',
        }, headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        with self.app.app_context():
            item = db.session.get(ArqueoComprobante, item_id)
            self.assertEqual(item.concepto, 'Gasto antiguo editado')
            self.assertEqual(item.importe, 16)
            self.assertIsNone(item.proveedor_doc)
            self.assertIsNone(item.destino_nombre)

    def test_cash_sections_respect_each_role_at_every_stage(self):
        function = self.template.split('function canEditStage(stage) {', 1)[1].split('function updateStagePanels', 1)[0]
        self.run_js("""
            const assert = require('node:assert/strict');
            let canInsert=true, canUpdate=false, canCompleteSharedClosure=false, editingStage=null, activeStage=3, closureClosed=false, isAdminGeneral=false, isReadOnly=false;
            function canEditStage(stage) {""" + function + """
            assert.equal(canEditStage(2), false);
            assert.equal(canEditStage(3), true);
            isReadOnly=true;
            assert.equal(canEditStage(3), false);
            canCompleteSharedClosure=true;
            assert.equal(canEditStage(2), false);
            assert.equal(canEditStage(3), true);
            assert.equal(canEditStage(4), false);
            canCompleteSharedClosure=false;
            isReadOnly=false;
            editingStage=2;
            assert.equal(canEditStage(2), false);
            assert.equal(canEditStage(3), false);
            canUpdate=true;
            assert.equal(canEditStage(2), true);
            editingStage=null; closureClosed=true;
            assert.equal(canEditStage(3), false);
            isAdminGeneral=true; editingStage=3;
            assert.equal(canEditStage(3), true);
        """)

    def test_admin_can_send_empty_observations_without_changing_sala(self):
        function = self.template.split('function collectChangedFields() {', 1)[1].split('function saveChanged', 1)[0]
        self.run_js("""
            const assert = require('node:assert/strict');
            let isAdminGeneral = true;
            const dirtyFields = new Set(['observaciones']);
            const document = {querySelector: () => ({value: '', disabled: false})};
            function collectChangedFields() {""" + function + """
            assert.deepEqual(collectChangedFields(), {observaciones: ''});
            isAdminGeneral = false;
            assert.deepEqual(collectChangedFields(), {observaciones: ''});
        """)

    def autosave(self, fields, client=None, url='/arqueo'):
        self.ensure_opening(client or self.sala, url)
        if {'pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema'}.intersection(fields):
            self.confirm_detail_sections(client or self.sala, url)
        response = (client or self.sala).post(url, json={'fields': fields, 'event': 'AUTOGUARDADO_5MIN'},
                                             headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['ok'])
        return response.json

    def test_autosave_keeps_active_stage_editable(self):
        first = self.autosave({'pos_tarjetas': '1', 'venta_sistema': '2'})
        self.assertIn('pos_tarjetas', first['locked_fields'])
        self.assertIn('venta_sistema', first['locked_fields'])
        self.assertTrue(first['venta_sistema_guardada'])
        self.assertTrue(first['audit_enabled'])
        saved = self.autosave({'pos_tarjetas': '125.50', 'venta_sistema': '250'})
        with patch('app._get_operation_date', return_value=datetime(2026, 9, 16)):
            page = self.sala.get('/arqueo').get_data(as_text=True)
        self.assertEqual(saved['resumen']['total_ingresos'], 125.5)
        self.assertIn('name="pos_tarjetas" value="125.50"', page)
        self.assertIn('name="venta_sistema" value="250.00"', page)
        drafts = re.search(r'var dirtyFields = new Set\((\[.*?\])\)', page).group(1)
        self.assertEqual(set(json.loads(drafts)), set())

    def test_expense_name_does_not_lock_before_amount_is_entered(self):
        expense = {'id': 'draft-expense', 'tipo': 'Comida', 'nombre': 'Cena', 'monto': ''}
        for save in (self.autosave, lambda fields: self.save(self.sala, '/arqueo', fields)):
            saved = save({'gastos': [expense]})
            self.assertFalse(saved['gastos'][0]['bloqueado'])
            self.assertIsNone(saved['gastos'][0]['monto'])
        page = self.sala.get('/arqueo').get_data(as_text=True)
        self.assertIn('name="gasto_monto[]" value=""', page)
        expense['monto'] = '19.50'
        saved = self.autosave({'gastos': [expense]})
        self.assertEqual(saved['gastos'][0]['monto'], 19.50)
        self.assertFalse(saved['gastos'][0]['bloqueado'])
        saved = self.save(self.sala, '/arqueo', {'gastos': [expense]})
        self.assertFalse(saved['gastos'][0]['bloqueado'])

    def test_autosave_does_not_confirm_or_close_cash_delivery(self):
        self.save(self.sala, '/arqueo', {'efectivo': '200', 'venta_sistema': '200'})
        self.action('confirmar_operacion')
        saved = self.autosave({'efectivo_entregado': '1'})
        self.assertFalse(saved['efectivo_entregado_guardado'])
        self.save(self.sala, '/arqueo', {'efectivo_entregado': '150'})
        saved = self.autosave({'efectivo_dejado_caja_real': '50'})
        self.assertFalse(saved['closure_complete'])
        self.assertFalse(saved['efectivo_dejado_guardado'])
        self.action('confirmar_auditoria')
        result = self.action('confirmar_cierre')
        self.assertTrue(result['closure_complete'])

    def test_omitted_expenses_survive_and_deletion_requires_explicit_id(self):
        confirmed = {'id': 'confirmed', 'tipo': 'Comida', 'nombre': 'Cena', 'monto': '20'}
        self.save(self.sala, '/arqueo', {'gastos': [confirmed]})
        draft = {'id': 'draft', 'tipo': 'Otros', 'nombre': 'En proceso', 'monto': ''}
        self.autosave({'gastos': [confirmed, draft]})
        saved = self.autosave({'gastos': []})
        self.assertEqual([g['id'] for g in saved['gastos']], ['confirmed', 'draft'])
        saved = self.autosave({'gastos': [{'id': 'draft', 'deleted': True}]})
        self.assertEqual([g['id'] for g in saved['gastos']], ['confirmed'])

    def test_autosave_preserves_legacy_tips_and_rejects_increases(self):
        self.save(self.sala, '/arqueo', {'pos_tarjetas': '100'})
        tip = {'id': 'tip', 'tipo': 'Propina', 'nombre': 'Propina', 'monto': 10}
        with self.app.app_context():
            closure = ArqueoCaja.query.one()
            closure.gastos_json = json.dumps([tip])
            db.session.commit()
        saved = self.autosave({'pos_tarjetas': '999'})
        self.assertEqual(saved['gastos'][0]['monto'], 10)
        tip['monto'] = 150
        response = self.sala.post('/arqueo', json={'section': 'partial', 'fields': {'gastos': [tip]}},
                                  headers={'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('+ Propina', response.json['message'])
        with self.app.app_context():
            self.assertEqual(json.loads(ArqueoCaja.query.one().gastos_json)[0]['monto'], 10)

    def test_admin_autosave_does_not_close_expenses(self):
        expense = {'id': 'confirmed', 'tipo': 'Comida', 'nombre': 'Cena', 'monto': '20'}
        self.save(self.sala, '/arqueo', {'gastos': [expense]})
        saved = self.autosave({'gastos': [expense]}, client=self.general, url='/arqueo?sede=2&turno=NOCHE')
        self.assertFalse(saved['gastos'][0]['bloqueado'])

    def test_typing_schedules_five_minute_draft_without_saving_on_focus(self):
        body = self.template.split('function markDirty(name) {', 1)[1].split("document.querySelectorAll('input, select, textarea')", 1)[0]
        self.run_js("""
            const assert = require('node:assert/strict');
            let dirtyFields = new Set(), lockedFields = new Set(), isAdminGeneral = false;
            let autosaveTimer, dirtyRevision = 0, delay, callback, eventName;
            const selectedStage=2, editingStage=null;
            function canEditStage() { return true; }
            function clearTimeout() {}
            function setTimeout(fn, milliseconds) { callback = fn; delay = milliseconds; return 1; }
            function saveChanged(event) { eventName = event; return Promise.resolve(); }
            function markDirty(name) {""" + body + """
            markDirty('gastos');
            assert.equal(delay, 300000);
            assert.equal(dirtyRevision, 1);
            assert(dirtyFields.has('gastos'));
            assert.equal(eventName, undefined);
            callback();
            assert.equal(eventName, 'AUTOGUARDADO_5MIN');
        """)
        self.assertNotIn("addEventListener('focus', function () { markDirty", self.template)

    def test_late_autosave_response_preserves_changes_typed_while_saving(self):
        body = self.template.split('function saveChanged(eventName) {', 1)[1].split('function markDirty(name)', 1)[0]
        body = re.sub(r'\{\{ url_for\("arqueo".*?\}\}', '"/arqueo"', body)
        self.run_js("""
            const assert = require('node:assert/strict');
            let dirtyFields = new Set(['gastos']), dirtyRevision = 1, saveInProgress = false;
            let autosaveTimer, activeSavePromise = null, isAdminGeneral = true, ventaSistemaGuardada, auditEnabled, seccionOperativaGuardada;
            const arqueoUrl='/arqueo', selectedStage=2, cleanEvents=[];
            const window={CSRF_TOKEN:'test', dispatchEvent: event => cleanEvents.push(event.type)};
            class CustomEvent { constructor(type) { this.type = type; } }
            let efectivoEntregadoGuardado, efectivoDejadoGuardado, release;
            const saveBtn = {disabled: false};
            function clearTimeout() {}
            function collectChangedFields() { return {gastos: [{id: 'g1', nombre: 'Cena', monto: '1'}]}; }
            function setStatus() {}
            function lockSavedFields() {}
            function updateGastosState() {}
            function clearPersistedArqueoFields() {}
            function renderHistorial() {}
            function updateSummary() {}
            function renderProgress() {}
            function updateStagePanels() { saveBtn.disabled=false; }
            function showSuccessToast() {}
            function fetch() { return new Promise(resolve => { release = resolve; }); }
            function readArqueoResponse(response) { return response.json(); }
            function saveChanged(eventName) {""" + body + """
            (async () => {
                let saving = saveChanged('AUTOGUARDADO_5MIN');
                assert.equal(saveInProgress, true);
                dirtyFields.add('pos_tarjetas'); dirtyRevision++;
                release({ok: true, json: async () => ({ok: true, locked_fields: [], gastos: []})});
                await saving;
                assert(dirtyFields.has('pos_tarjetas'));
                assert(dirtyFields.has('gastos'));
                assert.equal(saveInProgress, false);
                saving = saveChanged('GUARDADO_MANUAL');
                release({ok: true, json: async () => ({ok: true, locked_fields: [], gastos: []})});
                await saving;
                assert.equal(dirtyFields.size, 0);
                assert(cleanEvents.includes('p29-cash-clean'));
                assert.equal(saveBtn.disabled, false);
            })().catch(error => { console.error(error); process.exitCode = 1; });
        """)

    def test_rendered_javascript_syntax_for_both_roles(self):
        for client in (self.general, self.sala):
            page = client.get('/arqueo?sede=2&turno=NOCHE').get_data(as_text=True)
            for script in re.findall(r'<script>(.*?)</script>', page, re.S):
                result = subprocess.run(
                    ['node', '--check', '-'], input=script, text=True,
                    encoding='utf-8', capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
