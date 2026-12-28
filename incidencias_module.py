"""Rutas del módulo de Incidencias con línea de tiempo de proceso."""
import json
import os
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from database import db, Area, Incidencia, IncidenciaDetalle, Sede, Subarea, Turno
from documentos_service import HR_ROLES, documentos_incidencia
from incidencias_service import (
    GRAVEDADES, QUICK_TEXTS, actualizar_incidencia, guardar_tipo_incidencia,
    registrar_incidencia, tipos_incidencia_disponibles,
)
from mermas_service import personal_real
from user_management import canonical_shifts


def register_incidencias(app, _allowed_views, _forbidden_redirect, _get_selected_app_date):
	@app.get('/incidencias/controles/<filename>')
	@login_required
	def incidencias_controles(filename):
		if not current_user.can_view('incidencias'): abort(403)
		folder = {'custom-select.js': 'js', 'custom-select.css': 'css'}.get(filename)
		if not folder: abort(404)
		return send_from_directory(os.path.join(app.root_path, app.template_folder, 'horarios', folder), filename)

	@app.get('/incidencias/personal')
	@login_required
	def incidencias_personal():
		if not current_user.can_view('incidencias'):
			return jsonify(error='forbidden'), 403
		sede_arg = str(request.args.get('sede') or '').strip()
		rows = personal_real(current_user, sede_arg or None, request.args.get('turno'))
		if sede_arg.isdigit():
			rows = [worker for worker in rows if str(worker.get('sedeId')) == sede_arg]
		return jsonify(rows)

	@app.get('/incidencias/catalogos')
	@login_required
	def incidencias_catalogos():
		if not current_user.can_view('incidencias'):
			return jsonify(error='forbidden'), 403
		return jsonify(
			subareas=[{'id': p.id_subarea, 'areaId': p.id_area, 'nombre': p.nombre_subarea}
				for p in Subarea.query.filter_by(activo=True).order_by(Subarea.nombre_subarea).all()],
			tipos=tipos_incidencia_disponibles(),
			gravedades=GRAVEDADES,
			quick_texts=QUICK_TEXTS,
		)

	@app.route('/incidencias/tipos', methods=['POST'])
	@login_required
	def incidencias_guardar_tipo():
		if not current_user.can_view('incidencias'):
			return jsonify(ok=False, error='forbidden', message='No tienes permiso para ver incidencias.'), 403
		if not current_user.can_write('incidencias', 'insert'):
			return jsonify(ok=False, error='forbidden', message='No tienes permiso para registrar incidencias.'), 403
		data = request.get_json(silent=True)
		payload = data if isinstance(data, dict) else request.form
		nombre = payload.get('nombre') or payload.get('tipo') or ''
		try:
			tipo, created = guardar_tipo_incidencia(nombre)
		except ValueError as error:
			return jsonify(ok=False, message=str(error)), 400
		except IntegrityError:
			db.session.rollback()
			return jsonify(ok=False, message='No se pudo guardar el tipo de incidencia. Reintenta.'), 400
		return jsonify(ok=True, tipo=tipo, created=created, tipos=tipos_incidencia_disponibles())

	@app.get('/incidencias/<int:id_incidencia>/evidencia')
	@login_required
	def incidencias_evidencia(id_incidencia):
		row = db.session.get(Incidencia, id_incidencia)
		if not row: abort(404)
		rol = current_user.rol_nombre
		allowed = rol in HR_ROLES or (
			row.id_sede == current_user.id_sede
			and (current_user.can_view('incidencias') or rol in {'admin_sala', 'admin_almacen'})
		)
		if not allowed: abort(403)
		detail = db.session.get(IncidenciaDetalle, id_incidencia)
		if not detail or not detail.foto: abort(404)
		response = send_file(BytesIO(detail.foto), mimetype=detail.foto_tipo or 'image/jpeg', download_name='evidencia.jpg')
		response.headers['Cache-Control'] = 'private, no-store'
		response.headers['X-Content-Type-Options'] = 'nosniff'
		return response

	@app.route('/incidencias', methods=['GET', 'POST'])
	@login_required
	def incidencias():
		if not current_user.can_view('incidencias'):
			return _forbidden_redirect()
		is_admin_general = current_user.rol_nombre == 'admin_general'
		selected_date = _get_selected_app_date()
		month = selected_date.strftime('%Y-%m')
		target_sede = current_user.id_sede
		target_turno = current_user.id_turno or ''
		if is_admin_general and str(request.args.get('sede', '')).isdigit():
			target_sede = int(request.args['sede'])
		if is_admin_general and request.method == 'POST' and str(request.form.get('sede', '')).isdigit():
			target_sede = int(request.form['sede'])
		if is_admin_general and request.args.get('turno'):
			target_turno = request.args['turno']

		if request.method == 'POST':
			if not current_user.can_write('incidencias', 'insert'):
				return jsonify(error='forbidden', message='No tienes permiso para registrar incidencias.'), 403
			try:
				incidencia = registrar_incidencia(request.form, request.files, current_user)
				return jsonify(ok=True, id=incidencia.id_incidencia, message='Incidencia registrada.')
			except (ValueError, TypeError, IntegrityError) as error:
				db.session.rollback()
				message = str(error) if not isinstance(error, IntegrityError) else 'Conflicto de registro. Reintenta con la misma selección.'
				return jsonify(ok=False, message=message), 400

		query = Incidencia.query.filter_by(mes=month)
		if not is_admin_general:
			query = query.filter_by(id_sede=current_user.id_sede)
		elif str(request.args.get('sede', '')).isdigit():
			query = query.filter_by(id_sede=target_sede)
		from_date_raw = request.args.get('fecha_desde', '').strip()
		to_date_raw = request.args.get('fecha_hasta', '').strip()
		if from_date_raw:
			try: query = query.filter(Incidencia.fecha >= datetime.strptime(from_date_raw, '%Y-%m-%d').date())
			except ValueError: pass
		if to_date_raw:
			try: query = query.filter(Incidencia.fecha <= datetime.strptime(to_date_raw, '%Y-%m-%d').date())
			except ValueError: pass
		history = query.order_by(Incidencia.fecha.desc(), Incidencia.id_incidencia.desc()).all()
		ids = [row.id_incidencia for row in history]
		details = {d.id_incidencia: d for d in IncidenciaDetalle.query.filter(IncidenciaDetalle.id_incidencia.in_(ids)).all()} if ids else {}
		documentos = documentos_incidencia(history, current_user)
		return render_template(
			'dashboard/incidencias.html',
			history=history, details=details,
			detail_people={key: json.loads(value.responsables_json) for key, value in details.items()},
			documentos=documentos,
			areas=Area.query.filter_by(activo=True).order_by(Area.nombre_area).all(),
			tipos=tipos_incidencia_disponibles(), gravedades=GRAVEDADES, quick_texts=QUICK_TEXTS,
			sedes=Sede.query.order_by(Sede.nombre_sede).all(),
			turnos=canonical_shifts(),
			target_sede=target_sede, target_turno=target_turno, month=month,
			is_admin_general=is_admin_general,
			can_insert=current_user.can_write('incidencias', 'insert'),
			allowed_views=_allowed_views(current_user),
			register_date=datetime.now(ZoneInfo('America/Lima')).date().isoformat(),
			personal_url=url_for('incidencias_personal', sede=target_sede, turno=target_turno),
			catalogos_url=url_for('incidencias_catalogos'),
		)

	@app.route('/incidencias/<int:id_incidencia>/editar', methods=['POST'])
	@login_required
	def editar_incidencia(id_incidencia):
		if current_user.rol_nombre != 'admin_general':
			return _forbidden_redirect()
		incidencia = db.session.get(Incidencia, id_incidencia)
		if not incidencia:
			return jsonify({'error': 'not_found'}), 404
		try:
			actualizar_incidencia(incidencia, request.form, current_user)
			flash('Incidencia actualizada por Administración General.', 'ok')
		except (ValueError, TypeError, IntegrityError) as error:
			db.session.rollback()
			flash(str(error), 'error')
		return redirect(url_for('incidencias'))
