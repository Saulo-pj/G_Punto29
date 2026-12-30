"""Personal y horarios: rutas extraidas; no importa la instancia de app."""
import os, json, re
from datetime import datetime
from io import BytesIO
from flask import abort, jsonify, request, render_template, redirect, send_from_directory, send_file
from flask_login import current_user, login_required
from openpyxl import Workbook
from openpyxl.styles import Font
from database import db, Rol, Sede, Area, Subarea, AgendaPersistencia, AgendaAuditoria
from user_management import canonical_shifts
from horarios_service import guardar_agenda, leer_agenda, scoped, construir_turnos_catalogo, listar_turnos, guardar_turno_horario, cambiar_estado_turno
from personal_service import profile_personal
NOMBRES_DIAS_AGENDA = {0:'Domingo',1:'Lunes',2:'Martes',3:'Miércoles',4:'Jueves',5:'Viernes',6:'Sábado'}

def register_horarios(app, _allowed_views, _forbidden_redirect):
	@app.cli.command('vincular-personal')
	def vincular_personal():
		from personal_service import backfill_users
		try:
			backfill_users(db.session)
			db.session.commit()
		except Exception:
			db.session.rollback()
			raise

	@app.context_processor
	def personal_context():
		return {"personal_ficha": profile_personal(current_user, db.session) if current_user.is_authenticated else {}}

	@app.route('/horarios')
	@login_required
	def horarios():
		if not current_user.can_view('horarios'):
			return _forbidden_redirect()
		return render_template('horarios/agenda.html', allowed_views=_allowed_views(current_user), agenda_role=current_user.rol_nombre, agenda_sede_id=current_user.id_sede, agenda_turno_id=current_user.id_turno)

	@app.route('/horarios/<path:filename>')
	@login_required
	def horarios_asset(filename):
		if not current_user.can_view('horarios'):
			return _forbidden_redirect()
		return send_from_directory(os.path.join(app.template_folder, 'horarios'), filename)

	@app.route('/api/horarios/catalogos')
	@login_required
	def horarios_catalogos():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from catalog_sync_service import ensure_role_catalog
		persistidos_catalogos = ensure_role_catalog(db.session)
		db.session.commit()
		registro = db.session.get(AgendaPersistencia, 1)
		persistidos = persistidos_catalogos or (json.loads(registro.datos_json) if registro and registro.datos_json else {})
		turnos = construir_turnos_catalogo(persistidos)
		config_sedes = {str(item.get('id')): item for item in persistidos.get('sedes', []) if isinstance(item, dict)}
		from catalog_sync_service import catalog_key
		areas_sql = [{
			'id': area.id_area,
			'nombre': area.nombre_area,
			'nombreNormalizado': area.nombre_normalizado or catalog_key(area.nombre_area),
			'estado': 'activo' if area.activo else 'inactivo',
		} for area in Area.query.order_by(Area.id_area).all()]
		subareas_sql = [{
			'id': subarea.id_subarea,
			'nombre': subarea.nombre_subarea,
			'areaId': subarea.id_area,
			'nombreNormalizado': subarea.nombre_normalizado or catalog_key(subarea.nombre_subarea),
			'tipoSubarea': subarea.tipo_subarea or 'ambos',
			'estado': 'activo' if subarea.activo else 'inactivo',
		} for subarea in Subarea.query.order_by(Subarea.id_subarea).all()]
		asignaciones = persistidos.get('asignacionesCatalogo')
		asignaciones = asignaciones if isinstance(asignaciones, list) else []
		catalogos = {
			'sedes': [{**{'id': sede.id_sede, 'nombre': sede.nombre_sede, 'estado': 'activo'},
			           **{key: value for key, value in config_sedes.get(str(sede.id_sede), {}).items() if key not in {'id', 'nombre', 'estado'}}}
			          for sede in Sede.query.order_by(Sede.id_sede).all()],
			'turnos': turnos,
			'areas': areas_sql,
			'subareas': subareas_sql,
			'cargos': persistidos.get('cargos', []),
			'asignacionesCatalogo': asignaciones,
		}
		return jsonify(catalogos)

	@app.route('/api/horarios/turnos', methods=['GET', 'POST'])
	@login_required
	def horarios_turnos():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		if request.method == 'GET':
			return listar_turnos(current_user)
		payload = request.get_json(silent=True)
		return guardar_turno_horario(payload, current_user)

	@app.route('/api/horarios/turnos/<int:turno_id>', methods=['PUT'])
	@login_required
	def horarios_turno_update(turno_id):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		payload = request.get_json(silent=True)
		return guardar_turno_horario(payload, current_user, turno_id)

	@app.route('/api/horarios/turnos/<int:turno_id>/estado', methods=['POST'])
	@login_required
	def horarios_turno_estado(turno_id):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		payload = request.get_json(silent=True)
		return cambiar_estado_turno(turno_id, payload, current_user)

	@app.route('/api/horarios/auditoria', methods=['POST'])
	@login_required
	def horarios_auditoria():
		if not current_user.can_write('horarios', 'insert'):
			return jsonify({'error': 'forbidden'}), 403
		payload = request.get_json(silent=True) or {}
		db.session.add(AgendaAuditoria(id_usuario=current_user.id_usuario, accion=str(payload.get('accion', 'cambio'))[:40], entidad=str(payload.get('entidad', 'agenda'))[:40], detalle_json=json.dumps(payload, ensure_ascii=True, default=str)))
		db.session.commit()
		return jsonify({'ok': True})

	@app.route('/api/horarios/datos', methods=['GET', 'PUT'])
	@login_required
	def horarios_datos():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		if request.method == 'GET':
			return leer_agenda(current_user)
		if not current_user.can_write('horarios', 'update'):
			return jsonify(error='forbidden'), 403
		payload = request.get_json(silent=True)
		if isinstance(payload, dict):
			import logging
			logging.getLogger(__name__).info(
				'HORARIOS_PUT: revision=%r patch_keys=%s',
				payload.get('revision'),
				sorted(payload.get('patch', {}).keys()) if isinstance(payload.get('patch'), dict) else type(payload.get('patch')).__name__,
			)
		return guardar_agenda(payload, current_user)

	@app.route('/api/roles-cargos', methods=['GET', 'POST'])
	@login_required
	def roles_cargos_api():
		if not (current_user.rol_nombre in {'admin_general', 'rrhh'} or current_user.can_view('horarios') or current_user.can_view('ajustes')):
			return jsonify(error='forbidden', message='No tienes permiso para acceder a Roles y Cargos.'), 403
		from catalog_sync_service import (
			ensure_role_catalog, serialize_role_cargo, save_role_cargo,
			RoleCargoConflictError, ROLE_MODULES, catalog_key,
		)
		if request.method == 'GET':
			ensure_role_catalog(db.session)
			db.session.commit()
			items = [serialize_role_cargo(role, db.session) for role in Rol.query.order_by(Rol.id_rol).all()]
			areas = [{
				'id': a.id_area,
				'nombre': a.nombre_area,
				'nombreNormalizado': a.nombre_normalizado or catalog_key(a.nombre_area),
				'estado': 'activo' if a.activo else 'inactivo',
			} for a in Area.query.order_by(Area.id_area).all()]
			subareas = [{
				'id': s.id_subarea,
				'nombre': s.nombre_subarea,
				'areaId': s.id_area,
				'nombreNormalizado': s.nombre_normalizado or catalog_key(s.nombre_subarea),
				'estado': 'activo' if s.activo else 'inactivo',
			} for s in Subarea.query.order_by(Subarea.id_subarea).all()]
			return jsonify(
				ok=True,
				items=items,
				areas=areas,
				subareas=subareas,
				modules=list(ROLE_MODULES),
				canManage=current_user.rol_nombre in {'admin_general', 'rrhh'},
				canEditPermisos=current_user.rol_nombre == 'admin_general',
			)
		if current_user.rol_nombre not in {'admin_general', 'rrhh'}:
			return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden crear Roles / Cargos.'), 403
		payload = request.get_json(silent=True) or {}
		try:
			role = save_role_cargo(db.session, payload, role_id=None, can_edit_permissions=(current_user.rol_nombre == 'admin_general'))
			db.session.add(AgendaAuditoria(
				id_usuario=current_user.id_usuario, accion='crear', entidad='rol_cargo',
				detalle_json=json.dumps(serialize_role_cargo(role, db.session), ensure_ascii=False),
			))
			db.session.commit()
			return jsonify(ok=True, item=serialize_role_cargo(role, db.session)), 201
		except RoleCargoConflictError as exc:
			db.session.rollback()
			return jsonify(ok=False, error='duplicate', message=str(exc)), 409
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, error='invalid', message=str(exc)), 400

	@app.route('/api/roles-cargos/<int:role_id>', methods=['PUT'])
	@login_required
	def roles_cargos_update_api(role_id):
		if current_user.rol_nombre not in {'admin_general', 'rrhh'}:
			return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden editar Roles / Cargos.'), 403
		from catalog_sync_service import save_role_cargo, serialize_role_cargo, RoleCargoConflictError
		payload = request.get_json(silent=True) or {}
		try:
			role = save_role_cargo(db.session, payload, role_id=role_id, can_edit_permissions=(current_user.rol_nombre == 'admin_general'))
			db.session.add(AgendaAuditoria(
				id_usuario=current_user.id_usuario, accion='actualizar', entidad='rol_cargo',
				detalle_json=json.dumps(serialize_role_cargo(role, db.session), ensure_ascii=False),
			))
			db.session.commit()
			return jsonify(ok=True, item=serialize_role_cargo(role, db.session)), 200
		except RoleCargoConflictError as exc:
			db.session.rollback()
			return jsonify(ok=False, error='duplicate', message=str(exc)), 409
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, error='invalid', message=str(exc)), 400

	@app.route('/api/roles-cargos/<int:role_id>/estado', methods=['POST'])
	@login_required
	def roles_cargos_estado_api(role_id):
		if current_user.rol_nombre not in {'admin_general', 'rrhh'}:
			return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden cambiar el estado.'), 403
		from catalog_sync_service import set_role_cargo_estado, serialize_role_cargo
		payload = request.get_json(silent=True) or {}
		activo = bool(payload.get('activo')) if isinstance(payload.get('activo'), bool) else str(payload.get('estado', 'inactivo')).lower() != 'inactivo'
		try:
			role = set_role_cargo_estado(db.session, role_id, activo)
			db.session.add(AgendaAuditoria(
				id_usuario=current_user.id_usuario, accion='estado', entidad='rol_cargo',
				detalle_json=json.dumps({'id_rol': role.id_rol, 'nombre': role.nombre_mostrar, 'activo': role.activo}, ensure_ascii=False),
			))
			db.session.commit()
			return jsonify(ok=True, item=serialize_role_cargo(role, db.session)), 200
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, error='invalid', message=str(exc)), 400

	@app.route('/api/rrhh/parametros', methods=['GET', 'PUT'])
	@login_required
	def rrhh_parametros():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import get_parametros, put_parametros
		if request.method == 'GET':
			return get_parametros(current_user)
		return put_parametros(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/rrhh/fichas', methods=['GET', 'POST'])
	@login_required
	def rrhh_fichas():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import list_or_create_ficha
		payload = request.get_json(silent=True) if request.method == 'POST' else None
		return list_or_create_ficha(payload, current_user)

	@app.route('/api/rrhh/fichas/<int:id_ficha>', methods=['PUT'])
	@login_required
	def rrhh_editar_ficha(id_ficha):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import update_ficha
		return update_ficha(id_ficha, request.get_json(silent=True) or {}, current_user)

	@app.route('/api/rrhh/marcaciones', methods=['POST'])
	@login_required
	def rrhh_marcacion_manual():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import post_marcacion_manual
		return post_marcacion_manual(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/rrhh/correcciones', methods=['POST'])
	@login_required
	def rrhh_correccion():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import propose_correction
		return propose_correction(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/rrhh/correcciones/<int:id_solicitud>/resolver', methods=['POST'])
	@login_required
	def rrhh_resolver_correccion(id_solicitud):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import resolve_correction
		payload = request.get_json(silent=True) or {}
		payload['id_solicitud'] = id_solicitud
		return resolve_correction(payload, current_user)

	@app.route('/api/rrhh/feriados', methods=['GET', 'POST'])
	@login_required
	def rrhh_feriados():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import ensure_peru_holidays, feriados_json, put_feriado
		if request.method == 'GET':
			ensure_peru_holidays(db.session)
			db.session.commit()
			return feriados_json(current_user)
		return put_feriado(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/rrhh/documentos', methods=['GET', 'POST'])
	@login_required
	def rrhh_documentos():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import list_documents, upload_document
		if request.method == 'GET':
			id_ficha = request.args.get('id_ficha', type=int)
			return list_documents(current_user, id_ficha)
		private_root = os.path.join(app.instance_path, 'rrhh_private')
		return upload_document(request.files.get('archivo'), request.form.to_dict(), current_user, private_root)

	@app.route('/api/rrhh/documentos/<int:id_documento>')
	@login_required
	def rrhh_documento_servir(id_documento):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from rrhh_config_service import serve_document
		return serve_document(id_documento, current_user)

	@app.route('/api/horarios/programaciones', methods=['GET', 'POST'])
	@login_required
	def horarios_programaciones():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from programacion_service import list_or_save
		payload = request.get_json(silent=True) if request.method == 'POST' else None
		if payload:
			from horarios_service import guard_sql_planning
			blocked = guard_sql_planning(payload, current_user)
			if blocked:
				return blocked
		return list_or_save(payload, current_user)

	@app.route('/api/horarios/dashboard')
	@login_required
	def horarios_dashboard():
		if not current_user.can_view('horarios'):
			return jsonify(error='forbidden'), 403
		from horarios_service import dashboard_summary
		return jsonify(dashboard_summary(current_user))

	@app.route('/api/horarios/agenda-contexto')
	@login_required
	def horarios_agenda_contexto():
		if not current_user.can_view('horarios'):
			return jsonify(error='forbidden'), 403
		from horarios_service import agenda_context
		try:
			return agenda_context(request.args.get('desde', ''), request.args.get('hasta', ''), current_user)
		except (ValueError, TypeError):
			return jsonify(error='invalid_dates'), 400

	@app.route('/api/horarios/agenda-dia', methods=['PUT'])
	@login_required
	def horarios_agenda_dia():
		if not current_user.can_write('horarios', 'update'):
			return jsonify(error='forbidden'), 403
		from horarios_service import save_planning_day
		return save_planning_day(request.get_json(silent=True), current_user)

	@app.route('/api/horarios/fechas-especiales', methods=['GET', 'PUT'])
	@login_required
	def horarios_fechas_especiales():
		if not current_user.can_view('horarios'):
			return jsonify(error='forbidden'), 403
		from horarios_service import get_special_dates, save_special_dates_batch
		if request.method == 'GET':
			return get_special_dates(current_user)
		return save_special_dates_batch(request.get_json(silent=True), current_user)

	@app.route('/api/horarios/programaciones/<int:id_programacion>/<action>', methods=['POST'])
	@login_required
	def horarios_programacion_estado(id_programacion, action):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		if action not in {'revisar', 'publicar', 'cerrar', 'confirmar'}:
			return jsonify(error='invalid_action'), 400
		payload = request.get_json(silent=True) or {}
		payload['id_programacion'] = id_programacion
		if action == 'confirmar':
			from programacion_service import confirm_read
			return confirm_read(payload, current_user)
		from programacion_service import change_state
		return change_state(payload, current_user, {'revisar': 'review', 'publicar': 'publish', 'cerrar': 'close'}[action])

	@app.route('/api/horarios/excepciones', methods=['POST'])
	@login_required
	def horarios_excepcion_programacion():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from programacion_service import propose_exception
		return propose_exception(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/excepciones/<int:id_excepcion>/resolver', methods=['POST'])
	@login_required
	def horarios_resolver_excepcion(id_excepcion):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		payload = request.get_json(silent=True) or {}
		payload['id_excepcion'] = id_excepcion
		from programacion_service import resolve_exception
		return resolve_exception(payload, current_user)

	@app.route('/api/asistencia/marcaciones', methods=['GET', 'POST'])
	@login_required
	def asistencia_marcaciones():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import post_manual, list_attendance
		if request.method == 'GET':
			payload = {
				'fecha': request.args.get('fecha'),
				'id_sede': request.args.get('id_sede', type=int),
				'id_turno': request.args.get('id_turno'),
			}
			return list_attendance(payload, current_user)
		return post_manual(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/asistencia/confirmaciones')
	@login_required
	def asistencia_confirmaciones():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import list_confirmations
		return list_confirmations({
			'fecha': request.args.get('fecha'),
			'id_sede': request.args.get('id_sede', type=int),
			'id_turno': request.args.get('id_turno'),
		}, current_user)

	@app.route('/api/asistencia/exportar')
	@login_required
	def asistencia_exportar():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from horarios_service import export_attendance_workbook
		return export_attendance_workbook({
			'fecha': request.args.get('fecha'),
			'id_sede': request.args.get('id_sede', type=int),
			'id_turno': request.args.get('id_turno'),
		}, current_user)

	@app.route('/api/asistencia/confirmar', methods=['POST'])
	@login_required
	def asistencia_confirmar():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import confirm_attendance
		return confirm_attendance(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/asistencia/desbloquear', methods=['POST'])
	@login_required
	def asistencia_desbloquear():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import unlock_attendance
		return unlock_attendance(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/asistencia/calculo')
	@login_required
	def asistencia_calculo():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import calculate_hours
		try:
			fecha = request.args.get('fecha') or datetime.utcnow().date().isoformat()
			result = calculate_hours(
				fecha,
				int(request.args.get('id_sede') or current_user.id_sede),
				request.args.get('entrada_programada', '12:00'),
				request.args.get('salida_programada', '20:45'),
				request.args.get('entrada_real'),
				request.args.get('salida_real'),
				request.args.get('refrigerio_salida'),
				request.args.get('refrigerio_retorno'),
				request.args.get('sobretiempo_estado'),
				int(request.args.get('refrigerio')) if request.args.get('refrigerio') is not None else None,
			)
			return jsonify(calculo=result)
		except (TypeError, ValueError):
			return jsonify(error='invalid_payload'), 400

	@app.route('/api/asistencia/incidencias', methods=['GET', 'POST'])
	@login_required
	def asistencia_incidencias():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import create_incident, list_incidents
		if request.method == 'GET':
			return list_incidents({}, current_user)
		private_root = os.path.join(app.instance_path, 'rrhh_private', 'incidencias')
		return create_incident(request.form.to_dict(), request.files.get('archivo'), current_user, private_root)

	@app.route('/api/asistencia/incidencias/<int:id_incidencia>/adjunto')
	@login_required
	def asistencia_incidencia_adjunto(id_incidencia):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from asistencia_service import serve_incident
		return serve_incident(id_incidencia, current_user)

	@app.route('/api/horarios/solicitudes', methods=['GET', 'POST'])
	@login_required
	def horarios_solicitudes():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from solicitudes_service import list_requests, create_request
		if request.method == 'GET':
			payload = {'tipo': request.args.get('tipo'), 'estado': request.args.get('estado')}
			return list_requests(payload, current_user)
		return create_request(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/solicitudes/<int:id_solicitud>/enviar', methods=['POST'])
	@login_required
	def horarios_enviar_solicitud(id_solicitud):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from solicitudes_service import send_request
		payload = request.get_json(silent=True) or {}
		payload['id_solicitud'] = id_solicitud
		return send_request(payload, current_user)

	@app.route('/api/horarios/solicitudes/<int:id_solicitud>/resolver', methods=['POST'])
	@login_required
	def horarios_resolver_solicitud(id_solicitud):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from database import SolicitudLaboral
		payload = request.get_json(silent=True) or {}
		payload['id_solicitud'] = id_solicitud
		transfer = db.session.get(SolicitudLaboral, id_solicitud)
		if transfer and transfer.tipo == 'traslado':
			from personal_service import resolve_transfer_request
			return resolve_transfer_request(id_solicitud, payload, current_user)
		from solicitudes_service import resolve_request
		return resolve_request(payload, current_user)

	@app.route('/api/horarios/vacaciones/preview', methods=['POST'])
	@login_required
	def horarios_vacaciones_preview():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from solicitudes_service import vacation_preview
		return vacation_preview(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/cobertura/buscar', methods=['POST'])
	@login_required
	def horarios_buscar_cobertura():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import search_coverage
		return search_coverage(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/cobertura/reservar', methods=['POST'])
	@login_required
	def horarios_reservar_cobertura():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import reserve_candidate
		return reserve_candidate(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/apoyos/validar', methods=['POST'])
	@login_required
	def horarios_validar_apoyo():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import validate_support
		return validate_support(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/intercambios', methods=['POST'])
	@login_required
	def horarios_intercambios():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import create_exchange
		return create_exchange(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/intercambios/<int:id_solicitud>/aceptar', methods=['POST'])
	@login_required
	def horarios_aceptar_intercambio(id_solicitud):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import accept_exchange
		payload = request.get_json(silent=True) or {}
		payload['id_solicitud'] = id_solicitud
		return accept_exchange(payload, current_user)

	@app.route('/api/horarios/intercambios/<int:id_solicitud>/resolver', methods=['POST'])
	@login_required
	def horarios_resolver_intercambio(id_solicitud):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from cobertura_service import resolve_exchange
		payload = request.get_json(silent=True) or {}
		payload['id_solicitud'] = id_solicitud
		return resolve_exchange(payload, current_user)

	@app.route('/api/horarios/cierres', methods=['GET', 'POST'])
	@login_required
	def horarios_cierres():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from reportes_cierre_service import create_or_list
		payload = request.get_json(silent=True) if request.method == 'POST' else None
		return create_or_list(payload, current_user)

	@app.route('/api/horarios/cierres/<int:id_periodo>/enviar', methods=['POST'])
	@login_required
	def horarios_enviar_cierre(id_periodo):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from reportes_cierre_service import send_period
		payload = request.get_json(silent=True) or {}
		payload['id_periodo'] = id_periodo
		return send_period(payload, current_user)

	@app.route('/api/horarios/cierres/<int:id_periodo>/cerrar', methods=['POST'])
	@login_required
	def horarios_cerrar_periodo(id_periodo):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from reportes_cierre_service import close_period
		payload = request.get_json(silent=True) or {}
		payload['id_periodo'] = id_periodo
		return close_period(payload, current_user)

	@app.route('/api/horarios/cierres/<int:id_periodo>/reabrir', methods=['POST'])
	@login_required
	def horarios_reabrir_periodo(id_periodo):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from reportes_cierre_service import reopen_period
		payload = request.get_json(silent=True) or {}
		payload['id_periodo'] = id_periodo
		return reopen_period(payload, current_user)

	@app.route('/api/horarios/cierres/<int:id_periodo>/conformidad', methods=['POST'])
	@login_required
	def horarios_conformidad_periodo(id_periodo):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from reportes_cierre_service import conformidad
		payload = request.get_json(silent=True) or {}
		payload['id_periodo'] = id_periodo
		return conformidad(payload, current_user)

	@app.route('/api/horarios/reportes/<formato>')
	@login_required
	def horarios_exportar_reporte(formato):
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		if formato not in {'xlsx', 'pdf', 'csv', 'xlsx_planilla'}:
			return jsonify(error='invalid_format'), 400
		payload = {
			'id_periodo': request.args.get('id_periodo', type=int),
			'sede': request.args.get('sede', type=int),
			'area': request.args.get('area', type=int),
			'puesto': request.args.get('puesto', type=int),
		}
		if formato in {'xlsx', 'xlsx_planilla'}:
			from horarios_service import export_tareo_report
			return export_tareo_report(payload, current_user)
		from reportes_cierre_service import export_report
		return export_report(payload, current_user, formato)

	@app.route('/api/horarios/exportar-confidenciales')
	@login_required
	def horarios_exportar_confidenciales():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import export_confidential_workers
		return export_confidential_workers(current_user)

	@app.route('/api/horarios/importar-confidenciales', methods=['POST'])
	@login_required
	def horarios_importar_confidenciales():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import import_confidential_workers
		return import_confidential_workers(request.files.get('archivo'), request.form.get('revision'), current_user)

	@app.route('/api/horarios/molde-confidenciales')
	@login_required
	def horarios_molde_confidenciales():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import export_confidential_template
		return export_confidential_template(current_user)

	@app.route('/api/horarios/exportar-trabajadores')
	@login_required
	def horarios_exportar_trabajadores():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import ESSENTIAL_EXCEL_ROLES, ESSENTIAL_WORKER_COLUMNS, SENSITIVE_ROLES, format_worker_workbook
		if current_user.rol_nombre not in ESSENTIAL_EXCEL_ROLES:
			return jsonify({'error': 'forbidden', 'message': 'No tienes permiso para exportar trabajadores.'}), 403
		registro = db.session.get(AgendaPersistencia, 1)
		datos = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		trabajadores = scoped(datos, current_user).get('trabajadores', [])
		if current_user.rol_nombre not in SENSITIVE_ROLES:
			trabajadores = [w for w in trabajadores if str(w.get('sedeId')) == str(current_user.id_sede)]
		workbook = Workbook()
		worksheet = workbook.active
		worksheet.title = 'Trabajadores'
		worksheet.append(ESSENTIAL_WORKER_COLUMNS)
		areas = {str(item.get('id')): item.get('nombre', '') for item in datos.get('areas', [])}
		subareas = {str(item.get('id')): item.get('nombre', '') for item in datos.get('subareas', [])}
		cargos = {str(item.get('id')): item.get('nombre', '') for item in datos.get('cargos', [])}
		sedes = {str(item.get('id')): item.get('nombre', '') for item in datos.get('sedes', [])}
		turnos = {str(item.get('id')): item.get('nombre', '') for item in datos.get('turnos', [])}
		for trabajador in trabajadores:
			descanso_raw = trabajador.get('diaDescanso')
			descanso_txt = NOMBRES_DIAS_AGENDA.get(int(descanso_raw), '') if descanso_raw is not None and str(descanso_raw).isdigit() else ''
			cargo_principal = next((cargos.get(str(cid), '') for cid in (trabajador.get('cargos') or []) if cargos.get(str(cid))), '')
			otros_cargos = ';'.join(cargos.get(str(value), '') for value in trabajador.get('otrosCargos', []) if cargos.get(str(value)))
			jornada = trabajador.get('jornadaSemanalHoras')
			fila = [
				trabajador.get('nombre', '') or '', trabajador.get('apellido', '') or '', trabajador.get('dni', '') or '',
				trabajador.get('telefono', '') or '', trabajador.get('fechaNacimiento', '') or '', trabajador.get('fechaIngreso', '') or '',
				sedes.get(str(trabajador.get('sedeId')), ''), turnos.get(str(trabajador.get('turnoId')), ''), descanso_txt,
				areas.get(str(trabajador.get('areaId')), ''), subareas.get(str(trabajador.get('subareaId')), ''), cargo_principal,
				trabajador.get('estado', 'activo') or 'activo', '' if jornada is None else jornada, otros_cargos,
			]
			worksheet.append([("'" + v) if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for v in fila])
		buffer = BytesIO()
		format_worker_workbook(workbook)
		workbook.save(buffer)
		buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name=f'trabajadores_{datetime.utcnow().strftime("%Y%m%d")}.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/api/horarios/molde-trabajadores')
	@login_required
	def horarios_molde_trabajadores():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import ESSENTIAL_EXCEL_ROLES, ESSENTIAL_WORKER_COLUMNS, SENSITIVE_ROLES, format_worker_workbook
		if current_user.rol_nombre not in ESSENTIAL_EXCEL_ROLES:
			return jsonify({'error': 'forbidden', 'message': 'No tienes permiso para descargar el molde de trabajadores.'}), 403
		workbook = Workbook()
		worksheet = workbook.active
		worksheet.title = 'Trabajadores'
		worksheet.append(ESSENTIAL_WORKER_COLUMNS)
		for cell in worksheet[1]:
			cell.font = Font(bold=True)
		worksheet.freeze_panes = 'A2'
		sedes_catalogo = Sede.query.order_by(Sede.nombre_sede).all()
		if current_user.rol_nombre not in SENSITIVE_ROLES:
			sedes_catalogo = [sede for sede in sedes_catalogo if str(sede.id_sede) == str(current_user.id_sede)]
		catalog_sheet = workbook.create_sheet('Catalogos')
		catalog_sheet.append(['Campo', 'Valores validos'])
		catalog_sheet.append(['Sede', ' | '.join(sede.nombre_sede for sede in sedes_catalogo)])
		catalog_sheet.append(['Turno', ' | '.join(turno.nombre_turno for turno in canonical_shifts() if turno.id_turno != 'NA')])
		catalog_sheet.append(['Area', ' | '.join(area.nombre_area for area in Area.query.order_by(Area.nombre_area).all())])
		catalog_sheet.append(['Subarea / Puesto', ' | '.join(sub.nombre_subarea for sub in Subarea.query.order_by(Subarea.nombre_subarea).all())])
		catalog_sheet.append(['Cargo principal / Otros cargos', 'Usa los cargos configurados en la Agenda'])
		catalog_sheet.append(['Dia descanso', ' | '.join(NOMBRES_DIAS_AGENDA.values())])
		catalog_sheet.append(['Jornada semanal', 'Numero de horas entre 1 y 168'])
		catalog_sheet.append(['Estado', 'Activo | Cesado | Vacaciones | Inactivo'])
		for cell in catalog_sheet[1]:
			cell.font = Font(bold=True)
		buffer = BytesIO()
		for sheet in workbook:
			for row_cells in sheet:
				for cell in row_cells:
					if isinstance(cell.value, str) and cell.value.lstrip().startswith(('=', '+', '-', '@')):
						cell.value = "'" + cell.value
		format_worker_workbook(workbook)
		workbook.save(buffer)
		buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name='molde_trabajadores.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/api/horarios/importar-trabajadores', methods=['POST'])
	@login_required
	def horarios_importar_trabajadores():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		from personal_service import ESSENTIAL_EXCEL_ROLES, import_workers_upsert
		if current_user.rol_nombre not in ESSENTIAL_EXCEL_ROLES:
			return jsonify({'error': 'Solo Administración General, RR. HH. o Administrador de Sede puede importar trabajadores.'}), 403
		return import_workers_upsert(request.files.get('archivo'), request.form.get('revision'), current_user, NOMBRES_DIAS_AGENDA)

	@app.route('/api/horarios/trabajadores')
	@login_required
	def horarios_trabajadores():
		if not any(current_user.can_view(m) for m in ('horarios', 'incidencias', 'mermas')):
			return jsonify({'error': 'forbidden'}), 403
		registro = db.session.get(AgendaPersistencia, 1)
		payload = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		workers = scoped(payload, current_user).get('trabajadores', [])
		return jsonify([{'id': item.get('id'), 'nombre': f"{item.get('nombre', '')} {item.get('apellido', '')}".strip(), 'dni': item.get('dni', '')} for item in workers])

	@app.route('/api/horarios/trabajadores/<int:worker_id>', methods=['DELETE'])
	@login_required
	def horarios_eliminar_trabajador(worker_id):
		from personal_service import delete_worker_profile
		payload = request.get_json(silent=True) or {}
		return delete_worker_profile(worker_id, payload.get('revision'), current_user)

	@app.route('/api/horarios/bandeja')
	@login_required
	def horarios_bandeja():
		from horarios_service import unified_requests
		return unified_requests(current_user)

	@app.route('/api/horarios/bandeja/<source>/<int:request_id>/resolver', methods=['POST'])
	@login_required
	def horarios_bandeja_resolver(source, request_id):
		from horarios_service import resolve_unified_request
		return resolve_unified_request(source, request_id, request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/bandeja/<source>/<int:request_id>/ver', methods=['POST'])
	@login_required
	def horarios_bandeja_ver(source, request_id):
		from documentos_service import DocumentoError, marcar_vista
		try:
			documento, ya_vista = marcar_vista(source, request_id, current_user)
			return jsonify(ok=True, documento=documento, ya_vista=ya_vista)
		except DocumentoError as error:
			return jsonify(error=error.error, message=error.message), error.status

	@app.route('/api/horarios/trabajadores/<int:worker_id>/perfil')
	@login_required
	def horarios_perfil(worker_id):
		from personal_service import worker_profile
		return worker_profile(worker_id, current_user)

	@app.route('/api/horarios/trabajadores/<int:worker_id>/confidenciales', methods=['GET', 'PUT'])
	@login_required
	def horarios_confidenciales(worker_id):
		from personal_service import worker_profile
		return worker_profile(worker_id, current_user, confidential=True,
		                      payload=(request.get_json(silent=True) or {}) if request.method == 'PUT' else None)

	@app.route('/api/horarios/trabajadores/<int:worker_id>/asignacion', methods=['PUT'])
	@login_required
	def horarios_asignacion(worker_id):
		from personal_service import save_worker_assignment
		return save_worker_assignment(worker_id, request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/trabajadores/<int:worker_id>/traslado', methods=['POST'])
	@login_required
	def horarios_solicitar_traslado(worker_id):
		from personal_service import request_worker_transfer
		return request_worker_transfer(worker_id, request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/trabajadores/<int:worker_id>/calendario')
	@login_required
	def horarios_calendario_personal(worker_id):
		from personal_service import worker_calendar
		return worker_calendar(worker_id, request.args, current_user)

	@app.route('/api/horarios/trabajadores/<int:worker_id>/foto-real', methods=['POST'])
	@login_required
	def horarios_trabajador_foto_real(worker_id):
		from personal_service import save_worker_real_photo
		return save_worker_real_photo(worker_id, request.files.get('archivo'), request.form.get('revision'), current_user)

	@app.route('/api/horarios/cubrir-falta')
	@login_required
	def horarios_cubrir_falta():
		from personal_service import cubrir_falta_candidates
		return cubrir_falta_candidates(request.args, current_user)

	@app.route('/api/horarios/cubrir-falta/solicitar', methods=['POST'])
	@login_required
	def horarios_cubrir_falta_solicitar():
		from personal_service import request_support_from_candidate
		return request_support_from_candidate(request.get_json(silent=True) or {}, current_user)

	@app.route('/api/horarios/mi-cuenta')
	@login_required
	def horarios_mi_cuenta():
		from personal_service import mi_cuenta
		return mi_cuenta(current_user)

	@app.route('/api/horarios/mi-cuenta/calendario')
	@login_required
	def horarios_mi_cuenta_calendario():
		from personal_service import mi_cuenta_calendar
		return mi_cuenta_calendar(current_user, request.args)

	@app.route('/api/horarios/mi-cuenta/avatar', methods=['POST'])
	@login_required
	def horarios_mi_cuenta_avatar():
		from personal_service import update_user_avatar
		return update_user_avatar(request.files.get('archivo') or request.files.get('foto'), current_user)

	@app.route('/api/horarios/mi-cuenta/password', methods=['POST'])
	@login_required
	def horarios_mi_cuenta_password():
		from personal_service import change_user_password
		return change_user_password(request.get_json(silent=True) or {}, current_user)

	@app.route('/mi-cuenta')
	@login_required
	def mi_cuenta_page():
		return redirect('/perfil')

	@app.route('/mi-cuenta/assets/<path:filename>')
	@login_required
	def mi_cuenta_asset(filename):
		if filename not in ('css/mi-cuenta.css', 'js/mi-cuenta.js'):
			abort(404)
		return send_from_directory(os.path.join(app.template_folder, 'horarios'), filename)

	@app.route('/horarios-media/trabajador/<filename>')
	@login_required
	def horarios_worker_photo(filename):
		if not re.fullmatch(r'[0-9a-f]{32}\.(?:jpg|jpeg|png|webp)', filename):
			abort(404)
		directory = os.path.join(app.instance_path, 'worker-photos')
		if not os.path.isfile(os.path.join(directory, filename)):
			abort(404)
		mime_type = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}[os.path.splitext(filename)[1].lower()]
		response = send_from_directory(directory, filename, mimetype=mime_type)
		response.headers['Cache-Control'] = 'private, max-age=86400'
		response.headers['X-Content-Type-Options'] = 'nosniff'
		return response
