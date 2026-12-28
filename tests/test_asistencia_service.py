import json
import os
import tempfile
import unittest
from datetime import date, datetime
from flask import Flask
from flask_login import LoginManager

from database import (
	db,
	Usuario,
	Rol,
	Sede,
	Turno,
	FichaTrabajador,
	MarcacionAsistencia,
	SolicitudCorreccionMarcacion,
	CorreccionMarcacion,
	Area,
	FeriadoLaboral,
	IncidenciaLaboral,
)
from rrhh_config_service import resolve_correction
from asistencia_service import calculate_hours, attendance_alerts


class AsistenciaServiceTest(unittest.TestCase):
	def setUp(self):
		self.app = Flask(__name__)
		self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
		self.app.secret_key = 'test-only'
		db.init_app(self.app)
		manager = LoginManager(self.app)
		manager.user_loader(lambda key: db.session.get(Usuario, key))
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
			Turno(id_turno='NOCHE', nombre_turno='Noche'),
		])
		db.session.flush()
		db.session.add_all([
			Usuario(id_usuario='admin', username='admin', password_hash='test', id_rol=1, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='sede', username='sede', password_hash='test', id_rol=2, id_sede=1, id_turno='MANANA'),
			Usuario(id_usuario='rrhh', username='rrhh', password_hash='test', id_rol=3, id_sede=1, id_turno='MANANA'),
		])
		db.session.commit()
		self.admin = db.session.get(Usuario, 'admin')
		self.sede = db.session.get(Usuario, 'sede')
		self.rrhh = db.session.get(Usuario, 'rrhh')

	def tearDown(self):
		db.session.remove()
		self.context.pop()

	def test_base_12_20_45_calculation(self):
		result = calculate_hours(
			date(2026, 12, 27), 1,
			'12:00', '20:45',
			'12:12', '21:30',
			'16:00', '16:45',
		)
		self.assertEqual(result['presencia'], 558)
		self.assertEqual(result['efectivas'], 513)
		self.assertEqual(result['programadas'], 480)
		self.assertEqual(result['tardanza'], 12)
		self.assertEqual(result['exceso']['total'], 45)
		self.assertEqual(result['saldo'], 33)

	def test_cross_midnight_is_assigned_to_start_day(self):
		result = calculate_hours(
			date(2026, 12, 27), 1,
			'22:00', '06:00',
			'22:10', '06:20',
		)
		self.assertEqual(result['presencia'], 490)
		self.assertEqual(result['nocturnas'], 470)
		self.assertEqual(result['exceso']['total'], 20)

	def test_double_shift_and_support_keep_separate_sede_tramos(self):
		ficha = FichaTrabajador(dni='12345678', nombres='Ana', apellidos='Prueba',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.flush()
		db.session.add_all([
			MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, id_sede_destino=1,
			                    id_tramo=1, es_doblete=True, fecha=date(2026, 12, 27),
			                    tipo='entrada', marca_timestamp=datetime(2026, 12, 27, 8),
			                    origen='manual', creado_por='sede'),
			MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, id_sede_destino=2,
			                    id_tramo=2, es_doblete=True, es_apoyo=True, fecha=date(2026, 12, 27),
			                    tipo='entrada', marca_timestamp=datetime(2026, 12, 27, 16),
			                    origen='manual', creado_por='sede'),
		])
		db.session.commit()
		rows = MarcacionAsistencia.query.filter_by(id_ficha=ficha.id_ficha).all()
		self.assertEqual([row.id_tramo for row in rows], [1, 2])
		self.assertEqual(rows[1].id_sede_destino, 2)
		self.assertTrue(rows[1].es_apoyo)

	def test_duplicate_and_incomplete_alerts(self):
		ficha = FichaTrabajador(dni='87654321', nombres='Luis', apellidos='Prueba',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.flush()
		rows = [
			MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 27),
			                    tipo='entrada', marca_timestamp=datetime(2026, 12, 27, 8),
			                    origen='manual', creado_por='sede'),
			MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1, fecha=date(2026, 12, 27),
			                    tipo='entrada', marca_timestamp=datetime(2026, 12, 27, 8, 5),
			                    origen='manual', creado_por='sede'),
		]
		alerts = attendance_alerts(1, date(2026, 12, 27), ficha, rows)
		codes = {row['code'] for row in alerts}
		self.assertIn('duplicado', codes)
		self.assertIn('incompleta', codes)

	def test_holiday_office_vs_restaurant(self):
		oficina = Area(id_area=10, nombre_area='Oficina')
		restaurante = Area(id_area=11, nombre_area='Restaurante Sede 17')
		db.session.add_all([oficina, restaurante])
		db.session.add(FeriadoLaboral(fecha=date(2026, 7, 28), nombre='Fiestas Patrias',
		                              descanso_aplica=True))
		db.session.commit()
		from asistencia_service import holiday_status
		office = holiday_status(date(2026, 7, 28), 1, oficina.id_area)
		restaurant = holiday_status(date(2026, 7, 28), 1, restaurante.id_area)
		self.assertTrue(office['es_feriado'])
		self.assertTrue(office['descansa'])
		self.assertTrue(restaurant['es_feriado'])
		self.assertTrue(restaurant['laborable'])

	def test_corrected_mark_keeps_original_and_sede_admin_cannot_self_approve(self):
		ficha = FichaTrabajador(dni='99887766', nombres='Ana', apellidos='Registro',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.flush()
		original = MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1,
		                               fecha=date(2026, 12, 27), tipo='entrada',
		                               marca_timestamp=datetime(2026, 12, 27, 8),
		                               origen='manual', creado_por='sede')
		db.session.add(original)
		db.session.flush()
		request = SolicitudCorreccionMarcacion(
			id_marcacion=original.id_marcacion,
			id_sede=1,
			propuesto_por='sede',
			motivo='Captura incorrecta',
			evidencia_nombre='captura.jpg',
			valor_propuesto_json=json.dumps({
				'marca_timestamp': '2026-12-27T08:05:00',
				'tipo': 'entrada',
			}),
		)
		db.session.add(request)
		db.session.commit()
		denied = resolve_correction({
			'id_solicitud': request.id_solicitud,
			'aprobar': True,
			'motivo': 'Aprobación propia',
		}, self.sede)
		self.assertEqual(denied[1] if isinstance(denied, tuple) else 403, 403)
		db.session.refresh(original)
		self.assertEqual(original.marca_timestamp, datetime(2026, 12, 27, 8))
		approved = resolve_correction({
			'id_solicitud': request.id_solicitud,
			'aprobar': True,
			'motivo': 'Revisión RRHH',
		}, self.rrhh)
		status = approved[1] if isinstance(approved, tuple) else 200
		self.assertEqual(status, 200)
		db.session.refresh(original)
		self.assertEqual(original.marca_timestamp, datetime(2026, 12, 27, 8))
		correction = CorreccionMarcacion.query.filter_by(id_marcacion=original.id_marcacion).one()
		self.assertEqual(correction.version, 1)

	def test_medical_attachment_hidden_from_sede_and_visible_to_rrhh(self):
		import tempfile
		ficha = FichaTrabajador(dni='11223344', nombres='Médico', apellidos='Prueba',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.flush()
		fd, private_path = tempfile.mkstemp(suffix='.pdf')
		os.close(fd)
		with open(private_path, 'wb') as handle:
			handle.write(b'%PDF-test')
		incident = IncidenciaLaboral(
			id_ficha=ficha.id_ficha,
			id_sede=1,
			fecha=date(2026, 12, 27),
			tipo='Descanso médico',
			motivo='Reposo',
			responsable='RRHH',
			estado='pendiente',
			es_sensible=True,
			nombre_archivo='diagnostico.pdf',
			ruta_privada=private_path,
			mime='application/pdf',
			tamano_bytes=9,
			creado_por='rrhh',
		)
		db.session.add(incident)
		db.session.commit()
		from asistencia_service import serve_incident, list_incidents
		denied = serve_incident(incident.id_incidencia, self.sede)
		self.assertEqual(denied[1] if isinstance(denied, tuple) else 403, 403)
		sede_list = list_incidents({}, self.sede).get_json()['incidencias'][0]
		self.assertTrue(sede_list['adjunto_oculto'])
		self.assertNotIn('motivo', sede_list)
		rrhh_list = list_incidents({}, self.rrhh).get_json()['incidencias'][0]
		self.assertIn('motivo', rrhh_list)
		with self.app.test_request_context():
			allowed = serve_incident(incident.id_incidencia, self.rrhh)
			self.assertEqual(allowed.mimetype, 'application/pdf')
			allowed.close()
		os.unlink(private_path)

	def test_confirm_attendance_locks_admin_sede_on_server(self):
		from asistencia_service import confirm_attendance, post_manual, unlock_attendance
		from rrhh_config_service import propose_correction
		ficha = FichaTrabajador(dni='44556677', nombres='Mario', apellidos='Lock',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.flush()
		mark = MarcacionAsistencia(id_ficha=ficha.id_ficha, id_sede=1,
		                           fecha=date(2026, 12, 27), tipo='entrada',
		                           marca_timestamp=datetime(2026, 12, 27, 8),
		                           origen='manual', creado_por='sede')
		db.session.add(mark)
		db.session.commit()

		conf_resp = confirm_attendance({'fecha': '2026-12-27', 'id_sede': 1, 'id_turno': 'MANANA'}, self.sede)
		conf_data = conf_resp.get_json() if not isinstance(conf_resp, tuple) else conf_resp[0].get_json()
		self.assertTrue(conf_data['ok'])
		self.assertTrue(conf_data['confirmacion']['bloqueada'])

		blocked_mark = post_manual({
			'id_ficha': ficha.id_ficha,
			'id_sede': 1,
			'id_turno': 'MANANA',
			'fecha': '2026-12-27',
			'tipo': 'salida',
			'marca_timestamp': '2026-12-27T17:00:00',
		}, self.sede)
		self.assertEqual(blocked_mark[1], 403)
		self.assertEqual(blocked_mark[0].get_json()['error'], 'attendance_confirmed_locked')

		blocked_corr = propose_correction({
			'id_marcacion': mark.id_marcacion,
			'motivo': 'Cambio tardío',
			'valor_propuesto': {'marca_timestamp': '2026-12-27T08:10:00', 'tipo': 'entrada'},
		}, self.sede)
		self.assertEqual(blocked_corr[1], 403)
		self.assertEqual(blocked_corr[0].get_json()['error'], 'attendance_confirmed_locked')

		blocked_unlock = unlock_attendance({
			'fecha': '2026-12-27',
			'id_sede': 1,
			'id_turno': 'MANANA',
			'motivo': 'Intento sede',
		}, self.sede)
		self.assertEqual(blocked_unlock[1], 403)
		self.assertEqual(blocked_unlock[0].get_json()['error'], 'forbidden_unlock_role')

	def test_rrhh_can_unlock_and_edit_confirmed_attendance_with_reason(self):
		from asistencia_service import confirm_attendance, post_manual, unlock_attendance
		from database import AuditoriaRRHH
		ficha = FichaTrabajador(dni='55667788', nombres='Carla', apellidos='RRHH',
		                        id_sede=1, id_turno='MANANA')
		db.session.add(ficha)
		db.session.commit()

		confirm_attendance({'fecha': '2026-12-27', 'id_sede': 1, 'id_turno': 'MANANA'}, self.sede)

		no_reason_edit = post_manual({
			'id_ficha': ficha.id_ficha,
			'id_sede': 1,
			'id_turno': 'MANANA',
			'fecha': '2026-12-27',
			'tipo': 'entrada',
			'marca_timestamp': '2026-12-27T08:05:00',
		}, self.rrhh)
		self.assertEqual(no_reason_edit[1], 400)

		ok_edit = post_manual({
			'id_ficha': ficha.id_ficha,
			'id_sede': 1,
			'id_turno': 'MANANA',
			'fecha': '2026-12-27',
			'tipo': 'entrada',
			'marca_timestamp': '2026-12-27T08:05:00',
			'motivo': 'Ajuste autorizado RR. HH.',
		}, self.rrhh)
		self.assertEqual(ok_edit.status_code, 200)
		self.assertTrue(AuditoriaRRHH.query.filter_by(accion='editar_asistencia_confirmada').first())

		no_reason_unlock = unlock_attendance({
			'fecha': '2026-12-27',
			'id_sede': 1,
			'id_turno': 'MANANA',
		}, self.rrhh)
		self.assertEqual(no_reason_unlock[1], 400)

		ok_unlock = unlock_attendance({
			'fecha': '2026-12-27',
			'id_sede': 1,
			'id_turno': 'MANANA',
			'motivo': 'Reapertura para regularizar marcación',
		}, self.rrhh)
		self.assertEqual(ok_unlock.status_code, 200)
		self.assertFalse(ok_unlock.get_json()['confirmacion']['bloqueada'])
		self.assertTrue(AuditoriaRRHH.query.filter_by(accion='desbloquear_asistencia').first())

		sede_after_unlock = post_manual({
			'id_ficha': ficha.id_ficha,
			'id_sede': 1,
			'id_turno': 'MANANA',
			'fecha': '2026-12-27',
			'tipo': 'salida',
			'marca_timestamp': '2026-12-27T17:00:00',
		}, self.sede)
		self.assertEqual(sede_after_unlock.status_code, 200)


if __name__ == '__main__':
	unittest.main()
