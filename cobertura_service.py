import json
from datetime import date, datetime, timedelta

from flask import jsonify
from sqlalchemy import select

from database import (
	db,
	FichaTrabajador,
	HorarioPlanificado,
	ParametrosLaboralesSede,
	ReservaCobertura,
	SolicitudLaboral,
	HistorialSolicitudLaboral,
)


GENERAL_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}


def is_general(user):
	return user.rol_nombre in GENERAL_ROLES


def parse_time(value):
	try:
		hour, minute = str(value).strip().split(':')
		return int(hour) * 60 + int(minute)
	except (TypeError, ValueError):
		return None


def overlap(entry_a, exit_a, entry_b, exit_b):
	a1, a2 = parse_time(entry_a), parse_time(exit_a)
	b1, b2 = parse_time(entry_b), parse_time(exit_b)
	if None in (a1, a2, b1, b2):
		return False
	if a2 <= a1:
		a2 += 1440
	if b2 <= b1:
		b2 += 1440
	return a1 < b2 and b1 < a2


def weekly_hours(ficha_id, fecha):
	start = fecha - timedelta(days=fecha.weekday())
	rows = db.session.scalars(select(HorarioPlanificado).where(
		HorarioPlanificado.id_ficha == ficha_id,
		HorarioPlanificado.fecha >= start,
		HorarioPlanificado.fecha <= start + timedelta(days=6),
	)).all()
	total = 0
	for row in rows:
		if row.estado != 'trabaja':
			continue
		entry, exit = parse_time(row.hora_entrada), parse_time(row.hora_salida)
		if entry is None or exit is None:
			continue
		if exit <= entry:
			exit += 1440
		total += (exit - entry - row.refrigerio_minutos) / 60
	return total


def reason_social(id_sede):
	row = db.session.scalar(
		select(ParametrosLaboralesSede)
		.where(ParametrosLaboralesSede.id_sede == int(id_sede))
		.order_by(ParametrosLaboralesSede.vigente_desde.desc())
		.limit(1)
	)
	return row.razon_social if row else None


def search_coverage(payload, user):
	required = ('fecha', 'hora_entrada', 'hora_salida', 'id_puesto', 'id_sede')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload', message='Faltan datos de cobertura'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
	except ValueError:
		return jsonify(error='invalid_payload', message='Fecha invalida'), 400
	libres, posibles, unavailable = [], [], []
	puesto = int(payload['id_puesto'])
	sede = int(payload['id_sede'])
	candidates = FichaTrabajador.query.filter(FichaTrabajador.estado == 'activo').all()

	for ficha in candidates:
		reasons = []
		possible = []
		if ficha.id_subarea != puesto:
			reasons.append('sin habilidad compatible')
		planned = db.session.scalars(select(HorarioPlanificado).where(
			HorarioPlanificado.id_ficha == ficha.id_ficha,
			HorarioPlanificado.fecha == fecha,
		)).all()
		for row in planned:
			if row.estado in {'vacaciones', 'descanso_medico', 'cesada'}:
				reasons.append('vacaciones' if row.estado == 'vacaciones' else row.estado)
			elif overlap(row.hora_entrada, row.hora_salida, payload['hora_entrada'], payload['hora_salida']):
				reasons.append('turno cruzado')
		active_reservation = db.session.scalar(select(ReservaCobertura).where(
			ReservaCobertura.id_ficha_candidato == ficha.id_ficha,
			ReservaCobertura.fecha == fecha,
			ReservaCobertura.estado == 'activa',
			ReservaCobertura.expira_en > datetime.utcnow(),
		))
		if active_reservation:
			reasons.append('reservado temporalmente')
		hours = weekly_hours(ficha.id_ficha, fecha)
		if hours >= 48:
			reasons.append('exceso de jornada')

		request_count = SolicitudLaboral.query.filter(
			SolicitudLaboral.id_ficha_candidato == ficha.id_ficha,
			SolicitudLaboral.estado.in_({'Aprobada', 'Enviada'}),
		).count()
		item = {
			'id_ficha': ficha.id_ficha,
			'nombres': ficha.nombres,
			'apellidos': ficha.apellidos,
			'id_sede': ficha.id_sede,
			'hours_week': round(hours, 1),
			'equidad_pedidos': request_count,
		}
		if reasons:
			item['motivos'] = reasons
			unavailable.append(item)
			continue
		day_rows = db.session.scalars(select(HorarioPlanificado).where(
			HorarioPlanificado.id_ficha == ficha.id_ficha,
			HorarioPlanificado.fecha == fecha,
		)).all()
		if day_rows:
			possible.append('doblete')
		if ficha.id_sede != sede:
			possible.append('apoyo entre sedes')
		if possible:
			item['condiciones'] = possible
			posibles.append(item)
		else:
			libres.append(item)

	libres.sort(key=lambda row: (row['id_sede'] != sede, row['equidad_pedidos'], row['hours_week']))
	posibles.sort(key=lambda row: (row['equidad_pedidos'], row['hours_week']))
	unavailable.sort(key=lambda row: (row['nombres'], row['apellidos']))
	return jsonify(libres=libres, posibles=posibles, no_disponibles=unavailable)


def reserve_candidate(payload, user):
	required = ('id_solicitud', 'id_ficha_candidato', 'fecha', 'hora_entrada', 'hora_salida')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request:
		return jsonify(error='not_found'), 404
	if request.solicitado_por != user.id_usuario and user.rol_nombre not in {'admin_general', 'admin_sala'}:
		return jsonify(error='forbidden'), 403
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
	except ValueError:
		return jsonify(error='invalid_payload'), 400
	candidate = db.session.get(FichaTrabajador, int(payload['id_ficha_candidato']))
	if not candidate or candidate.estado != 'activo':
		return jsonify(error='not_available'), 409
	existing = db.session.scalar(select(ReservaCobertura).where(
		ReservaCobertura.id_ficha_candidato == candidate.id_ficha,
		ReservaCobertura.fecha == fecha,
		ReservaCobertura.hora_entrada == payload['hora_entrada'],
		ReservaCobertura.hora_salida == payload['hora_salida'],
		ReservaCobertura.estado == 'activa',
		ReservaCobertura.expira_en > datetime.utcnow(),
	))
	if existing:
		return jsonify(error='reservation_conflict'), 409
	reserva = ReservaCobertura(
		id_solicitud=request.id_solicitud,
		id_ficha_candidato=candidate.id_ficha,
		id_sede_origen=request.id_sede_origen,
		id_sede_destino=request.id_sede_destino,
		fecha=fecha,
		hora_entrada=payload['hora_entrada'],
		hora_salida=payload['hora_salida'],
		reservado_por=user.id_usuario,
		expira_en=datetime.utcnow() + timedelta(minutes=int(payload.get('reserva_minutos') or 30)),
	)
	db.session.add(reserva)
	db.session.flush()
	db.session.commit()
	return jsonify(ok=True, id_reserva=reserva.id_reserva, expira_en=reserva.expira_en.isoformat())


def validate_support(payload, user):
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request:
		return jsonify(error='not_found'), 404
	if request.tipo != 'apoyo':
		return jsonify(error='invalid_type'), 400
	origin_reason = reason_social(request.id_sede_origen)
	dest_reason = reason_social(request.id_sede_destino) if request.id_sede_destino else origin_reason
	if origin_reason and dest_reason and origin_reason.casefold() != dest_reason.casefold():
		request.payload_json = json.dumps({
			**json.loads(request.payload_json),
			'revision_legal': 'Requiere revisión legal',
		}, ensure_ascii=False)
		request.estado = 'Observada'
		db.session.commit()
		return jsonify(ok=True, revision_legal=True, estado=request.estado)
	request.estado = 'Enviada'
	db.session.commit()
	return jsonify(ok=True, revision_legal=False, estado=request.estado)


def create_exchange(payload, user):
	required = ('id_ficha_solicitante', 'id_ficha_candidato', 'id_sede_origen',
	            'fecha_inicio', 'fecha_fin', 'hora_entrada', 'hora_salida')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	try:
		start = date.fromisoformat(str(payload['fecha_inicio']))
		end = date.fromisoformat(str(payload['fecha_fin']))
	except ValueError:
		return jsonify(error='invalid_payload'), 400
	request = SolicitudLaboral(
		tipo='intercambio',
		id_ficha_solicitante=int(payload['id_ficha_solicitante']),
		id_ficha_candidato=int(payload['id_ficha_candidato']),
		id_sede_origen=int(payload['id_sede_origen']),
		id_sede_destino=int(payload.get('id_sede_destino') or payload['id_sede_origen']),
		fecha_inicio=start,
		fecha_fin=end,
		hora_entrada=payload['hora_entrada'],
		hora_salida=payload['hora_salida'],
		payload_json=json.dumps(payload, ensure_ascii=False),
		estado='Borrador',
		motivo=str(payload.get('motivo') or '').strip() or None,
		plazo_respuesta=datetime.utcnow() + timedelta(hours=int(payload.get('plazo_horas') or 48)),
		solicitado_por=user.id_usuario,
	)
	db.session.add(request)
	db.session.flush()
	db.session.commit()
	return jsonify(ok=True, solicitud={
		'id_solicitud': request.id_solicitud,
		'estado': request.estado,
		'tipo': request.tipo,
	})


def accept_exchange(payload, user):
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request or request.tipo != 'intercambio':
		return jsonify(error='not_found'), 404
	candidate = db.session.get(FichaTrabajador, request.id_ficha_candidato)
	if not candidate or str(candidate.id_usuario) != str(user.id_usuario):
		return jsonify(error='forbidden_candidate'), 403
	request.payload_json = json.dumps({
		**json.loads(request.payload_json),
		'candidato_acepto': True,
	}, ensure_ascii=False)
	request.estado = 'Enviada'
	db.session.commit()
	return jsonify(ok=True, solicitud={'id_solicitud': request.id_solicitud, 'estado': request.estado})


def resolve_exchange(payload, user):
	request = db.session.get(SolicitudLaboral, int(payload['id_solicitud']))
	if not request or request.tipo != 'intercambio':
		return jsonify(error='not_found'), 404
	if not is_general(user) and request.id_sede_origen != user.id_sede:
		return jsonify(error='forbidden_scope'), 403
	if request.solicitado_por == user.id_usuario:
		return jsonify(error='self_approval_forbidden'), 403
	payload_data = json.loads(request.payload_json)
	cross_site = request.id_sede_origen != request.id_sede_destino
	has_overtime = bool(payload_data.get('genera_sobretiempo'))
	if cross_site or has_overtime:
		if not is_general(user):
			return jsonify(error='requires_rrhh', escalado=True), 422
	approved = bool(payload.get('aprobar'))
	request.estado = 'Aprobada' if approved else 'Rechazada'
	request.revisado_por = user.id_usuario
	request.revisado_en = datetime.utcnow()
	db.session.add(HistorialSolicitudLaboral(
		id_solicitud=request.id_solicitud,
		id_usuario=user.id_usuario,
		estado_anterior='Enviada',
		estado_nuevo=request.estado,
		motivo=str(payload.get('motivo') or '').strip() or None,
	))
	db.session.commit()
	return jsonify(ok=True, estado=request.estado)
