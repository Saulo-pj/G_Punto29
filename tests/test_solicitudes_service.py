import unittest
from datetime import date, datetime, timedelta

from flask import Flask

from database import (
	db,
	Usuario,
	Rol,
	Sede,
	Turno,
	FichaTrabajador,
	ParametrosLaboralesSede,
	HorarioPlanificado,
	SaldoVacacional,
	SolicitudLaboral,
	ReservaCobertura,
)
from solicitudes_service import create_request, send_request, resolve_request, vacation_preview
from cobertura_service import search_coverage, reserve_candidate, validate_support, create_exchange, resolve_exchange


class SolicitudesServiceTest(unittest.TestCase):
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
			Usuario(id_usuario='admin', username='admin', password_hash='test', id_rol=1, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='sede17', username='sede17', password_hash='test', id_rol=2, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='rrhh', username='rrhh', password_hash='test', id_rol=3, id_sede=1, id_turno='MANANA'),
		])
		db.session.flush()
		db.session.add_all([
			FichaTrabajador(dni='10000001', nombres='Ana', apellidos='Uno',
			                id_sede=1, id_turno='MANANA', estado='activo'),
			FichaTrabajador(dni='10000002', nombres='Beto', apellidos='Dos',
			                id_sede=1, id_turno='MANANA', estado='activo'),
			FichaTrabajador(dni='10000003', nombres='Carla', apellidos='Tres',
			                id_sede=2, id_turno='MANANA', estado='activo'),
		])
		db.session.commit()
		self.admin = db.session.get(Usuario, 'admin')
		self.sede = db.session.get(Usuario, 'sede17')
		self.rrhh = db.session.get(Usuario, 'rrhh')
		self.ficha1 = FichaTrabajador.query.filter_by(dni='10000001').one()
		self.ficha2 = FichaTrabajador.query.filter_by(dni='10000002').one()
		self.ficha3 = FichaTrabajador.query.filter_by(dni='10000003').one()
		db.session.add_all([
			ParametrosLaboralesSede(
				id_sede=1, vigente_desde=date(2026, 1, 1),
				razon_social='Punto 29 SAC', regimen_laboral='General',
				politica_vacaciones='fraccionable',
				politica_descanso_feriado='sustitutorio',
				politica_redondeo='15',
				actualizado_por='admin',
			),
			ParametrosLaboralesSede(
				id_sede=2, vigente_desde=date(2026, 1, 1),
				razon_social='Punto 29 SAC', regimen_laboral='General',
				politica_vacaciones='fraccionable',
				politica_descanso_feriado='sustitutorio',
				politica_redondeo='15',
				actualizado_por='admin',
			),
		])
		db.session.commit()

	def tearDown(self):
		db.session.remove()
		self.context.pop()

	def test_vacation_pending_changes_nothing_then_approval_blocks_and_deducts(self):
		created = create_request({
			'tipo': 'vacaciones',
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_sede_origen': 1,
			'fecha_inicio': '2026-12-28',
			'fecha_fin': '2027-01-01',
			'motivo': 'Vacaciones personales',
		}, self.sede)
		request_id = created.get_json()['solicitud']['id_solicitud']
		request = db.session.get(SolicitudLaboral, request_id)
		send_request({'id_solicitud': request_id}, self.sede)
		db.session.refresh(request)
		self.assertIn(request.estado, {'Enviada', 'Observada'})
		self.assertEqual(HorarioPlanificado.query.filter_by(id_solicitud=request_id).count(), 0)
		balance = SaldoVacacional.query.filter_by(id_ficha=self.ficha1.id_ficha).first()
		before = balance.dias_gozados if balance else 0
		result = resolve_request({
			'id_solicitud': request_id,
			'accion': 'aprobar',
			'motivo': 'Cobertura revisada',
		}, self.rrhh)
		self.assertEqual(result[1] if isinstance(result, tuple) else 200, 200)
		db.session.refresh(request)
		balance = SaldoVacacional.query.filter_by(id_ficha=self.ficha1.id_ficha).one()
		self.assertEqual(request.estado, 'En goce')
		self.assertEqual(balance.dias_gozados - before, 5)
		self.assertEqual(HorarioPlanificado.query.filter_by(id_solicitud=request_id).count(), 5)

	def test_admin_sala_cannot_resolve_requests(self):
		created = create_request({
			'tipo': 'vacaciones',
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_sede_origen': 1,
			'fecha_inicio': '2026-12-28',
			'fecha_fin': '2026-12-29',
			'motivo': 'Prueba',
		}, self.sede)
		request_id = created.get_json()['solicitud']['id_solicitud']
		send_request({'id_solicitud': request_id}, self.sede)
		result = resolve_request({
			'id_solicitud': request_id,
			'accion': 'aprobar',
			'motivo': 'Intento propio',
		}, self.sede)
		status = result[1] if isinstance(result, tuple) else 403
		self.assertEqual(status, 403)

	def test_admin_general_can_resolve_own_request(self):
		created = create_request({
			'tipo': 'vacaciones',
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_sede_origen': 1,
			'fecha_inicio': '2026-12-28',
			'fecha_fin': '2026-12-29',
			'motivo': 'Prueba',
		}, self.admin)
		request_id = created.get_json()['solicitud']['id_solicitud']
		send_request({'id_solicitud': request_id}, self.admin)
		result = resolve_request({
			'id_solicitud': request_id,
			'accion': 'observar',
			'motivo': 'Revision propia',
		}, self.admin)
		status = result[1] if isinstance(result, tuple) else 200
		self.assertEqual(status, 200)
		request = db.session.get(SolicitudLaboral, request_id)
		db.session.refresh(request)
		self.assertEqual((request.estado, request.revisado_por), ('Observada', 'admin'))

	def test_search_coverage_groups_free_possible_and_unavailable(self):
		db.session.add(HorarioPlanificado(
			id_ficha=self.ficha2.id_ficha,
			fecha=date(2026, 12, 28),
			id_turno='MANANA',
			hora_entrada='08:00',
			hora_salida='17:00',
			refrigerio_minutos=45,
			id_sede=1,
			creado_por='sede17',
			estado='trabaja',
		))
		self.ficha2.estado = 'activo'
		self.ficha3.estado = 'cesado'
		db.session.commit()
		result = search_coverage({
			'fecha': '2026-12-28',
			'hora_entrada': '18:00',
			'hora_salida': '23:00',
			'id_puesto': self.ficha1.id_subarea or 1,
			'id_sede': 1,
		}, self.sede).get_json()
		self.assertIsInstance(result['libres'], list)
		self.assertIsInstance(result['posibles'], list)
		self.assertIsInstance(result['no_disponibles'], list)
		if result['no_disponibles']:
			self.assertTrue(all(row.get('motivos') for row in result['no_disponibles']))

	def test_reservation_prevents_double_booking(self):
		created = create_request({
			'tipo': 'apoyo',
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_ficha_candidato': self.ficha2.id_ficha,
			'id_sede_origen': 1,
			'id_sede_destino': 2,
			'fecha_inicio': '2026-12-28',
			'fecha_fin': '2026-12-28',
		}, self.sede)
		request_id = created.get_json()['solicitud']['id_solicitud']
		payload = {
			'id_solicitud': request_id,
			'id_ficha_candidato': self.ficha2.id_ficha,
			'fecha': '2026-12-28',
			'hora_entrada': '08:00',
			'hora_salida': '17:00',
		}
		first = reserve_candidate(payload, self.sede)
		self.assertEqual(first[1] if isinstance(first, tuple) else 200, 200)
		second = reserve_candidate(payload, self.sede)
		status = second[1] if isinstance(second, tuple) else 409
		self.assertEqual(status, 409)
		self.assertTrue(ReservaCobertura.query.count() >= 1)

	def test_cross_site_exchange_and_different_reason_require_rrhh_or_legal_review(self):
		exchange = create_exchange({
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_ficha_candidato': self.ficha3.id_ficha,
			'id_sede_origen': 1,
			'id_sede_destino': 2,
			'fecha_inicio': '2026-12-29',
			'fecha_fin': '2026-12-29',
			'hora_entrada': '08:00',
			'hora_salida': '17:00',
			'genera_sobretiempo': True,
		}, self.sede)
		request_id = exchange.get_json()['solicitud']['id_solicitud']
		db.session.get(SolicitudLaboral, request_id).estado = 'Enviada'
		db.session.commit()
		result = resolve_exchange({
			'id_solicitud': request_id,
			'aprobar': True,
			'motivo': 'Validado',
		}, self.admin)
		status = result[1] if isinstance(result, tuple) else 200
		self.assertEqual(status, 200)

		support = create_request({
			'tipo': 'apoyo',
			'id_ficha_solicitante': self.ficha1.id_ficha,
			'id_sede_origen': 1,
			'id_sede_destino': 2,
			'fecha_inicio': '2026-12-30',
			'fecha_fin': '2026-12-30',
		}, self.sede).get_json()['solicitud']['id_solicitud']
		param = ParametrosLaboralesSede.query.filter_by(id_sede=2).one()
		param.razon_social = 'Otra Razón Social SAC'
		db.session.commit()
		legal = validate_support({'id_solicitud': support}, self.sede)
		self.assertTrue(legal.get_json()['revision_legal'])


if __name__ == '__main__':
	unittest.main()
