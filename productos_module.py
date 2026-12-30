"""Módulo de rutas para Productos (Catálogo Maestro), Excel .xlsx y APIs de Inventario por Sede."""
from datetime import datetime
from io import BytesIO
import time
import uuid

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from database import (
	db,
	Area,
	AreaSede,
	Categoria,
	EventoSistema,
	InventarioSede,
	Producto,
	Sede,
	Subarea,
	SubareaSede,
	Unidad,
)
from inventario_service import (
	add_master_product_to_sede,
	adjust_site_stock_delta,
	apply_validated_inventario_rows,
	build_inventario_excel,
	build_productos_excel,
	create_category,
	create_unit,
	delete_category,
	delete_unit,
	get_available_master_products_for_sede,
	get_sede_area_subarea_tree,
	get_site_inventory_rows,
	import_productos_excel,
	normalize_fuzzy_key,
	rename_category,
	rename_unit,
	set_site_stock_value,
	update_site_inventory_item,
	upsert_master_product,
	validate_inventario_excel,
)
from operational import is_warehouse

# Almacenamiento temporal en memoria para vistas previas de importación Excel de Inventario
_PENDING_IMPORTS = {}
_PENDING_TTL_SECONDS = 900


def _prune_pending_imports():
	now = time.time()
	expired = [token for token, entry in _PENDING_IMPORTS.items() if now - entry['created'] > _PENDING_TTL_SECONDS]
	for token in expired:
		_PENDING_IMPORTS.pop(token, None)


def _emit_catalog_event(modulo, sede_id=None):
	db.session.add(EventoSistema(
		modulo=modulo,
		id_sede=sede_id,
		id_usuario=current_user.id_usuario if current_user.is_authenticated else None,
		origen=(request.headers.get('X-Client-ID') or '')[:80],
	))


def _resolve_target_sede_id(raw_sede_id=None):
	if current_user.rol_nombre == 'admin_general':
		if raw_sede_id is not None and str(raw_sede_id).strip().isdigit():
			return int(raw_sede_id)
		return current_user.id_sede
	return current_user.id_sede


def register_productos(app, allowed_views, forbidden_redirect):
	@app.route('/productos', methods=['GET'])
	@login_required
	def productos():
		if not current_user.can_view('productos'):
			return forbidden_redirect()

		q = request.args.get('q', '').strip()
		categoria = request.args.get('categoria', '').strip()
		unidad = request.args.get('unidad', '').strip()
		estado = request.args.get('estado', '').strip()

		query = Producto.query
		if categoria:
			query = query.filter(Producto.id_area == categoria)
		if unidad:
			query = query.filter(Producto.unidad == unidad)
		if estado in {'Activo', 'Inactivo'}:
			query = query.filter(Producto.estado == estado)
		all_products = query.order_by(Producto.id_producto.asc()).all()

		if q:
			q_key = normalize_fuzzy_key(q)
			tokens = q_key.split()
			all_products = [
				p for p in all_products
				if all(tok in normalize_fuzzy_key(f'{p.id_producto} {p.nombre_producto} {p.id_area} {p.unidad} {p.estado}') for tok in tokens)
			]

		categorias = Categoria.query.order_by(Categoria.nombre_categoria).all()
		unidades = Unidad.query.order_by(Unidad.nombre_unidad).all()
		category_counts = dict(db.session.query(Producto.id_area, func.count()).group_by(Producto.id_area).all())
		unit_counts = dict(db.session.query(Producto.unidad, func.count()).group_by(Producto.unidad).all())
		total_activos = Producto.query.filter(db.or_(Producto.estado.is_(None), Producto.estado != 'Inactivo')).count()
		total_inactivos = Producto.query.filter(Producto.estado == 'Inactivo').count()

		return render_template(
			'dashboard/productos.html',
			allowed_views=allowed_views(current_user),
			productos=all_products,
			categorias=categorias,
			unidades=unidades,
			category_counts=category_counts,
			unit_counts=unit_counts,
			total_activos=total_activos,
			total_inactivos=total_inactivos,
			selected_q=q,
			selected_categoria=categoria,
			selected_unidad=unidad,
			selected_estado=estado,
			can_edit=current_user.can_write('productos', 'update'),
		)

	@app.get('/productos/plantilla')
	@login_required
	def productos_plantilla():
		if not current_user.can_view('productos'):
			return forbidden_redirect()
		output = build_productos_excel(template_only=True)
		return send_file(
			output,
			as_attachment=True,
			download_name='plantilla_productos_maestro.xlsx',
			mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
		)

	@app.get('/productos/export')
	@login_required
	def productos_export():
		if not current_user.can_view('productos'):
			return forbidden_redirect()
		output = build_productos_excel(template_only=False)
		stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
		return send_file(
			output,
			as_attachment=True,
			download_name=f'productos_maestro_{stamp}.xlsx',
			mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
		)

	@app.post('/productos/import')
	@login_required
	def productos_import():
		if not current_user.can_write('productos', 'update'):
			return jsonify(ok=False, message='Sin permisos para importar productos.'), 403
		file = request.files.get('excel_file')
		if not file or not (file.filename or '').lower().endswith('.xlsx'):
			msg = 'Sube un archivo Excel válido (.xlsx).'
			if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
				return jsonify(ok=False, message=msg, errors=[msg]), 400
			flash(msg, 'error')
			return redirect(url_for('productos'))
		try:
			result = import_productos_excel(BytesIO(file.read()))
		except Exception as exc:
			db.session.rollback()
			msg = f'No se pudo leer el archivo Excel: {exc}'
			if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
				return jsonify(ok=False, message=msg, errors=[msg]), 400
			flash(msg, 'error')
			return redirect(url_for('productos'))
		if not result['ok']:
			db.session.rollback()
			if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
				return jsonify(ok=False, message='El archivo contiene errores. No se guardaron cambios.', errors=result['errors']), 400
			flash('Errores en Excel: ' + '; '.join(result['errors'][:5]), 'error')
			return redirect(url_for('productos'))
		_emit_catalog_event('inventario')
		db.session.commit()
		msg = f"Catálogo maestro actualizado: {result['created']} nuevo(s), {result['updated']} actualizado(s)."
		if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
			return jsonify({**result, 'ok': True, 'message': msg})
		flash(msg, 'ok')
		return redirect(url_for('productos'))

	@app.post('/api/productos/save')
	@login_required
	def api_productos_save():
		if not current_user.can_write('productos', 'update'):
			return jsonify(ok=False, message='Sin permisos para editar el catálogo maestro.'), 403
		payload = request.get_json(silent=True) or request.form
		try:
			product, is_new = upsert_master_product(
				id_producto=payload.get('id_producto', ''),
				nombre_producto=payload.get('nombre_producto', ''),
				categoria=payload.get('categoria') or payload.get('id_area', ''),
				unidad=payload.get('unidad', ''),
				estado=payload.get('estado', 'Activo'),
			)
			_emit_catalog_event('inventario')
			db.session.commit()
			return jsonify(
				ok=True,
				is_new=is_new,
				message='Producto creado en el catálogo maestro.' if is_new else 'Producto maestro actualizado.',
				product={
					'id_producto': product.id_producto,
					'nombre_producto': product.nombre_producto,
					'categoria': product.id_area or '',
					'unidad': product.unidad or '',
					'estado': product.estado or 'Activo',
				},
			)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.post('/api/productos/estado')
	@login_required
	def api_productos_estado():
		if not current_user.can_write('productos', 'update'):
			return jsonify(ok=False, message='Sin permisos.'), 403
		payload = request.get_json(silent=True) or request.form
		pid = str(payload.get('id_producto', '')).strip()
		next_state = str(payload.get('estado', 'Activo')).strip()
		if next_state not in {'Activo', 'Inactivo'}:
			return jsonify(ok=False, message='Estado inválido.'), 400
		product = db.session.get(Producto, pid)
		if not product:
			return jsonify(ok=False, message='Producto no encontrado.'), 404
		product.estado = next_state
		_emit_catalog_event('inventario')
		db.session.commit()
		return jsonify(ok=True, id_producto=pid, estado=next_state, message=f'Producto marcado como {next_state}.')

	@app.post('/api/productos/categorias')
	@login_required
	def api_productos_categorias():
		if not current_user.can_write('productos', 'update'):
			return jsonify(ok=False, message='Sin permisos.'), 403
		payload = request.get_json(silent=True) or request.form
		action = str(payload.get('action', 'create')).strip()
		try:
			if action == 'create':
				cat = create_category(payload.get('nombre', ''))
				message = f'Categoría "{cat.nombre_categoria}" creada.'
				affected = 0
			elif action == 'rename':
				cat, affected = rename_category(payload.get('id_categoria'), payload.get('nombre', ''))
				message = f'Categoría actualizada a "{cat.nombre_categoria}" ({affected} producto(s) propagado(s)).'
			elif action == 'delete':
				removed = delete_category(payload.get('id_categoria'))
				message = f'Categoría "{removed}" eliminada.'
				affected = 0
			else:
				return jsonify(ok=False, message='Acción inválida.'), 400
			_emit_catalog_event('inventario')
			db.session.commit()
			counts = dict(db.session.query(Producto.id_area, func.count()).group_by(Producto.id_area).all())
			items = [
				{'id': c.id_categoria, 'nombre': c.nombre_categoria, 'count': counts.get(c.nombre_categoria, 0)}
				for c in Categoria.query.order_by(Categoria.nombre_categoria).all()
			]
			return jsonify(ok=True, message=message, affected=affected, items=items)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.post('/api/productos/unidades')
	@login_required
	def api_productos_unidades():
		if not current_user.can_write('productos', 'update'):
			return jsonify(ok=False, message='Sin permisos.'), 403
		payload = request.get_json(silent=True) or request.form
		action = str(payload.get('action', 'create')).strip()
		try:
			if action == 'create':
				unit = create_unit(payload.get('nombre', ''))
				message = f'Unidad "{unit.nombre_unidad}" creada.'
				affected = 0
			elif action == 'rename':
				unit, affected = rename_unit(payload.get('id_unidad'), payload.get('nombre', ''))
				message = f'Unidad actualizada a "{unit.nombre_unidad}" ({affected} producto(s) propagado(s)).'
			elif action == 'delete':
				removed = delete_unit(payload.get('id_unidad'))
				message = f'Unidad "{removed}" eliminada.'
				affected = 0
			else:
				return jsonify(ok=False, message='Acción inválida.'), 400
			_emit_catalog_event('inventario')
			db.session.commit()
			counts = dict(db.session.query(Producto.unidad, func.count()).group_by(Producto.unidad).all())
			items = [
				{'id': u.id_unidad, 'nombre': u.nombre_unidad, 'count': counts.get(u.nombre_unidad, 0)}
				for u in Unidad.query.order_by(Unidad.nombre_unidad).all()
			]
			return jsonify(ok=True, message=message, affected=affected, items=items)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.get('/api/ubicaciones/cascada')
	@login_required
	def api_ubicaciones_cascada():
		if not (current_user.can_view('inventario') or current_user.can_view('productos') or current_user.rol_nombre == 'admin_general'):
			abort(403)
		sede_id = request.args.get('id_sede', type=int)
		if current_user.rol_nombre != 'admin_general' and sede_id and sede_id != current_user.id_sede:
			abort(403)
		only_physical = request.args.get('only_physical', '1') != '0'
		tree = get_sede_area_subarea_tree(id_sede=sede_id, only_physical=only_physical)
		return jsonify(ok=True, tree=tree)

	@app.post('/api/inventario/stock-step')
	@login_required
	def api_inventario_stock_step():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para ajustar stock.'), 403
		payload = request.get_json(silent=True) or request.form
		pid = str(payload.get('id_producto', '')).strip()
		target_sede_id = _resolve_target_sede_id(payload.get('id_sede'))
		if not target_sede_id:
			return jsonify(ok=False, message='Selecciona una sede válida.'), 400
		try:
			inv, previous, applied = adjust_site_stock_delta(
				target_sede_id,
				pid,
				payload.get('delta', 0),
				current_user.id_usuario,
				motivo=str(payload.get('motivo') or 'Ajuste rápido inline').strip()[:120],
			)
			_emit_catalog_event('inventario', sede_id=target_sede_id)
			db.session.commit()
			status_map = {'agotado': ('Sin stock', 'danger'), 'critico': ('Crítico', 'warn'), 'normal': ('Abastecido', 'ok')}
			label, css_class = status_map.get(inv.estado_stock, ('Abastecido', 'ok'))
			return jsonify(
				ok=True,
				id_producto=pid,
				id_sede=target_sede_id,
				previous_stock=previous,
				stock_actual=inv.stock_actual,
				applied_delta=applied,
				estado_stock=inv.estado_stock,
				status_label=label,
				status_class=css_class,
				message=f'Stock actualizado: {inv.stock_actual:g}',
			)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.post('/api/inventario/stock-set')
	@login_required
	def api_inventario_stock_set():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para editar stock.'), 403
		payload = request.get_json(silent=True) or request.form
		pid = str(payload.get('id_producto', '')).strip()
		target_sede_id = _resolve_target_sede_id(payload.get('id_sede'))
		if not target_sede_id:
			return jsonify(ok=False, message='Selecciona una sede válida.'), 400
		try:
			inv, previous, applied = set_site_stock_value(
				target_sede_id,
				pid,
				payload.get('stock_actual'),
				current_user.id_usuario,
			)
			_emit_catalog_event('inventario', sede_id=target_sede_id)
			db.session.commit()
			status_map = {'agotado': ('Sin stock', 'danger'), 'critico': ('Crítico', 'warn'), 'normal': ('Abastecido', 'ok')}
			label, css_class = status_map.get(inv.estado_stock, ('Abastecido', 'ok'))
			return jsonify(
				ok=True,
				id_producto=pid,
				id_sede=target_sede_id,
				previous_stock=previous,
				stock_actual=inv.stock_actual,
				applied_delta=applied,
				estado_stock=inv.estado_stock,
				status_label=label,
				status_class=css_class,
				message=f'Stock guardado: {inv.stock_actual:g}',
			)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.get('/api/inventario/productos-disponibles')
	@login_required
	def api_inventario_productos_disponibles():
		if not current_user.can_view('inventario'):
			return jsonify(ok=False, message='Sin permisos.'), 403
		target_sede_id = _resolve_target_sede_id(request.args.get('id_sede'))
		if not target_sede_id:
			return jsonify(ok=False, message='Sede inválida.'), 400
		q = request.args.get('q', '').strip()
		products = get_available_master_products_for_sede(target_sede_id, q=q)
		return jsonify(
			ok=True,
			items=[
				{
					'id_producto': p.id_producto,
					'nombre_producto': p.nombre_producto,
					'categoria': p.id_area or '',
					'unidad': p.unidad or '',
				}
				for p in products
			],
		)

	@app.post('/api/inventario/agregar')
	@login_required
	def api_inventario_agregar():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para agregar productos.'), 403
		payload = request.get_json(silent=True) or request.form
		target_sede_id = _resolve_target_sede_id(payload.get('id_sede'))
		if not target_sede_id:
			return jsonify(ok=False, message='Selecciona una sede válida.'), 400
		try:
			product, inv = add_master_product_to_sede(
				id_sede=target_sede_id,
				id_producto=payload.get('id_producto', ''),
				punto_minimo=payload.get('punto_minimo', 0),
				stock_actual=payload.get('stock_actual', 0),
				user_id=current_user.id_usuario,
			)
			_emit_catalog_event('inventario', sede_id=target_sede_id)
			db.session.commit()
			return jsonify(
				ok=True,
				message=f'"{product.nombre_producto}" agregado a la sede.',
				item={
					'id_producto': product.id_producto,
					'stock_actual': inv.stock_actual,
					'punto_minimo': inv.punto_minimo,
				},
			)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.post('/api/inventario/item')
	@login_required
	def api_inventario_item():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para editar inventario.'), 403
		payload = request.get_json(silent=True) or request.form
		pid = str(payload.get('id_producto', '')).strip()
		target_sede_id = _resolve_target_sede_id(payload.get('id_sede'))
		if not target_sede_id:
			return jsonify(ok=False, message='Sede inválida.'), 400
		try:
			inv = update_site_inventory_item(
				id_sede=target_sede_id,
				id_producto=pid,
				punto_minimo=payload.get('punto_minimo', 0),
				stock_actual=payload.get('stock_actual', 0),
				user_id=current_user.id_usuario,
			)
			_emit_catalog_event('inventario', sede_id=target_sede_id)
			db.session.commit()
			status_map = {'agotado': ('Sin stock', 'danger'), 'critico': ('Crítico', 'warn'), 'normal': ('Abastecido', 'ok')}
			label, css_class = status_map.get(inv.estado_stock, ('Abastecido', 'ok'))
			return jsonify(
				ok=True,
				message='Registro de inventario actualizado.',
				item={
					'id_producto': pid,
					'id_sede': target_sede_id,
					'area': inv.area or '',
					'subarea': inv.subarea or '',
					'punto_minimo': inv.punto_minimo,
					'stock_actual': inv.stock_actual,
					'status_label': label,
					'status_class': css_class,
				},
			)
		except ValueError as exc:
			db.session.rollback()
			return jsonify(ok=False, message=str(exc)), 400

	@app.get('/inventario/plantilla')
	@login_required
	def inventario_plantilla():
		if not current_user.can_view('inventario'):
			return forbidden_redirect()
		target_sede_id = _resolve_target_sede_id(request.args.get('id_sede'))
		sede_obj = db.session.get(Sede, target_sede_id) if target_sede_id else None
		rows = get_site_inventory_rows(target_sede_id) if target_sede_id else []
		output = build_inventario_excel(rows, sede_obj=sede_obj, template_only=True)
		sede_slug = (sede_obj.nombre_sede if sede_obj else 'sede').lower().replace(' ', '_')
		return send_file(
			output,
			as_attachment=True,
			download_name=f'plantilla_inventario_{sede_slug}.xlsx',
			mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
		)

	@app.post('/inventario/import/preview')
	@login_required
	def inventario_import_preview():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para importar inventario.'), 403
		if current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
			return jsonify(ok=False, message='Solo Admin General o Almacén Central pueden importar inventario.'), 403
		file = request.files.get('excel_file')
		if not file or not (file.filename or '').lower().endswith('.xlsx'):
			return jsonify(ok=False, message='Selecciona un archivo Excel válido (.xlsx).'), 400
		target_sede_id = _resolve_target_sede_id(request.form.get('id_sede'))
		try:
			result = validate_inventario_excel(BytesIO(file.read()), target_sede_id=target_sede_id)
		except Exception as exc:
			return jsonify(ok=False, message=f'No se pudo leer el archivo Excel: {exc}'), 400

		_prune_pending_imports()
		token = uuid.uuid4().hex
		_PENDING_IMPORTS[token] = {
			'user_id': current_user.id_usuario,
			'sede_id': target_sede_id,
			'valid_rows': result['valid_rows'],
			'error_rows': result['error_rows'],
			'created': time.time(),
		}
		return jsonify(
			ok=result['ok'],
			token=token,
			total_rows=result['total_rows'],
			valid_count=len(result['valid_rows']),
			error_count=len(result['error_rows']),
			valid_rows=result['valid_rows'],
			error_rows=result['error_rows'],
			errors=result['errors'],
		)

	@app.post('/inventario/import/confirm')
	@login_required
	def inventario_import_confirm():
		if not current_user.can_write('inventario', 'update'):
			return jsonify(ok=False, message='Sin permisos para importar inventario.'), 403
		if current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
			return jsonify(ok=False, message='Sin permisos.'), 403
		payload = request.get_json(silent=True) or request.form
		token = str(payload.get('token', '')).strip()
		_prune_pending_imports()
		entry = _PENDING_IMPORTS.get(token)
		if not entry or entry['user_id'] != current_user.id_usuario:
			return jsonify(ok=False, message='La vista previa expiró. Vuelve a subir el archivo Excel.'), 409
		if entry['error_rows']:
			return jsonify(
				ok=False,
				message='Importación bloqueada: el archivo contiene filas con inconsistencias respecto a Productos.',
				error_count=len(entry['error_rows']),
			), 400
		# Revalidar existencia y exactitud contra Productos justo antes de confirmar
		for row in entry['valid_rows']:
			master = db.session.get(Producto, row['id_producto'])
			if not master or row['producto'] != master.nombre_producto or row['categoria'] != (master.id_area or '') or row['unidad'] != (master.unidad or ''):
				_PENDING_IMPORTS.pop(token, None)
				return jsonify(
					ok=False,
					message=f"Fila {row['row']} · Producto {row['id_producto']}: el catálogo maestro cambió. Vuelve a validar el archivo.",
				), 409
		summary = apply_validated_inventario_rows(entry['valid_rows'], entry['sede_id'], current_user.id_usuario)
		_PENDING_IMPORTS.pop(token, None)
		_emit_catalog_event('inventario', sede_id=entry['sede_id'])
		db.session.commit()
		return jsonify(
			ok=True,
			message=f"Inventario actualizado: {summary['applied']} fila(s) aplicada(s), {summary['added']} agregada(s) a la sede.",
			**summary,
		)

	@app.post('/api/admin/sede-subareas')
	@login_required
	def api_admin_sede_subareas():
		if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
			return jsonify(ok=False, message='Solo Admin General puede configurar sedes, áreas y subáreas.'), 403
		payload = request.get_json(silent=True) or {}
		sede_id = payload.get('id_sede')
		if not str(sede_id).isdigit() or (current_user.rol_nombre != 'admin_general' and int(sede_id) != current_user.id_sede):
			abort(403)
		if not db.session.get(Sede, int(sede_id)):
			abort(404)
		if 'incrementos' in payload:
			import pedidos_service as pedidos
			try:
				values = pedidos.save_site_increments(int(sede_id), payload['incrementos'])
				db.session.commit()
			except (ValueError, AttributeError, TypeError) as exc:
				db.session.rollback()
				return jsonify(ok=False, message=str(exc)), 400
			return jsonify(ok=True, incrementos=values)
		area_id = payload.get('id_area')
		subarea_ids = payload.get('subarea_ids', [])
		if not str(sede_id).isdigit() or not str(area_id).isdigit() or not isinstance(subarea_ids, list):
			return jsonify(ok=False, message='Parámetros inválidos.'), 400
		sede_id, area_id = int(sede_id), int(area_id)
		sede = db.session.get(Sede, sede_id)
		area = db.session.get(Area, area_id)
		if not sede or not area or not area.activo:
			return jsonify(ok=False, message='Sede o área no encontrada.'), 404
		enable_area = bool(payload.get('enable_area', True))

		if not enable_area:
			SubareaSede.query.filter_by(id_sede=sede_id, id_area=area_id).delete(synchronize_session=False)
			AreaSede.query.filter_by(id_sede=sede_id, id_area=area_id).delete(synchronize_session=False)
		else:
			if not db.session.get(AreaSede, (sede_id, area_id)):
				db.session.add(AreaSede(id_sede=sede_id, id_area=area_id))
			valid_subs = {
				s.id_subarea for s in Subarea.query.filter_by(id_area=area_id, activo=True).all()
			}
			chosen = {int(sid) for sid in subarea_ids if str(sid).isdigit() and int(sid) in valid_subs}
			SubareaSede.query.filter_by(id_sede=sede_id, id_area=area_id).delete(synchronize_session=False)
			for sid in sorted(chosen):
				db.session.add(SubareaSede(id_sede=sede_id, id_area=area_id, id_subarea=sid, activo=True))

		from catalog_sync_service import sync_subareas_sede_to_agenda_assignments
		sync_subareas_sede_to_agenda_assignments(db.session, sede_id)
		_emit_catalog_event('ajustes', sede_id=sede_id)
		db.session.commit()
		return jsonify(
			ok=True,
			message=f'Configuración guardada para {sede.nombre_sede} · {area.nombre_area}.',
			tree=get_sede_area_subarea_tree(id_sede=sede_id, only_physical=True),
		)
