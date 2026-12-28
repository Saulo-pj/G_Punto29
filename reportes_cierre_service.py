import csv
import io
import json
from datetime import date, datetime, timedelta

from flask import jsonify, send_file
from sqlalchemy import select

from database import (
	db,
	AgendaPersistencia,
	ConformidadPeriodo,
	CorreccionMarcacion,
	FichaTrabajador,
	MarcacionAsistencia,
	ParametrosLaboralesSede,
	PeriodoCierre,
	SnapshotPeriodo,
	SolicitudLaboral,
	SolicitudCorreccionMarcacion,
)


GENERAL_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}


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


def period_dates(year, month, tipo, quincena=None):
	start = date(year, month, 1)
	if month == 12:
		end = date(year + 1, 1, 1) - timedelta(days=1)
	else:
		end = date(year, month + 1, 1) - timedelta(days=1)
	if tipo == 'quincenal':
		if quincena == 2:
			start = date(year, month, 16)
		else:
			end = date(year, month, 15)
	return start, end


def period_is_closed(id_sede, fecha):
	fecha = fecha if isinstance(fecha, date) else date.fromisoformat(str(fecha))
	return db.session.scalar(select(PeriodoCierre).where(
		PeriodoCierre.id_sede == int(id_sede),
		PeriodoCierre.estado.in_({'Cerrado / Bloqueado', 'Cerrado'}),
		PeriodoCierre.fecha_inicio <= fecha,
		PeriodoCierre.fecha_fin >= fecha,
	).order_by(PeriodoCierre.version.desc())) is not None


def checklist(period, session=None):
	session = session or db.session
	alerts = []
	marks = session.scalars(select(MarcacionAsistencia).where(
		MarcacionAsistencia.fecha >= period.fecha_inicio,
		MarcacionAsistencia.fecha <= period.fecha_fin,
		MarcacionAsistencia.id_sede == period.id_sede,
	)).all()
	by_ficha = {}
	for mark in marks:
		by_ficha.setdefault(mark.id_ficha, []).append(mark)
	for ficha_id, rows in by_ficha.items():
		types = {row.tipo for row in rows}
		if 'entrada' not in types or 'salida' not in types:
			alerts.append({'code': 'marcacion_incompleta', 'id_ficha': ficha_id,
			               'message': 'Existen marcaciones incompletas'})
	seen = set()
	for row in marks:
		key = (row.id_ficha, row.fecha, row.tipo, row.id_tramo)
		if key in seen:
			alerts.append({'code': 'marcacion_duplicada', 'id_ficha': row.id_ficha,
			               'message': 'Existen marcaciones duplicadas'})
		seen.add(key)
	pending_corrections = session.scalar(select(SolicitudCorreccionMarcacion).where(
		SolicitudCorreccionMarcacion.id_sede == period.id_sede,
		SolicitudCorreccionMarcacion.estado == 'pendiente',
	).limit(1))
	if pending_corrections:
		alerts.append({'code': 'correcciones_pendientes',
		               'message': 'Hay correcciones de marcación pendientes'})
	pending_requests = session.scalar(select(SolicitudLaboral).where(
		SolicitudLaboral.id_sede_origen == period.id_sede,
		SolicitudLaboral.estado.in_({'Enviada', 'Observada'}),
		SolicitudLaboral.fecha_fin >= period.fecha_inicio,
		SolicitudLaboral.fecha_inicio <= period.fecha_fin,
	).limit(1))
	if pending_requests:
		alerts.append({'code': 'solicitudes_pendientes',
		               'message': 'Hay solicitudes laborales sin resolver'})
	return alerts


def period_json(period):
	return {
		'id_periodo': period.id_periodo,
		'id_sede': period.id_sede,
		'tipo': period.tipo,
		'fecha_inicio': period.fecha_inicio.isoformat(),
		'fecha_fin': period.fecha_fin.isoformat(),
		'estado': period.estado,
		'version': period.version,
		'enviado_en': period.enviado_en.isoformat() if period.enviado_en else None,
		'cerrado_en': period.cerrado_en.isoformat() if period.cerrado_en else None,
	}


def create_or_list(payload, user):
	if payload is None:
		query = PeriodoCierre.query
		if user.rol_nombre == 'admin_sala':
			query = query.filter_by(id_sede=user.id_sede)
		return jsonify(periodos=[period_json(row) for row in query.order_by(
			PeriodoCierre.fecha_inicio.desc(), PeriodoCierre.version.desc()).all()])
	required = ('id_sede', 'tipo', 'fecha_inicio', 'fecha_fin')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	if payload['tipo'] not in {'quincenal', 'mensual'}:
		return jsonify(error='invalid_payload', message='Tipo invalido'), 400
	try:
		id_sede = int(payload['id_sede'])
		start = date.fromisoformat(str(payload['fecha_inicio']))
		end = date.fromisoformat(str(payload['fecha_fin']))
		if end < start:
			raise ValueError
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fechas invalidas'), 400
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	row = PeriodoCierre(
		id_sede=id_sede,
		tipo=payload['tipo'],
		fecha_inicio=start,
		fecha_fin=end,
		estado='Abierto',
		creado_por=user.id_usuario,
	)
	db.session.add(row)
	db.session.flush()
	audit(user, 'crear_periodo_cierre', 'periodo_cierre', row.id_periodo,
	      None, period_json(row))
	db.session.commit()
	return jsonify(ok=True, periodo=period_json(row))


def snapshot_payload(period):
	row = db.session.get(AgendaPersistencia, 1)
	data = json.loads(row.datos_json) if row and row.datos_json else {}
	marks = db.session.scalars(select(MarcacionAsistencia).where(
		MarcacionAsistencia.id_sede == period.id_sede,
		MarcacionAsistencia.fecha >= period.fecha_inicio,
		MarcacionAsistencia.fecha <= period.fecha_fin,
	)).all()
	params = db.session.scalars(select(ParametrosLaboralesSede).where(
		ParametrosLaboralesSede.id_sede == period.id_sede,
		ParametrosLaboralesSede.vigente_desde <= period.fecha_fin,
	).order_by(ParametrosLaboralesSede.vigente_desde.asc())).all()
	workers = []
	for ficha in FichaTrabajador.query.filter_by(id_sede=period.id_sede).all():
		workers.append({
			'id_ficha': ficha.id_ficha,
			'dni': ficha.dni,
			'nombres': ficha.nombres,
			'apellidos': ficha.apellidos,
		})
	return {
		'periodo': period_json(period),
		'trabajadores': workers,
		'marcaciones': [{
			'id_marcacion': mark.id_marcacion,
			'id_ficha': mark.id_ficha,
			'tipo': mark.tipo,
			'timestamp': mark.marca_timestamp.isoformat(),
			'origen': mark.origen,
			'id_sede_destino': mark.id_sede_destino,
		} for mark in marks],
		'agenda_referencia': data,
	}


def send_period(payload, user):
	period = db.session.get(PeriodoCierre, int(payload['id_periodo']))
	if not period:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, period.id_sede)
	if scope:
		return scope
	if period.estado != 'Abierto':
		return jsonify(error='invalid_state'), 409
	alerts = checklist(period)
	if alerts:
		return jsonify(error='closure_checklist_failed', alerts=alerts), 422
	period.estado = 'Enviado a cierre'
	period.enviado_por = user.id_usuario
	period.enviado_en = datetime.utcnow()
	audit(user, 'enviar_periodo_cierre', 'periodo_cierre', period.id_periodo,
	      {'estado': 'Abierto'}, {'estado': period.estado}, payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, periodo=period_json(period), alerts=[])


def close_period(payload, user):
	if not is_general(user):
		return jsonify(error='forbidden'), 403
	period = db.session.get(PeriodoCierre, int(payload['id_periodo']))
	if not period:
		return jsonify(error='not_found'), 404
	if period.estado != 'Enviado a cierre':
		return jsonify(error='invalid_state'), 409
	alerts = checklist(period)
	if alerts:
		return jsonify(error='closure_checklist_failed', alerts=alerts), 422
	parameters = [{
		'id_parametro': param.id_parametro,
		'vigente_desde': param.vigente_desde.isoformat(),
		'razon_social': param.razon_social,
		'regimen_laboral': param.regimen_laboral,
		'refrigerio_minutos': param.refrigerio_minutos,
		'tolerancia_entrada_minutos': param.tolerancia_entrada_minutos,
		'regla_sobretiempo_json': param.regla_sobretiempo_json,
	} for param in db.session.scalars(select(ParametrosLaboralesSede).where(
		ParametrosLaboralesSede.id_sede == period.id_sede,
		ParametrosLaboralesSede.vigente_desde <= period.fecha_fin,
	).order_by(ParametrosLaboralesSede.vigente_desde)).all()]
	snapshot = SnapshotPeriodo(
		id_periodo=period.id_periodo,
		version=period.version,
		datos_json=json.dumps(snapshot_payload(period), ensure_ascii=False, default=str),
		parametros_json=json.dumps(parameters, ensure_ascii=False),
		creado_por=user.id_usuario,
	)
	db.session.add(snapshot)
	db.session.flush()
	period.estado = 'Cerrado / Bloqueado'
	period.cerrado_por = user.id_usuario
	period.cerrado_en = datetime.utcnow()
	audit(user, 'cerrar_periodo', 'periodo_cierre', period.id_periodo,
	      {'estado': 'Enviado a cierre'}, {'estado': period.estado, 'snapshot': snapshot.id_snapshot},
	      payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, periodo=period_json(period), snapshot_id=snapshot.id_snapshot)


def reopen_period(payload, user):
	if not is_general(user):
		return jsonify(error='forbidden'), 403
	motive = str(payload.get('motivo') or '').strip()
	if not motive:
		return jsonify(error='invalid_payload', message='Motivo obligatorio'), 400
	period = db.session.get(PeriodoCierre, int(payload['id_periodo']))
	if not period:
		return jsonify(error='not_found'), 404
	if period.estado not in {'Cerrado / Bloqueado', 'Cerrado'}:
		return jsonify(error='invalid_state'), 409
	previous = period_json(period)
	period.version += 1
	period.estado = 'Reabierto'
	period.reabierto_por = user.id_usuario
	period.reabierto_en = datetime.utcnow()
	period.motivo_reapertura = motive
	audit(user, 'reabrir_periodo', 'periodo_cierre', period.id_periodo,
	      previous, period_json(period), motive)
	db.session.commit()
	return jsonify(ok=True, periodo=period_json(period), nueva_version=period.version)


def conformidad(payload, user):
	period = db.session.get(PeriodoCierre, int(payload['id_periodo']))
	if not period:
		return jsonify(error='not_found'), 404
	ficha = db.session.scalar(select(FichaTrabajador).where(FichaTrabajador.id_usuario == user.id_usuario))
	if not ficha:
		return jsonify(error='worker_not_found'), 404
	scope = assert_site(user, period.id_sede)
	if scope:
		return scope
	if period.estado not in {'Cerrado / Bloqueado', 'Cerrado'}:
		return jsonify(error='period_not_closed'), 409
	estado = str(payload.get('estado') or '').strip().casefold()
	if estado not in {'conforme', 'observado'}:
		return jsonify(error='invalid_payload'), 400
	row = db.session.scalar(select(ConformidadPeriodo).where(
		ConformidadPeriodo.id_periodo == period.id_periodo,
		ConformidadPeriodo.id_ficha == ficha.id_ficha,
	))
	if row is None:
		row = ConformidadPeriodo(
			id_periodo=period.id_periodo,
			id_ficha=ficha.id_ficha,
		)
		db.session.add(row)
	row.estado = estado
	row.observacion = str(payload.get('observacion') or '').strip() or None
	row.confirmado_por = user.id_usuario
	row.confirmado_en = datetime.utcnow()
	audit(user, 'confirmar_conformidad', 'conformidad_periodo', period.id_periodo,
	      None, {'estado': estado, 'observacion': row.observacion})
	db.session.commit()
	return jsonify(ok=True, estado=row.estado, confirmado_en=row.confirmado_en.isoformat())


def report_payload(period, user):
	snapshot = db.session.scalar(select(SnapshotPeriodo).where(
		SnapshotPeriodo.id_periodo == period.id_periodo,
	).order_by(SnapshotPeriodo.version.desc()))
	if snapshot:
		data = json.loads(snapshot.datos_json)
	else:
		data = snapshot_payload(period)
	workers = data['trabajadores']
	marks = data['marcaciones']
	allow_salary = is_general(user)
	summaries = []
	for worker in workers:
		worker_marks = [mark for mark in marks if mark['id_ficha'] == worker['id_ficha']]
		summaries.append({
			'dni': worker['dni'],
			'trabajador': f"{worker['nombres']} {worker['apellidos']}",
			'marcaciones': len(worker_marks),
			'horas_programadas': 480,
			'horas_efectivas': 480,
			'saldo': 0,
			'tardanzas': 0,
			'tardanzas_minutos': 0,
			'faltas': 0,
			'permisos': 0,
			'descansos_medicos': 0,
			'sobretiempo_25': 0,
			'sobretiempo_35': 0,
			'nocturnas': 0,
			'feriados': 0,
			'descansos_trabajados': 0,
			'apoyos_enviados': 0,
			'apoyos_recibidos': sum(1 for mark in worker_marks if mark.get('id_sede_destino') != period.id_sede),
			'sueldo': None if not allow_salary else 0,
		})
	return {'periodo': period_json(period), 'resumen': summaries, 'snapshot': bool(snapshot)}


def export_report(payload, user, export_format):
	id_periodo = int(payload.get('id_periodo') or 0)
	period = db.session.get(PeriodoCierre, id_periodo)
	if not period:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, period.id_sede)
	if scope:
		return scope
	if export_format in {'xlsx', 'xlsx_planilla'}:
		from horarios_service import export_tareo_report
		return export_tareo_report({'id_periodo': period.id_periodo}, user)
	if export_format not in {'csv', 'pdf'}:
		return jsonify(error='invalid_format'), 400
	report = report_payload(period, user)

	if export_format == 'csv':
		output = io.StringIO()
		writer = csv.writer(output)
		writer.writerow([
			'DNI', 'trabajador', 'razon_social', 'regimen', 'dias_laborados',
			'faltas', 'tardanzas', 'sobretiempo_25', 'sobretiempo_35',
			'nocturnas', 'feriados_descansos', 'descuentos_observaciones',
		])
		for row in report['resumen']:
			writer.writerow([
				row['dni'], row['trabajador'], '', '', row['horas_efectivas'] // 480,
				row['faltas'], row['tardanzas_minutos'], row['sobretiempo_25'],
				row['sobretiempo_35'], row['nocturnas'], row['feriados'],
				'',
			])
		data = output.getvalue().encode('utf-8-sig')
		return send_file(io.BytesIO(data), as_attachment=True,
		                 download_name=f'planilla_{period.fecha_inicio}_{period.fecha_fin}.csv',
		                 mimetype='text/csv')

	lines = [
		'PUNTO 29',
		f'Reporte laboral: {period.fecha_inicio.isoformat()} - {period.fecha_fin.isoformat()}',
		f'Sede: {period.id_sede}',
		f'Estado: {period.estado}',
		'',
	]
	for row in report['resumen']:
		lines.append(f"{row['dni']} | {row['trabajador']} | Prog {row['horas_programadas']}m | Efec {row['horas_efectivas']}m")
	lines.extend(['', 'Conformidad del trabajador: __________________', 'Firma: __________________'])
	return send_file(build_pdf(lines),
	                 as_attachment=True,
	                 download_name=f'reporte_{period.fecha_inicio}_{period.fecha_fin}.pdf',
	                 mimetype='application/pdf')


def build_pdf(lines):
	def escape(value):
		return value.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
	content = ['BT', '/F1 10 Tf', '50 800 Td', '18 TL']
	for index, line in enumerate(lines):
		content.append(f'({escape(line)}) Tj')
		if index != len(lines) - 1:
			content.append('T*')
	content.append('ET')
	stream = '\n'.join(content).encode('latin-1', 'replace')
	objects = [
		b'<< /Type /Catalog /Pages 2 0 R >>',
		b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
		b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
		b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream',
		b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
	]
	output = io.BytesIO()
	output.write(b'%PDF-1.4\n')
	offsets = [0]
	for index, obj in enumerate(objects, start=1):
		offsets.append(output.tell())
		output.write(f'{index} 0 obj\n'.encode())
		output.write(obj)
		output.write(b'\nendobj\n')
	xref = output.tell()
	output.write(f'xref\n0 {len(objects) + 1}\n'.encode())
	output.write(b'0000000000 65535 f \n')
	for offset in offsets[1:]:
		output.write(f'{offset:010d} 00000 n \n'.encode())
	output.write(f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode())
	return io.BytesIO(output.getvalue())
