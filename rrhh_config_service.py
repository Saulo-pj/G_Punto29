import json
import os
import uuid
from datetime import date, datetime

from flask import jsonify, send_file
from sqlalchemy import select

from database import (
	db,
	Area,
	AuditoriaRRHH,
	CorreccionMarcacion,
	DocumentoTrabajador,
	FichaTrabajador,
	FeriadoLaboral,
	MarcacionAsistencia,
	ParametrosLaboralesSede,
	SolicitudCorreccionMarcacion,
)


RRHH_ROLES = {'rrhh', 'personal_rrhh', 'recursos_humanos'}
GENERAL_ROLES = {'admin_general'} | RRHH_ROLES
ALLOWED_DOCUMENT_MIMES = {
	'application/pdf',
	'image/jpeg',
	'image/png',
}
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024


def is_admin_general(user):
	return user.rol_nombre == 'admin_general'


def is_rrhh(user):
	return user.rol_nombre in GENERAL_ROLES


def can_manage_parameters(user):
	return is_rrhh(user)


def can_approve_correction(user):
	return is_rrhh(user)


def can_view_full_worker(user):
	return is_rrhh(user)


def assert_site_scope(user, id_sede):
	if is_admin_general(user):
		return None
	if is_rrhh(user):
		return None
	if user.rol_nombre not in {'admin_sala'} | RRHH_ROLES:
		return jsonify(error='forbidden_role'), 403
	if int(id_sede) != int(user.id_sede or 0):
		return jsonify(error='forbidden_scope'), 403
	return None


def audit(session, user, accion, entidad, entidad_id=None, anterior=None, nuevo=None, motivo=None):
	session.add(AuditoriaRRHH(
		id_usuario=user.id_usuario,
		accion=accion[:60],
		entidad=entidad[:60],
		entidad_id=str(entidad_id) if entidad_id is not None else None,
		valor_anterior_json=json.dumps(anterior, ensure_ascii=False, default=str) if anterior is not None else None,
		valor_nuevo_json=json.dumps(nuevo, ensure_ascii=False, default=str) if nuevo is not None else None,
		motivo=motivo,
		inmutable=True,
	))


def ensure_peru_holidays(session, year=None):
	year = year or date.today().year
	holidays = {
		1: [(1, 'Ano Nuevo')],
		4: [(2, 'Viernes Santo'), (3, 'Viernes Santo')],
		5: [(1, 'Dia del Trabajo')],
		6: [(7, 'Batalla de Arica'), (29, 'San Pedro y San Pablo')],
		7: [(23, 'Fuerza Aerea'), (28, 'Fiestas Patrias'), (29, 'Fiestas Patrias')],
		8: [(30, 'Santa Rosa de Lima')],
		10: [(8, 'Combate de Angamos')],
		11: [(1, 'Dia de Todos los Santos')],
		12: [(8, 'Inmaculada Concepcion'), (9, 'Batalla de Ayacucho'), (25, 'Navidad')],
	}
	for month, dates in holidays.items():
		for day, name in dates:
			fecha = date(year, month, day)
			existing = session.scalar(select(FeriadoLaboral).where(FeriadoLaboral.fecha == fecha,
				FeriadoLaboral.id_sede.is_(None), FeriadoLaboral.id_area.is_(None)))
			if existing is None:
				session.add(FeriadoLaboral(fecha=fecha, nombre=name, descanso_aplica=True))


def area_name(session, id_area):
	area = db.session.get(Area, id_area)
	return (area.nombre_area if area else '').casefold() if area else ''


def feriado_estado(session, fecha, id_sede, id_area=None):
	records = session.scalars(select(FeriadoLaboral).where(
		FeriadoLaboral.fecha == fecha,
		FeriadoLaboral.activo.is_(True),
	)).all()
	if not records:
		return {'es_feriado': False, 'descansa': False, 'laborable': True}
	applicable = []
	for record in records:
		if record.id_sede not in (None, int(id_sede)):
			continue
		if record.id_area not in (None, int(id_area or 0)):
			continue
		applicable.append(record)
	if not applicable:
		return {'es_feriado': True, 'descansa': False, 'laborable': True}
	name = area_name(session, id_area)
	restaurante = 'restaurante' in name
	descansa = False
	if not restaurante:
		descansa = any(record.descanso_aplica for record in applicable)
	return {'es_feriado': True, 'descansa': bool(descansa), 'laborable': not descansa}


def parametros_vigentes(session, id_sede, fecha=None):
	fecha = fecha or date.today()
	return session.scalar(
		select(ParametrosLaboralesSede)
		.where(ParametrosLaboralesSede.id_sede == int(id_sede),
		       ParametrosLaboralesSede.vigente_desde <= fecha)
		.order_by(ParametrosLaboralesSede.vigente_desde.desc())
		.limit(1)
	)


def parametros_obligatorios(param):
	if not param:
		return False
	return bool(param.razon_social and param.regimen_laboral in {'General', 'MYPE'}
	            and param.politica_vacaciones and param.politica_descanso_feriado
	            and param.politica_redondeo)


def parametros_json(param):
	if not param:
		return None
	return {
		'id_parametro': param.id_parametro,
		'id_sede': param.id_sede,
		'vigente_desde': param.vigente_desde.isoformat(),
		'razon_social': param.razon_social,
		'regimen_laboral': param.regimen_laboral,
		'compensa_tardanza_exceso': param.compensa_tardanza_exceso,
		'politica_vacaciones': param.politica_vacaciones,
		'politica_descanso_feriado': param.politica_descanso_feriado,
		'politica_redondeo': param.politica_redondeo,
		'refrigerio_minutos': param.refrigerio_minutos,
		'tolerancia_entrada_minutos': param.tolerancia_entrada_minutos,
		'tolerancia_retorno_minutos': param.tolerancia_retorno_minutos,
		'tolerancia_salida_anticipada_minutos': param.tolerancia_salida_anticipada_minutos,
		'tolerancia_exceso_salida_minutos': param.tolerancia_exceso_salida_minutos,
		'regla_sobretiempo_json': json.loads(param.regla_sobretiempo_json),
		'tipo_cierre': param.tipo_cierre,
	}


def get_parametros(user):
	if not can_manage_parameters(user) and user.rol_nombre != 'admin_sala':
		return jsonify(error='forbidden'), 403
	if user.rol_nombre == 'admin_sala':
		rows = ParametrosLaboralesSede.query.filter_by(id_sede=user.id_sede).order_by(
			ParametrosLaboralesSede.vigente_desde.desc()).all()
	else:
		rows = ParametrosLaboralesSede.query.order_by(
			ParametrosLaboralesSede.id_sede,
			ParametrosLaboralesSede.vigente_desde.desc()).all()
	return jsonify(parametros=[parametros_json(row) for row in rows],
	               obligatorios=[{'id_sede': row.id_sede, 'completo': parametros_obligatorios(row)} for row in rows])


def put_parametros(payload, user):
	if not can_manage_parameters(user):
		return jsonify(error='forbidden'), 403
	required = ('id_sede', 'vigente_desde', 'razon_social', 'regimen_laboral',
	            'compensa_tardanza_exceso', 'politica_vacaciones',
	            'politica_descanso_feriado', 'politica_redondeo')
	missing = [key for key in required if key not in payload]
	if missing:
		return jsonify(error='invalid_payload', message='Faltan parametros: ' + ', '.join(missing)), 400
	if payload['regimen_laboral'] not in {'General', 'MYPE'}:
		return jsonify(error='invalid_payload', message='Regimen laboral invalido'), 400
	if payload.get('tipo_cierre', 'mensual') not in {'quincenal', 'mensual'}:
		return jsonify(error='invalid_payload', message='Tipo de cierre invalido'), 400
	try:
		vigente_desde = date.fromisoformat(str(payload['vigente_desde']))
		refrigerio = int(payload.get('refrigerio_minutos', 45))
		tolerancias = {
			'entrada': int(payload.get('tolerancia_entrada_minutos', 10)),
			'retorno': int(payload.get('tolerancia_retorno_minutos', 5)),
			'anticipada': int(payload.get('tolerancia_salida_anticipada_minutos', 0)),
			'exceso': int(payload.get('tolerancia_exceso_salida_minutos', 15)),
		}
		if refrigerio < 0 or any(value < 0 for value in tolerancias.values()):
			raise ValueError
		regla = payload.get('regla_sobretiempo_json', {})
		if not isinstance(regla, dict):
			raise ValueError
		primeras = int(regla.get('primeras_horas', 2))
		inicial = float(regla.get('porcentaje_inicial', 25))
		siguiente = float(regla.get('porcentaje_siguiente', 35))
		if primeras < 0 or inicial < 0 or siguiente < 0:
			raise ValueError
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fechas, minutos o sobretiempo invalidos'), 400
	id_sede = int(payload['id_sede'])
	scope = assert_site_scope(user, id_sede) if not is_admin_general(user) else None
	if scope:
		return scope
	previous = db.session.scalar(select(ParametrosLaboralesSede).where(
		ParametrosLaboralesSede.id_sede == id_sede,
		ParametrosLaboralesSede.vigente_desde == vigente_desde,
	))
	anterior = parametros_json(previous) if previous else None
	row = previous or ParametrosLaboralesSede(id_sede=id_sede, vigente_desde=vigente_desde)
	row.razon_social = str(payload['razon_social']).strip()
	row.regimen_laboral = payload['regimen_laboral']
	row.compensa_tardanza_exceso = bool(payload['compensa_tardanza_exceso'])
	row.politica_vacaciones = str(payload['politica_vacaciones']).strip()
	row.politica_descanso_feriado = str(payload['politica_descanso_feriado']).strip()
	row.politica_redondeo = str(payload['politica_redondeo']).strip()
	row.refrigerio_minutos = refrigerio
	row.tolerancia_entrada_minutos = tolerancias['entrada']
	row.tolerancia_retorno_minutos = tolerancias['retorno']
	row.tolerancia_salida_anticipada_minutos = tolerancias['anticipada']
	row.tolerancia_exceso_salida_minutos = tolerancias['exceso']
	row.regla_sobretiempo_json = json.dumps({
		'primeras_horas': primeras,
		'porcentaje_inicial': inicial,
		'porcentaje_siguiente': siguiente,
	}, ensure_ascii=False)
	row.tipo_cierre = payload.get('tipo_cierre', 'mensual')
	row.actualizado_por = user.id_usuario
	db.session.add(row)
	db.session.flush()
	audit(db.session, user, 'actualizar_parametros', 'parametros_laborales_sede',
	      row.id_parametro, anterior, parametros_json(row), payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, parametros=parametros_json(row))


def post_marcacion_manual(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | RRHH_ROLES:
		return jsonify(error='forbidden'), 403
	required = ('id_ficha', 'id_sede', 'fecha', 'tipo', 'marca_timestamp')
	missing = [key for key in required if key not in payload]
	if missing:
		return jsonify(error='invalid_payload', message='Faltan campos: ' + ', '.join(missing)), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
		marca = datetime.fromisoformat(str(payload['marca_timestamp']))
	except ValueError:
		return jsonify(error='invalid_payload', message='Fecha o timestamp invalido'), 400
	id_sede = int(payload['id_sede'])
	scope = assert_site_scope(user, id_sede)
	if scope:
		return scope
	ficha = db.session.get(FichaTrabajador, int(payload['id_ficha']))
	if not ficha or ficha.id_sede != id_sede:
		return jsonify(error='forbidden_scope'), 403
	if payload['tipo'] not in {'entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida'}:
		return jsonify(error='invalid_payload', message='Tipo de marcacion invalido'), 400
	from asistencia_service import get_attendance_lock
	lock = get_attendance_lock(id_sede, fecha, payload.get('id_turno') or ficha.id_turno)
	motivo = str(payload.get('motivo') or '').strip()
	if lock:
		if not is_rrhh(user):
			return jsonify(error='attendance_confirmed_locked',
			               message='La asistencia está confirmada y bloqueada. Solo RR. HH. o Admin General pueden editarla.'), 403
		if not motivo:
			return jsonify(error='reason_required',
			               message='Debes indicar un motivo para modificar una asistencia confirmada.'), 400
		lock.version = int(lock.version or 1) + 1
		lock.motivo = motivo
	row = MarcacionAsistencia(
		id_ficha=ficha.id_ficha,
		id_sede=id_sede,
		fecha=fecha,
		tipo=payload['tipo'],
		marca_timestamp=marca,
		origen='manual',
		id_dispositivo=None,
		codigo_externo=str(payload.get('codigo_externo') or uuid.uuid4().hex),
		timestamp_dispositivo=marca,
		creado_por=user.id_usuario,
	)
	db.session.add(row)
	db.session.flush()
	audit(db.session, user, 'crear_marcacion_manual', 'marcacion_asistencia', row.id_marcacion,
	      None, {'origen': row.origen, 'codigo_externo': row.codigo_externo,
	             'id_dispositivo': row.id_dispositivo, 'timestamp_dispositivo': row.timestamp_dispositivo.isoformat()},
	      payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, id_marcacion=row.id_marcacion, origen=row.origen,
	               codigo_externo=row.codigo_externo)


def propose_correction(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | RRHH_ROLES:
		return jsonify(error='forbidden'), 403
	required = ('id_marcacion', 'valor_propuesto', 'motivo')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload', message='Faltan datos de la correccion'), 400
	marcacion = db.session.get(MarcacionAsistencia, int(payload['id_marcacion']))
	if not marcacion:
		return jsonify(error='not_found'), 404
	scope = assert_site_scope(user, marcacion.id_sede)
	if scope:
		return scope
	ficha = db.session.get(FichaTrabajador, marcacion.id_ficha)
	from asistencia_service import get_attendance_lock
	lock = get_attendance_lock(marcacion.id_sede, marcacion.fecha, ficha.id_turno if ficha else None)
	motivo = str(payload.get('motivo') or '').strip()
	if lock:
		if not is_rrhh(user):
			return jsonify(error='attendance_confirmed_locked',
			               message='La asistencia está confirmada y bloqueada. Solo RR. HH. o Admin General pueden editarla.'), 403
		if not motivo:
			return jsonify(error='reason_required',
			               message='Debes indicar un motivo para proponer cambios en una asistencia confirmada.'), 400
	solicitud = SolicitudCorreccionMarcacion(
		id_marcacion=marcacion.id_marcacion,
		id_sede=marcacion.id_sede,
		propuesto_por=user.id_usuario,
		motivo=str(payload['motivo']).strip(),
		evidencia_nombre=str(payload.get('evidencia', {}).get('nombre', ''))[:255] if isinstance(payload.get('evidencia'), dict) else None,
		valor_propuesto_json=json.dumps(payload['valor_propuesto'], ensure_ascii=False, default=str),
	)
	db.session.add(solicitud)
	db.session.flush()
	audit(db.session, user, 'proponer_correccion', 'solicitud_correccion', solicitud.id_solicitud,
	      None, payload['valor_propuesto'], str(payload['motivo']))
	db.session.commit()
	return jsonify(ok=True, id_solicitud=solicitud.id_solicitud, estado='pendiente')


def resolve_correction(payload, user):
	if not can_approve_correction(user):
		return jsonify(error='forbidden'), 403
	if 'id_solicitud' not in payload or 'aprobar' not in payload:
		return jsonify(error='invalid_payload'), 400
	solicitud = db.session.get(SolicitudCorreccionMarcacion, int(payload['id_solicitud']))
	if not solicitud or solicitud.estado != 'pendiente':
		return jsonify(error='not_found_or_not_pending'), 404
	if solicitud.propuesto_por == user.id_usuario:
		return jsonify(error='self_approval_forbidden'), 403
	marcacion = db.session.get(MarcacionAsistencia, solicitud.id_marcacion)
	if not marcacion:
		return jsonify(error='not_found'), 404
	decision = bool(payload['aprobar'])
	if not decision:
		solicitud.estado = 'rechazada'
		solicitud.revisado_por = user.id_usuario
		solicitud.revisado_en = datetime.utcnow()
		audit(db.session, user, 'rechazar_correccion', 'solicitud_correccion',
		      solicitud.id_solicitud, {'estado': 'pendiente'}, {'estado': 'rechazada'},
		      payload.get('motivo'))
		db.session.commit()
		return jsonify(ok=True, estado='rechazada')
	previous = {
		'marca_timestamp': marcacion.marca_timestamp.isoformat(),
		'tipo': marcacion.tipo,
	}
	proposed = json.loads(solicitud.valor_propuesto_json)
	try:
		nuevo_timestamp = datetime.fromisoformat(str(proposed['marca_timestamp'])) if proposed.get('marca_timestamp') else marcacion.marca_timestamp
		nuevo_tipo = str(proposed['tipo']) if proposed.get('tipo') in {'entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida'} else marcacion.tipo
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Valor propuesto invalido'), 400
	latest = db.session.scalar(
		select(CorreccionMarcacion.version)
		.where(CorreccionMarcacion.id_marcacion == marcacion.id_marcacion)
		.order_by(CorreccionMarcacion.version.desc())
		.limit(1)
	)
	correction = CorreccionMarcacion(
		id_marcacion=marcacion.id_marcacion,
		id_solicitud=solicitud.id_solicitud,
		version=int(latest or 0) + 1,
		valor_anterior_json=json.dumps(previous, ensure_ascii=False),
		valor_nuevo_json=json.dumps({
			'marca_timestamp': nuevo_timestamp.isoformat(),
			'tipo': nuevo_tipo,
		}, ensure_ascii=False),
		motivo=solicitud.motivo,
		aprobado_por=user.id_usuario,
	)
	db.session.add(correction)
	solicitud.estado = 'aprobada'
	solicitud.revisado_por = user.id_usuario
	solicitud.revisado_en = datetime.utcnow()
	audit(db.session, user, 'aprobar_correccion', 'correccion_marcacion',
	      correction.id_correccion if correction.id_correccion else marcacion.id_marcacion,
	      previous,
	      {'marca_timestamp': nuevo_timestamp.isoformat(), 'tipo': nuevo_tipo},
	      solicitud.motivo)
	db.session.commit()
	return jsonify(ok=True, estado='aprobada', version=correction.version)


def document_status(document, today=None):
	today = today or date.today()
	if not document.fecha_vencimiento:
		return 'Sin vencimiento'
	days = (document.fecha_vencimiento - today).days
	if days < 0:
		return 'Vencido'
	if days <= 30:
		return 'Por vencer'
	return 'Vigente'


def list_documents(user, id_ficha=None):
	if not (is_rrhh(user) or user.rol_nombre == 'admin_sala'):
		return jsonify(error='forbidden'), 403
	query = DocumentoTrabajador.query
	if id_ficha:
		query = query.filter_by(id_ficha=int(id_ficha))
	if user.rol_nombre == 'admin_sala':
		query = query.join(FichaTrabajador, FichaTrabajador.id_ficha == DocumentoTrabajador.id_ficha).filter(
			FichaTrabajador.id_sede == user.id_sede)
	rows = query.filter_by(activo=True).order_by(DocumentoTrabajador.fecha_vencimiento.asc()).all()
	if is_rrhh(user):
		result = [{
			'id_documento': row.id_documento,
			'id_ficha': row.id_ficha,
			'tipo': row.tipo,
			'nombre_archivo': row.nombre_archivo,
			'fecha_vencimiento': row.fecha_vencimiento.isoformat() if row.fecha_vencimiento else None,
			'mime': row.mime,
			'tamano_bytes': row.tamano_bytes,
			'estado': document_status(row),
		} for row in rows]
	else:
		result = [{
			'id_documento': row.id_documento,
			'id_ficha': row.id_ficha,
			'tipo': row.tipo,
			'estado': document_status(row),
		} for row in rows]
	return jsonify(documentos=result)


def upload_document(file_storage, payload, user, private_root):
	if not is_rrhh(user):
		return jsonify(error='forbidden'), 403
	if not file_storage:
		return jsonify(error='missing_file'), 400
	filename = (file_storage.filename or '').lower()
	mime = (file_storage.mimetype or '').lower()
	extension = os.path.splitext(filename)[1]
	if mime not in ALLOWED_DOCUMENT_MIMES or extension not in {'.pdf', '.jpg', '.jpeg', '.png'}:
		return jsonify(error='invalid_file', message='Solo PDF, JPG o PNG'), 400
	file_storage.stream.seek(0, os.SEEK_END)
	size = file_storage.stream.tell()
	file_storage.stream.seek(0)
	if size > MAX_DOCUMENT_BYTES:
		return jsonify(error='invalid_file', message='El archivo excede 5 MB'), 400
	required = ('id_ficha', 'tipo')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	ficha = db.session.get(FichaTrabajador, int(payload['id_ficha']))
	if not ficha:
		return jsonify(error='not_found'), 404
	fecha_vencimiento = None
	if payload.get('fecha_vencimiento'):
		try:
			fecha_vencimiento = date.fromisoformat(str(payload['fecha_vencimiento']))
		except ValueError:
			return jsonify(error='invalid_payload', message='Fecha de vencimiento invalida'), 400
	if payload['tipo'] not in {'sanidad', 'contrato', 'dni', 'anexo'}:
		return jsonify(error='invalid_payload', message='Tipo de documento invalido'), 400
	os.makedirs(private_root, exist_ok=True)
	safe_name = uuid.uuid4().hex + extension
	path = os.path.join(private_root, safe_name)
	file_storage.save(path)
	row = DocumentoTrabajador(
		id_ficha=ficha.id_ficha,
		tipo=payload['tipo'],
		nombre_archivo=os.path.basename(file_storage.filename),
		ruta_privada=path,
		fecha_vencimiento=fecha_vencimiento,
		mime=mime,
		tamano_bytes=size,
		subido_por=user.id_usuario,
	)
	db.session.add(row)
	db.session.flush()
	audit(db.session, user, 'subir_documento', 'documento_trabajador', row.id_documento,
	      None, {'tipo': row.tipo, 'nombre_archivo': row.nombre_archivo,
	             'fecha_vencimiento': row.fecha_vencimiento.isoformat() if row.fecha_vencimiento else None},
	      payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, id_documento=row.id_documento, estado=document_status(row))


def serve_document(id_documento, user):
	row = db.session.get(DocumentoTrabajador, int(id_documento))
	if not row or not row.activo:
		return jsonify(error='not_found'), 404
	if not is_rrhh(user):
		if user.rol_nombre != 'admin_sala':
			return jsonify(error='forbidden'), 403
		ficha = db.session.get(FichaTrabajador, row.id_ficha)
		if not ficha or ficha.id_sede != user.id_sede:
			return jsonify(error='forbidden_scope'), 403
		return jsonify(error='download_forbidden', estado=document_status(row)), 403
	if not os.path.isfile(row.ruta_privada):
		return jsonify(error='file_not_found'), 404
	return send_file(row.ruta_privada, mimetype=row.mime, as_attachment=False,
	                 download_name=row.nombre_archivo)


def ficha_json(row):
	return {
		'id_ficha': row.id_ficha,
		'id_usuario': row.id_usuario,
		'dni': row.dni,
		'nombres': row.nombres,
		'apellidos': row.apellidos,
		'id_sede': row.id_sede,
		'id_turno': row.id_turno,
		'id_area': row.id_area,
		'id_subarea': row.id_subarea,
		'estado': row.estado,
	}


def list_or_create_ficha(payload, user):
	if payload is None:
		if not (is_rrhh(user) or user.rol_nombre == 'admin_sala'):
			return jsonify(error='forbidden'), 403
		query = FichaTrabajador.query
		if user.rol_nombre == 'admin_sala':
			query = query.filter_by(id_sede=user.id_sede)
		return jsonify(fichas=[ficha_json(row) for row in query.order_by(FichaTrabajador.apellidos, FichaTrabajador.nombres).all()])
	if not is_rrhh(user):
		return jsonify(error='forbidden'), 403
	required = ('dni', 'nombres', 'apellidos', 'id_sede')
	if any(not str(payload.get(key, '')).strip() for key in required):
		return jsonify(error='invalid_payload', message='DNI, nombres, apellidos y sede son obligatorios'), 400
	existing = FichaTrabajador.query.filter_by(dni=str(payload['dni']).strip()).first()
	if existing:
		return jsonify(error='conflict', message='Ya existe una ficha con ese DNI'), 409
	row = FichaTrabajador(
		dni=str(payload['dni']).strip(),
		nombres=str(payload['nombres']).strip(),
		apellidos=str(payload['apellidos']).strip(),
		id_sede=int(payload['id_sede']),
		id_turno=payload.get('id_turno'),
		id_area=int(payload['id_area']) if payload.get('id_area') else None,
		id_subarea=int(payload['id_subarea']) if payload.get('id_subarea') else None,
		estado=str(payload.get('estado') or 'activo'),
	)
	db.session.add(row)
	db.session.flush()
	audit(db.session, user, 'crear_ficha', 'ficha_trabajador', row.id_ficha,
	      None, ficha_json(row), payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, ficha=ficha_json(row))


def update_ficha(id_ficha, payload, user):
	if not is_rrhh(user):
		return jsonify(error='forbidden'), 403
	row = db.session.get(FichaTrabajador, int(id_ficha))
	if not row:
		return jsonify(error='not_found'), 404
	anterior = ficha_json(row)
	for key in ('dni', 'nombres', 'apellidos', 'id_sede', 'id_turno', 'id_area', 'id_subarea', 'estado'):
		if key not in payload:
			continue
		value = payload[key]
		if key in {'id_sede', 'id_area', 'id_subarea'}:
			value = int(value) if value not in (None, '') else None
		setattr(row, key, value)
	db.session.flush()
	audit(db.session, user, 'editar_ficha', 'ficha_trabajador', row.id_ficha,
	      anterior, ficha_json(row), payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, ficha=ficha_json(row))


def feriados_json(user):
	if not (is_rrhh(user) or user.rol_nombre == 'admin_sala'):
		return jsonify(error='forbidden'), 403
	query = FeriadoLaboral.query.filter_by(activo=True)
	if user.rol_nombre == 'admin_sala':
		query = query.filter((FeriadoLaboral.id_sede.is_(None)) | (FeriadoLaboral.id_sede == user.id_sede))
	rows = query.order_by(FeriadoLaboral.fecha).all()
	return jsonify(feriados=[{
		'id_feriado': row.id_feriado,
		'fecha': row.fecha.isoformat(),
		'nombre': row.nombre,
		'id_sede': row.id_sede,
		'id_area': row.id_area,
		'descanso_aplica': row.descanso_aplica,
	} for row in rows])


def put_feriado(payload, user):
	if not can_manage_parameters(user):
		return jsonify(error='forbidden'), 403
	required = ('fecha', 'nombre')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
	except ValueError:
		return jsonify(error='invalid_payload', message='Fecha invalida'), 400
	row = FeriadoLaboral(
		fecha=fecha,
		nombre=str(payload['nombre']).strip(),
		id_sede=int(payload['id_sede']) if payload.get('id_sede') else None,
		id_area=int(payload['id_area']) if payload.get('id_area') else None,
		descanso_aplica=bool(payload.get('descanso_aplica', True)),
	)
	db.session.add(row)
	db.session.flush()
	audit(db.session, user, 'guardar_feriado', 'feriado_laboral', row.id_feriado,
	      None, {'fecha': fecha.isoformat(), 'nombre': row.nombre,
	             'id_sede': row.id_sede, 'id_area': row.id_area,
	             'descanso_aplica': row.descanso_aplica},
	      payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, feriado={
		'id_feriado': row.id_feriado,
		'fecha': row.fecha.isoformat(),
		'nombre': row.nombre,
		'id_sede': row.id_sede,
		'id_area': row.id_area,
		'descanso_aplica': row.descanso_aplica,
	})
