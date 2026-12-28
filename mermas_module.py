"""Rutas de Control de Mermas, separadas de app.py."""
from datetime import datetime
from zoneinfo import ZoneInfo
from io import BytesIO
from flask import request, jsonify, render_template, send_file, send_from_directory, abort, url_for
import os
import json
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from database import db, Producto, InventarioSede, Merma, MermaDetalle, CatalogoMerma, Sede, Area, Subarea
from user_management import canonical_shifts
from mermas_service import registrar_merma, personal_real
from documentos_service import HR_ROLES, documentos_merma


def register_mermas(app, _allowed_views, _forbidden_redirect, _get_selected_app_date):
	@app.get('/mermas/controles/<filename>')
	@login_required
	def mermas_controles(filename):
		if not current_user.can_view('mermas'): abort(403)
		folder = {'custom-select.js': 'js', 'custom-select.css': 'css'}.get(filename)
		if not folder: abort(404)
		return send_from_directory(os.path.join(app.root_path, app.template_folder, 'horarios', folder), filename)

	@app.get('/mermas/personal')
	@login_required
	def mermas_personal():
		if not current_user.can_view('mermas'): return jsonify(error='forbidden'), 403
		return jsonify(personal_real(current_user, request.args.get('sede'), request.args.get('turno')))

	@app.get('/mermas/catalogos')
	@login_required
	def mermas_catalogos():
		if not current_user.can_view('mermas'): return jsonify(error='forbidden'), 403
		return jsonify(subareas=[{'id': p.id_subarea, 'areaId': p.id_area, 'nombre': p.nombre_subarea}
			for p in Subarea.query.filter_by(activo=True).order_by(Subarea.nombre_subarea).all()])

	@app.get('/mermas/<int:id_merma>/evidencia')
	@login_required
	def mermas_evidencia(id_merma):
		merma = db.session.get(Merma, id_merma)
		if not merma: abort(404)
		rol = current_user.rol_nombre
		allowed = rol in HR_ROLES or (
			merma.id_sede == current_user.id_sede
			and (current_user.can_view('mermas') or rol in {'admin_sala', 'admin_almacen'})
		)
		if not allowed: abort(403)
		detail = db.session.get(MermaDetalle, id_merma)
		if not detail or not detail.foto: abort(404)
		response = send_file(BytesIO(detail.foto), mimetype=detail.foto_tipo, download_name='evidencia.jpg')
		response.headers['Cache-Control'] = 'private, no-store'
		response.headers['X-Content-Type-Options'] = 'nosniff'
		return response

	@app.route('/mermas/productos', methods=['GET'])
	@login_required
	def mermas_productos():
		if not current_user.can_view('mermas'):
			return jsonify({'error': 'forbidden'}), 403
		sede_id = current_user.id_sede
		if current_user.rol_nombre == 'admin_general' and request.args.get('sede', '').isdigit():
			sede_id = int(request.args['sede'])
		rows = db.session.query(Producto, InventarioSede).outerjoin(
			InventarioSede,
			db.and_(InventarioSede.id_producto == Producto.id_producto, InventarioSede.id_sede == sede_id),
		).filter(Producto.estado != 'Inactivo').order_by(Producto.nombre_producto).all()
		return jsonify([{
			'id': producto.id_producto,
			'name': producto.nombre_producto,
			'unit': producto.unidad or 'unidad',
			'cost': float(producto.costo_unitario or 0),
			'stock': float(inventario.stock_actual if inventario else 0),
		} for producto, inventario in rows])

	@app.route('/mermas', methods=['GET', 'POST'])
	@login_required
	def mermas():
		if not current_user.can_view('mermas'):
			return _forbidden_redirect()
		is_admin_general = current_user.rol_nombre == 'admin_general'
		selected_date = _get_selected_app_date()
		month = selected_date.strftime('%Y-%m')
		target_sede = current_user.id_sede
		target_turno = current_user.id_turno
		if is_admin_general and request.args.get('sede', '').isdigit():
			target_sede = int(request.args['sede'])
		if is_admin_general and request.method == 'POST' and request.form.get('sede', '').isdigit():
			target_sede = int(request.form['sede'])
		if is_admin_general and request.args.get('turno'):
			target_turno = request.args['turno']

		if request.method == 'POST':
			if not current_user.can_write('mermas', 'insert'):
				return jsonify(error='forbidden', message='No tienes permiso para registrar mermas.'), 403
			try:
				merma = registrar_merma(request.form, request.files, current_user)
				return jsonify(ok=True, id=merma.id_merma, message='Merma registrada y stock actualizado.')
			except (ValueError, TypeError, IntegrityError) as error:
				db.session.rollback()
				message = str(error) if not isinstance(error, IntegrityError) else 'Conflicto de registro. Reintenta con la misma selección.'
				return jsonify(ok=False, message=message), 400

		catalogs = {key: [row.nombre for row in CatalogoMerma.query.filter_by(categoria=key, activo=True).order_by(CatalogoMerma.nombre).all()] for key in ('area', 'tipo_merma')}
		if not catalogs['area']:
			catalogs['area'] = []
		if not catalogs['tipo_merma']:
			catalogs['tipo_merma'] = ['Vencido', 'Malogrado', 'Error preparacion', 'Devolucion', 'Quemado']
		catalogs['area'] = [a.nombre_area for a in Area.query.filter_by(activo=True).order_by(Area.nombre_area).all()]
		query = Merma.query.filter_by(mes=month)
		if not is_admin_general:
			query = query.filter_by(id_sede=current_user.id_sede, turno=current_user.id_turno)
		else:
			if request.args.get('sede', '').isdigit(): query = query.filter_by(id_sede=int(request.args['sede']))
			if request.args.get('turno'): query = query.filter_by(turno=request.args['turno'])
		for field in ('turno', 'area', 'tipo_merma'):
			value = request.args.get(field, '').strip()
			if value: query = query.filter(getattr(Merma, field) == value)
		from_date_raw = request.args.get('fecha_desde', '').strip()
		to_date_raw = request.args.get('fecha_hasta', '').strip()
		if from_date_raw:
			try: query = query.filter(Merma.fecha >= datetime.strptime(from_date_raw, '%Y-%m-%d').date())
			except ValueError: pass
		if to_date_raw:
			try: query = query.filter(Merma.fecha <= datetime.strptime(to_date_raw, '%Y-%m-%d').date())
			except ValueError: pass
		history = query.order_by(Merma.fecha.desc(), Merma.id_merma.desc()).all()
		catalogs['responsable'] = [row.nombre for row in CatalogoMerma.query.filter_by(categoria='responsable', activo=True).order_by(CatalogoMerma.nombre).all()]
		details = {d.id_merma: d for d in MermaDetalle.query.filter(MermaDetalle.id_merma.in_([m.id_merma for m in history])).all()}
		return render_template('dashboard/mermas.html', history=history, details=details, detail_people={key: json.loads(value.responsables_json) for key, value in details.items()}, documentos=documentos_merma(history, current_user), areas=Area.query.filter_by(activo=True).order_by(Area.nombre_area).all(), register_date=datetime.now(ZoneInfo('America/Lima')).date().isoformat(), products_url=url_for('mermas_productos', sede=target_sede), catalogs=catalogs, sedes=Sede.query.order_by(Sede.nombre_sede).all(), turnos=canonical_shifts(), target_sede=target_sede, target_turno=target_turno, month=month, is_admin_general=is_admin_general, can_insert=current_user.can_write('mermas', 'insert'), allowed_views=_allowed_views(current_user))
