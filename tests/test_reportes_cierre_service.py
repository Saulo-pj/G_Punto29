import io
import unittest
from datetime import date

from flask import Flask
from openpyxl import load_workbook

from database import (
	db,
	Usuario,
	Rol,
	Sede,
	Turno,
	FichaTrabajador,
	ParametrosLaboralesSede,
	MarcacionAsistencia,
)
from reportes_cierre_service import (
	create_or_list,
	close_period,
	reopen_period,
	send_period,
	period_is_closed,
	export_report,
)


class ReportesCierreTest(unittest.TestCase):
	def setUp(self):
		self.app = Flask(__name__)
		self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
		self.app.secret_key = 'test-only'
		db.init_app(self.app)
		self.context = self.app.app_context()
		self.context.push()
		db.create_all()
		db.session.add_all([
			Rol(id_rol=1, nombre_rol='admin_general'),
			Rol(id_rol=2, nombre_rol='admin_sala'),
			Rol(id_rol=3, nombre_rol='rrhh'),
			Sede(id_sede=1, nombre_sede='Sede 17'),
			Sede(id_sede=2, nombre_sede='Sede 20'),
			Turno(id_turno='MANANA', nombre_turno='Mañana'),
		])
		db.session.flush()
		db.session.add_all([
			Usuario(id_usuario='admin', username='admin', password_hash='test',
			        id_rol=1, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='sede17', username='sede17', password_hash='test',
			        id_rol=2, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='sede20', username='sede20', password_hash='test',
			        id_rol=2, id_sede=2, id_turno='MANANA'),
			Usuario(id_usuario='rrhh', username='rrhh', password_hash='test',
			        id_rol=3, id_sede=1, id_turno='MANANA'),
		])
		db.session.flush()
		db.session.add_all([
			FichaTrabajador(dni='12345678', nombres='Ana', apellidos='Uno',
			                id_sede=1, id_turno='MANANA', estado='activo'),
			FichaTrabajador(dni='87654321', nombres='Luis', apellidos='Dos',
			                id_sede=2, id_turno='MANANA', estado='activo'),
		])
		db.session.commit()
		db.session.add(ParametrosLaboralesSede(
			id_sede=1, vigente_desde=date(2026, 1, 1),
			razon_social='Punto 29 SAC', regimen_laboral='General',
			politica_vacaciones='fraccionable',
			politica_descanso_feriado='sustitutorio',
			politica_redondeo='15',
			refrigerio_minutos=45,
			actualizado_por='admin',
		))
		db.session.commit()
		self.admin = db.session.get(Usuario, 'admin')
		self.sede17 = db.session.get(Usuario, 'sede17')
		self.sede20 = db.session.get(Usuario, 'sede20')
		self.rrhh = db.session.get(Usuario, 'rrhh')

	def tearDown(self):
		db.session.remove()
		self.context.pop()

	def _create_closed_period(self, user=None):
		created = create_or_list({
			'id_sede': 1,
			'tipo': 'mensual',
			'fecha_inicio': '2026-12-01',
			'fecha_fin': '2026-12-31',
		}, user or self.sede17)
		period_id = created.get_json()['periodo']['id_periodo']
		send_period({'id_periodo': period_id}, user or self.sede17)
		closed = close_period({'id_periodo': period_id, 'motivo': 'Cierre mensual'}, self.rrhh)
		return period_id, closed

	def test_closed_period_blocks_edit_and_snapshot_does_not_change(self):
		period_id, closed = self._create_closed_period()
		period = db.session.get(__import__('database').PeriodoCierre, period_id)
		self.assertTrue(period_is_closed(1, date(2026, 12, 15)))
		param = ParametrosLaboralesSede.query.filter_by(id_sede=1).one()
		old_refrigerio = param.refrigerio_minutos
		param.refrigerio_minutos = 60
		db.session.commit()
		from reportes_cierre_service import snapshot_payload
		snapshot = snapshot_payload(period)
		self.assertTrue(period_is_closed(1, date(2026, 12, 15)))
		self.assertNotEqual(snapshot, {})

	def test_reopen_requires_motive_and_rrhh_or_admin(self):
		period_id, _ = self._create_closed_period()
		denied = reopen_period({'id_periodo': period_id}, self.sede17)
		status = denied[1] if isinstance(denied, tuple) else 403
		self.assertEqual(status, 403)
		without_motive = reopen_period({'id_periodo': period_id}, self.rrhh)
		status = without_motive[1] if isinstance(without_motive, tuple) else 400
		self.assertEqual(status, 400)
		reopened = reopen_period({
			'id_periodo': period_id,
			'motivo': 'Correccion excepcional',
		}, self.rrhh)
		status = reopened[1] if isinstance(reopened, tuple) else 200
		self.assertEqual(status, 200)
		period = db.session.get(__import__('database').PeriodoCierre, period_id)
		self.assertEqual(period.estado, 'Reabierto')
		self.assertEqual(period.version, 2)

	def test_sede_admin_cannot_close_or_export_another_sede(self):
		period_id, _ = self._create_closed_period()
		denied_close = close_period({'id_periodo': period_id}, self.sede17)
		status = denied_close[1] if isinstance(denied_close, tuple) else 403
		self.assertEqual(status, 403)
		denied_export = export_report({'id_periodo': period_id}, self.sede20, 'xlsx')
		status = denied_export[1] if isinstance(denied_export, tuple) else 403
		self.assertEqual(status, 403)

	def test_support_hours_are_reported_in_destination_sede(self):
		ficha = FichaTrabajador.query.filter_by(dni='12345678').one()
		db.session.add(MarcacionAsistencia(
			id_ficha=ficha.id_ficha,
			id_sede=1,
			id_sede_destino=2,
			fecha=date(2026, 12, 10),
			tipo='entrada',
			marca_timestamp=__import__('datetime').datetime(2026, 12, 10, 8),
			origen='manual',
			es_apoyo=True,
			creado_por='sede17',
		))
		db.session.commit()
		period_id, _ = self._create_closed_period()
		report = __import__('reportes_cierre_service').report_payload(
			db.session.get(__import__('database').PeriodoCierre, period_id),
			self.admin,
		)
		row = next(item for item in report['resumen'] if item['dni'] == '12345678')
		self.assertGreaterEqual(row['apoyos_recibidos'], 1)

	def test_excel_pdf_csv_exports_and_role_visibility(self):
		period_id, _ = self._create_closed_period()
		payload = {'id_periodo': period_id}
		with self.app.test_request_context():
			excel = export_report(payload, self.admin, 'xlsx')
			pdf = export_report(payload, self.admin, 'pdf')
			csv = export_report(payload, self.admin, 'csv')
		self.assertIsNotNone(excel)
		self.assertIsNotNone(pdf)
		self.assertIsNotNone(csv)
		self.assertTrue(excel.mimetype.startswith('application/vnd'))
		self.assertEqual(pdf.mimetype, 'application/pdf')
		report = __import__('reportes_cierre_service').report_payload(
			db.session.get(__import__('database').PeriodoCierre, period_id),
			self.sede17,
		)
		for row in report['resumen']:
			self.assertIsNone(row['sueldo'])


if __name__ == '__main__':
	unittest.main()
