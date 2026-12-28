import json
from datetime import date, datetime, timedelta

from flask import jsonify
from sqlalchemy import select

from database import (
	db,
	FichaTrabajador,
	HistorialSolicitudLaboral,
	HorarioPlanificado,
	NotificacionSolicitud,
	ParametrosLaboralesSede,
	ReservaCobertura,
	SaldoVacacional,
	SolicitudLaboral,
)


GENERAL_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}
VACATION_STATES = {'Borrador', 'Enviada', 'Observada', 'Aprobada', 'Rechazada', 'Anulada', 'En goce', 'Gozada'}


def is_general(user):
	return user.rol_nombre in GENERAL_ROLES


def assert_site(user, id_sede):
	if is_general(user):
		return None
	if user.rol_nombre != 'admin_sala':
		return jsonify(error='forbidden_role'), 403
	if int(id_sede) != int(user.id_sede or 0):
		return jsonify(error='forbidden_scope'), 403
	return None


def audit(user, accion, entidad, entidad_id, anterior=None, nuevo=None, motivo=None):
	from rrhh_config_service import audit as rrhh_audit
	rrhh_audit(db.session, user, accion, entidad, entidad_id, anterior, nuevo, motivo)


def vacation_entitlement(ficha, fecha):
	param = db.session.scalar(
		select(ParametrosLaboralesSede)
		.where(ParametrosLaboralesSede.id_sede == ficha.id_sede,
		       ParametrosLaboralesSede.vigente_desde <= fecha)
		.order_by(ParametrosLaboralesSede.vigente_desde.desc())
		.limit(1)
	)
	return 30 if not param or param.regimen_laboral == 'General' else 15


def vacation_balance(ficha, fecha):
	year = fecha.year
	row = db.session.scalar(select(SaldoVacacional).where(
		SaldoVacacional.id_ficha == ficha.id_ficha,
		SaldoVacacional.anio == year,
	))
	entitlement = vacation_entitlement(ficha, fecha)
	if row is None:
		row = SaldoVacacional(
			id_ficha=ficha.id_ficha,
			anio=year,
			dias_disponibles=entitlement,
		)
		db.session.add(row)
		db.session.flush()
	return row


def add_history(request, user, previous, new_state, motive=None):
	db.session.add(HistorialSolicitudLaboral(
		id_solicitud=request.id_solicitud,
		id_usuario=user.id_usuario,
		estado_anterior=previous,
		estado_nuevo=new_state,
		motivo=motive,
	))


def notify(request, destinations=None):
	destinations = destinations or []
	users = set()
	for destination in destinations:
		if destination == 'solicitante':
			user_id = request.solicitado_por
			if user_id:
				users.add((user_id, destination))
		if destination in {'sede_origen', 'sede_destino'}:
			sede_id = request.id_sede_origen if destination == 'sede_origen' else request.id_sede_destino
			if sede_id:
				from database import Usuario
				rows = Usuario.query.filter_by(id_sede=sede_id).all()
				for row in rows:
					if row.rol_nombre in {'admin_sala', 'admin_general'}:
						users.add((row.id_usuario, destination))
		if destination == 'rrhh':
			from database import Usuario
			for row in Usuario.query.all():
				if row.rol_nombre in GENERAL_ROLES:
					users.add((row.id_usuario, destination))
	for user_id, destination in users:
		db.session.add(NotificacionSolicitud(
			id_solicitud=request.id_solicitud,
			id_usuario=user_id,
			destino=destination,
		))


def solicitud_json(request):
	age = datetime.utcnow() - request.creado_en
	urgency = 'verde'
	if request.plazo_respuesta:
		remaining = request.plazo_respuesta - datetime.utcnow()
		if remaining.total_seconds() <= 0:
			urgency = 'rojo'
		elif remaining.total_seconds() <= 86400:
			urgency = 'amarillo'
	return {
		'id_solicitud': request.id_solicitud,
		'tipo': request.tipo,
		'id_ficha_solicitante': request.id_ficha_solicitante,
		'id_ficha_candidato': request.id_ficha_candidato,
		'id_sede_origen': request.id_sede_origen,
		'id_sede_destino': request.id_sede_destino,
		'fecha_inicio': request.fecha_inicio.isoformat(),
		'fecha_fin': request.fecha_fin.isoformat(),
		'hora_entrada': request.hora_entrada,
		'hora_salida': request.hora_salida,
		'estado': request.estado,
		'opinion_sede': request.opinion_sede,
		'motivo': request.motivo,
		'plazo_respuesta': request.plazo_respuesta.isoformat() if request.plazo_respuesta else None,
		'antiguedad_horas': round(age.total_seconds() / 3600, 1),
		'urgencia': urgency,
		'payload': json.loads(request.payload_json),
	}


def list_requests(payload, user):
	query = SolicitudLaboral.query
	if user.rol_nombre == 'admin_sala':
		query = query.filter(
			(SolicitudLaboral.id_sede_origen == user.id_sede)
			| (SolicitudLaboral.id_sede_destino == user.id_sede)
		)
	tipo = payload.get('tipo') if payload else None
	estado = payload.get('estado') if payload else None
	if tipo:
		query = query.filter_by(tipo=tipo)
	if estado == 'Pendientes':
		query = query.filter(SolicitudLaboral.estado.in_({'Enviada', 'Observada'}))
	elif estado:
		query = query.filter_by(estado=estado)
	rows = query.order_by(SolicitudLaboral.creado_en.desc()).all()
	return jsonify(solicitudes=[solicitud_json(row) for row in rows])


def create_request(payload, user):
	required = ('tipo', 'id_ficha_solicitante', 'id_sede_origen', 'fecha_inicio', 'fecha_fin')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload', message='Faltan datos obligatorios'), 400
	if payload['tipo'] not in {'vacaciones', 'apoyo', 'intercambio'}:
		return jsonify(error='invalid_payload', message='Tipo invalido'), 400
	try:
		start = date.fromisoformat(str(payload['fecha_inicio']))
		end = date.fromisoformat(str(payload['fecha_fin']))
		if end < start:
			raise ValueError
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fechas invalidas'), 400
	id_sede = int(payload['id_sede_origen'])
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	ficha = db.session.get(FichaTrabajador, int(payload['id_ficha_solicitante']))
	if not ficha or ficha.id_sede != id_sede:
		return jsonify(error='forbidden_scope'), 403

	request = SolicitudLaboral(
		tipo=payload['tipo'],
		id_ficha_solicitante=ficha.id_ficha,
		id_ficha_candidato=int(payload['id_ficha_candidato']) if payload.get('id_ficha_candidato') else None,
		id_sede_origen=id_sede,
		id_sede_destino=int(payload['id_sede_destino']) if payload.get('id_sede_destino') else None,
		fecha_inicio=start,
		fecha_fin=end,
		hora_entrada=payload.get('hora_entrada'),
		hora_salida=payload.get('hora_salida'),
		id_puesto=int(payload['id_puesto']) if payload.get('id_puesto') else ficha.id_subarea,
		payload_json=json.dumps(payload, ensure_ascii=False, default=str),
		estado='Borrador',
		opinion_sede=str(payload.get('opinion_sede') or '').strip() or None,
		motivo=str(payload.get('motivo') or '').strip() or None,
		plazo_respuesta=datetime.utcnow() + timedelta(hours=int(payload.get('plazo_horas') or 48)),
		aprobador_titular=payload.get('aprobador_titular'),
		aprobador_suplente=payload.get('aprobador_suplente'),
		solicitado_por=user.id_usuario,
	)
	db.session.add(request)
	db.session.flush()
	add_history(request, user, None, 'Borrador', request.motivo)
	audit(user, 'crear_solicitud', 'solicitud_laboral', request.id_solicitud,
	      None, solicitud_json(request), request.motivo)
	db.session.commit()
	return jsonify(ok=True, solicitud=solicitud_json(request))


def send_request(payload, user):
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, request.id_sede_origen)
	if scope:
		return scope
	if request.estado not in {'Borrador', 'Observada'}:
		return jsonify(error='invalid_state'), 409
	previous = request.estado
	request.estado = 'Enviada'
	request.opinion_sede = str(payload.get('opinion_sede') or request.opinion_sede or '').strip() or None
	add_history(request, user, previous, 'Enviada', request.opinion_sede)
	audit(user, 'enviar_solicitud', 'solicitud_laboral', request.id_solicitud,
	      {'estado': previous}, {'estado': 'Enviada'}, request.opinion_sede)
	notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
	db.session.commit()
	return jsonify(ok=True, solicitud=solicitud_json(request))


def vacation_preview(payload, user):
	ficha = db.session.get(FichaTrabajador, int(payload['id_ficha_solicitante']))
	if not ficha:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, ficha.id_sede)
	if scope:
		return scope
	try:
		start = date.fromisoformat(str(payload['fecha_inicio']))
		end = date.fromisoformat(str(payload['fecha_fin']))
	except ValueError:
		return jsonify(error='invalid_payload', message='Fechas invalidas'), 400
	balance = vacation_balance(ficha, start)
	requested = (end - start).days + 1
	other_requests = SolicitudLaboral.query.filter(
		SolicitudLaboral.tipo == 'vacaciones',
		SolicitudLaboral.estado.in_({'Enviada', 'Observada', 'Aprobada', 'En goce'}),
		SolicitudLaboral.id_sede_origen == ficha.id_sede,
		SolicitudLaboral.fecha_fin >= start,
		SolicitudLaboral.fecha_inicio <= end,
	).all()
	crosses = []
	for other in other_requests:
		if other.id_ficha_solicitante != ficha.id_ficha:
			crosses.append({
				'id_solicitud': other.id_solicitud,
				'fechas': f'{other.fecha_inicio.isoformat()} a {other.fecha_fin.isoformat()}',
			})
	return jsonify(
		saldo_disponible=max(0, balance.dias_disponibles - balance.dias_pendientes_aprobacion - balance.dias_gozados),
		dias_solicitados=requested,
		entitlement=vacation_entitlement(ficha, start),
		cruces=crosses,
		dotacion_baja=[],
	)


def resolve_request(payload, user):
	if not is_general(user):
		return jsonify(error='forbidden'), 403
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request:
		return jsonify(error='not_found'), 404
	if request.estado not in {'Enviada', 'Observada'}:
		return jsonify(error='invalid_state'), 409
	if not str(payload.get('motivo') or '').strip():
		return jsonify(error='invalid_payload', message='Motivo obligatorio'), 400
	action = str(payload.get('accion'))
	allowed = {'aprobar': 'Aprobada', 'observar': 'Observada', 'rechazar': 'Rechazada', 'anular': 'Anulada'}
	if action not in allowed:
		return jsonify(error='invalid_action'), 400
	previous = request.estado
	request.estado = allowed[action]
	request.revisado_por = user.id_usuario
	request.revisado_en = datetime.utcnow()
	request.motivo = str(payload['motivo']).strip()
	add_history(request, user, previous, request.estado, request.motivo)
	audit(user, f'{action}_solicitud', 'solicitud_laboral', request.id_solicitud,
	      {'estado': previous}, {'estado': request.estado}, request.motivo)

	if action == 'aprobar' and request.tipo == 'vacaciones':
		ficha = db.session.get(FichaTrabajador, request.id_ficha_solicitante)
		balance = vacation_balance(ficha, request.fecha_inicio)
		days = (request.fecha_fin - request.fecha_inicio).days + 1
		available = balance.dias_disponibles - balance.dias_pendientes_aprobacion - balance.dias_gozados
		if days > available:
			db.session.rollback()
			return jsonify(error='insufficient_vacation_balance'), 422
		balance.dias_gozados += days
		current = request.fecha_inicio
		while current <= request.fecha_fin:
			planned = db.session.scalar(select(HorarioPlanificado).where(
				HorarioPlanificado.id_ficha == request.id_ficha_solicitante,
				HorarioPlanificado.fecha == current,
			))
			if planned is None:
				planned = HorarioPlanificado(
					id_ficha=request.id_ficha_solicitante,
					fecha=current,
					id_turno=ficha.id_turno or 'MANANA',
					hora_entrada='00:00',
					hora_salida='00:00',
					refrigerio_minutos=0,
					id_sede=request.id_sede_origen,
					creado_por=user.id_usuario,
				)
			planned.estado = 'vacaciones'
			planned.id_solicitud = request.id_solicitud
			db.session.add(planned)
			current += timedelta(days=1)
		request.estado = 'En goce'
		add_history(request, user, 'Aprobada', 'En goce', request.motivo)

	notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
	db.session.commit()
	return jsonify(ok=True, solicitud=solicitud_json(request))
