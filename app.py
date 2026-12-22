import os
import importlib
import json
import base64
import hashlib
import csv
import re
import secrets
import uuid
import hmac
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from user_management import register_users, role_label, can_change_site, can_change_shift, apply_session_scope, valid_password, migrate_user_settings, canonical_shifts
from operational import register_operations, is_warehouse, begin_local_operation, reserve_client_operation, revoke_camera_pairing
from io import BytesIO
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from collections import defaultdict
from math import isfinite
from flask import current_app, g, has_request_context, Flask, abort, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for, session
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from dotenv import load_dotenv
from database_config import database_uri
from arqueo_propinas import resumen_propinas, propina_payload, es_concepto_propina
from sqlalchemy.orm import joinedload
from sqlalchemy import and_, case, or_
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict, CombinedMultiDict
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo

from database import (
	db,
	Sede,
	Rol,
	Turno,
	RecordatorioCierre,
	Categoria,
	Unidad,
	Area,
	AreaSede,
	AreaSedeRol,
	Subarea,
	Usuario,
	Producto,
	InventarioSede,
	ChecklistPedido,
	DetallePedido,
	PlantillaChecklistItem,
	MovimientoInventario,
	ArqueoCaja,
	ArqueoPropina,
	ArqueoCajaHistorial,
	Merma,
	Incidencia,
	CatalogoMerma,
	AgendaAuditoria,
	AgendaPersistencia,
	CuponConsumo,
	AuditoriaCupon,
	Proveedor,
	ProveedorAccesoRapido,
	CatalogoConceptoEgreso,
	CatalogoConceptoIngreso,
	CatalogoDestinoEgreso,
	ArqueoComprobante,
	ArqueoComprobanteLinea,
	ArqueoComprobanteHistorial,
	ArqueoCamaraVinculo,
	EventoSistema,
	OperacionLocal,
)

load_dotenv()

# Inicializar LoginManager global para decoradores y uso antes de create_app
login_manager = LoginManager()
login_manager.login_view = 'login'

DEFAULT_AREAS = {
	'cocina': ['cocina_caliente', 'cocina_fria'],
	'sala': ['sala'],
}
NOMBRES_DIAS_AGENDA = {
	0: 'Domingo', 1: 'Lunes', 2: 'Martes', 3: 'Miércoles', 4: 'Jueves', 5: 'Viernes', 6: 'Sábado',
}
LIMA_TZ = ZoneInfo('America/Lima')
INTERNAL_PROVIDER_DEFAULTS = {
	'movilidad': 'Vale interno',
	'caja': 'Vale interno',
}
EXPENSE_RECEIPT_TYPES = {'Factura', 'Boleta', 'Nota de Venta', 'Sin Comprobante', 'Vale interno'}
ARQUEO_OPENING_ENFORCEMENT_START = date(2026, 12, 10)


def _get_operation_date():
	return datetime.now(LIMA_TZ)


def _lima_utc_day_bounds(operation_date):
	start_lima = datetime.combine(operation_date, datetime.min.time(), tzinfo=LIMA_TZ)
	end_lima = start_lima + timedelta(days=1)
	start_utc = start_lima.astimezone(timezone.utc).replace(tzinfo=None)
	end_utc = end_lima.astimezone(timezone.utc).replace(tzinfo=None)
	return start_utc, end_utc


def _lima_day_filter(column, operation_date):
	"""Match UTC-naive timestamps within a Lima day and legacy local-midnight rows."""
	start_utc, end_utc = _lima_utc_day_bounds(operation_date)
	legacy_local_midnight = datetime.combine(operation_date, datetime.min.time())
	return or_(
		and_(column >= start_utc, column < end_utc, column != legacy_local_midnight + timedelta(days=1)),
		column == legacy_local_midnight,
	)


def _is_lima_day(value, operation_date):
	if value is None:
		return False
	if value.tzinfo is None and value.time() == datetime.min.time():
		return value.date() == operation_date
	if value.tzinfo is None:
		value = value.replace(tzinfo=timezone.utc)
	return value.astimezone(LIMA_TZ).date() == operation_date


def _explicit_operation_date():
	if request.endpoint in {'checklist', 'checklist_batch', 'arqueo', 'arqueo_comprobantes_api', 'arqueo_propinas_api'}:
		return request.args.get('fecha', '')
	return ''


def _get_selected_app_date():
    pinned_date = (request.headers.get('X-Operation-Date') or _explicit_operation_date()).strip()
    if pinned_date:
        try:
            return datetime.strptime(pinned_date, '%Y-%m-%d').date()
        except ValueError:
            abort(400)
    selected_date = session.get('app_date', '').strip()
    if not selected_date:
        operation_date = _get_operation_date().date()
        session['app_date'] = operation_date.strftime('%Y-%m-%d')
        return operation_date
    try:
        return datetime.strptime(selected_date, '%Y-%m-%d').date()
    except ValueError:
        operation_date = _get_operation_date().date()
        session['app_date'] = operation_date.strftime('%Y-%m-%d')
        return operation_date


def _format_peru_datetime(value, include_seconds=False):
    if value is None:
        return ''
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, datetime.min.time())
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    peru_tz = ZoneInfo('America/Lima')
    return dt.astimezone(peru_tz).strftime(
        '%d/%m/%Y %H:%M:%S' if include_seconds else '%d/%m/%Y %H:%M'
    )


def _allowed_views(user):
	view_order = [
		('dashboard', 'Inicio'),
		('inventario', 'Inventario'),
		('movimientos', 'Movimientos'),
		('pedidos', 'Pedidos'),
		('checklist', 'Checklist'),
		('arqueo', 'Arqueo Caja'),
		('mermas', 'Mermas'),
		('incidencias', 'Incidencias'),
		('cupones', 'Validador de cupones'),
		('horarios', 'Gestion de Personal y Horarios'),
		('usuarios', 'Usuarios'),
		('ajustes', 'Ajustes'),
	]
	allowed = [item for item in view_order if user.can_view(item[0])]
	if user.can_view('inventario'):
		insert_index = 1
		for idx, item in enumerate(allowed):
			if item[0] == 'inventario':
				insert_index = idx + 1
				break
		allowed.insert(insert_index, ('inventario_dashboard', 'Dashboard Inventario'))
	return allowed


def _seed_catalogs():
	if Rol.query.count() == 0:
		for name in ['admin_general', 'admin_almacen', 'personal_prod', 'admin_sala', 'cocinero', 'cajera', 'bartender']:
			db.session.add(Rol(nombre_rol=name))

	for name in ['cajera', 'bartender']:
		if not Rol.query.filter_by(nombre_rol=name).first():
			db.session.add(Rol(nombre_rol=name))
	migrate_user_settings()

	# Solo inicializar una instalacion nueva; las sedes existentes las administra el usuario.
	if Sede.query.count() == 0:
		db.session.add(Sede(nombre_sede='Almacen'))

	if Categoria.query.count() == 0:
		for name in ['Carnes', 'Pollos', 'Condimentos', 'Abarrotes', 'Preparados']:
			db.session.add(Categoria(nombre_categoria=name))
	else:
		legacy_categories = ['Cocina', 'Sala', 'Almacen']
		for legacy in legacy_categories:
			if not Producto.query.filter(Producto.id_area == legacy).first():
				legacy_item = Categoria.query.filter_by(nombre_categoria=legacy).first()
				if legacy_item:
					db.session.delete(legacy_item)
		for name in ['Carnes', 'Pollos', 'Condimentos', 'Abarrotes', 'Preparados']:
			if not Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == name.lower()).first():
				db.session.add(Categoria(nombre_categoria=name))

	if Unidad.query.count() == 0:
		for name in ['kg', 'Litro', 'unidad']:
			db.session.add(Unidad(nombre_unidad=name))

	if Area.query.count() == 0:
		for name in ['cocina', 'sala']:
			db.session.add(Area(nombre_area=name))

	db.session.flush()
	cashier = Rol.query.filter_by(nombre_rol='cajera').first()
	site_admin = Rol.query.filter_by(nombre_rol='admin_sala').first()
	if cashier and site_admin:
		for scope in AreaSedeRol.query.filter_by(id_rol=site_admin.id_rol).all():
			if not db.session.get(AreaSedeRol, (scope.id_sede, scope.id_area, cashier.id_rol)):
				db.session.add(AreaSedeRol(id_sede=scope.id_sede, id_area=scope.id_area, id_rol=cashier.id_rol))
	for area_name, subareas in DEFAULT_AREAS.items():
		area = Area.query.filter(db.func.lower(Area.nombre_area) == area_name).first()
		if area:
			for subarea_name in subareas:
				if not Subarea.query.filter_by(id_area=area.id_area, nombre_subarea=subarea_name).first():
					db.session.add(Subarea(id_area=area.id_area, nombre_subarea=subarea_name))

	db.session.commit()

	default_providers = (
		('Tottus', '20508565934', 'Factura'),
		('Plaza Vea', '20100070970', 'Factura'),
		('Makro', '20492092313', 'Factura'),
		('Bodega', '00000000', 'Sin Comprobante'),
	)
	for name, document, receipt_type in default_providers:
		provider = Proveedor.query.filter_by(doc_numero=document).first()
		if provider is None:
			db.session.add(Proveedor(
				nombre_razon_social=name,
				doc_numero=document,
				tipo_comprobante_habitual=receipt_type,
			))
		elif not provider.tipo_comprobante_habitual:
			provider.tipo_comprobante_habitual = receipt_type
	db.session.commit()

	admin_role = Rol.query.filter_by(nombre_rol='admin_general').first()
	main_sede = Sede.query.first()
	na_turno = Turno.query.filter_by(id_turno='NA').first()
	admin_user = Usuario.query.filter_by(username='admin').first()
	if not admin_user and admin_role and main_sede and na_turno:
		db.session.add(
			Usuario(
				id_usuario='admin',
				username='admin',
				password_hash=generate_password_hash('admin1234'),
				id_rol=admin_role.id_rol,
				id_sede=main_sede.id_sede,
				id_turno=na_turno.id_turno,
			)
		)
		db.session.commit()


@login_manager.user_loader
def load_user(user_id):
	user = db.session.get(Usuario, user_id, options=[joinedload(Usuario.rol), joinedload(Usuario.sede), joinedload(Usuario.turno)])
	if user and user.activo:
		return apply_session_scope(user)
	return None


def _forbidden_redirect():
	flash('No tienes permisos para entrar a esta vista.', 'error')
	return redirect(url_for('dashboard'))


def _form_record_id(name, default=None, form=None):
	"""Validate integer primary keys before binding form text to PostgreSQL."""
	value = str((request.form if form is None else form).get(name, default) or '').strip()
	if not re.fullmatch(r'[0-9]{1,10}', value):
		abort(400, description='Identificador invalido. Recarga la pagina e intenta nuevamente.')
	identifier = int(value)
	if not 0 < identifier <= 2147483647:
		abort(400, description='Identificador fuera de rango.')
	return identifier


def _safe_json_list(value):
	if value in (None, '', 'null'):
		return []
	try:
		payload = json.loads(value)
		return payload if isinstance(payload, list) else []
	except (TypeError, ValueError):
		return []


def _stats_for_user(user):
	return {
		'productos': Producto.query.count(),
		'movimientos': MovimientoInventario.query.count(),
		'pedidos': ChecklistPedido.query.count(),
		'arqueos': ArqueoCaja.query.count(),
	}


def _profile_alert_card(user):
	missing = []
	if not (user.nombre_completo or '').strip():
		missing.append('nombre completo')
	if not user.foto_perfil_url:
		missing.append('foto de perfil')
	if not missing:
		return None
	return {
		'title': 'Completa tu perfil',
		'message': 'Falta agregar ' + ' y '.join(missing) + '.',
		'state': 'warn',
		'link': 'perfil',
	}


def _home_alerts_for_user(user, selected_date):
	try:
		target_date = selected_date or _get_operation_date().date()
		alerts = {
			'stock_critico_count': 0,
			'pedidos_pendientes_count': 0,
			'missing_arqueo': False,
			'subtitle': 'Resumen de tareas para hoy segun tu rol.',
			'cards': [],
		}

		stock_query = InventarioSede.query
		if user and user.rol_nombre != 'admin_general':
			stock_query = stock_query.filter(InventarioSede.id_sede == user.id_sede)
		alerts['stock_critico_count'] = stock_query.filter(
			InventarioSede.punto_minimo > 0,
			InventarioSede.stock_actual <= InventarioSede.punto_minimo,
		).count()

		if user and user.can_view('pedidos'):
			pedidos_query = ChecklistPedido.query.filter(
				_lima_day_filter(ChecklistPedido.fecha, target_date),
				ChecklistPedido.estado_general == 'Pendiente',
			)
			if user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'}:
				pedidos_query = pedidos_query.filter(ChecklistPedido.id_sede == user.id_sede)
			alerts['pedidos_pendientes_count'] = pedidos_query.count()

		if user and user.can_view('arqueo'):
			arqueo_query = ArqueoCaja.query.filter(ArqueoCaja.fecha == selected_date)
			if user.rol_nombre != 'admin_general':
				arqueo_query = arqueo_query.filter(
					ArqueoCaja.id_sede == user.id_sede,
					ArqueoCaja.id_turno == user.id_turno,
				)
			alerts['missing_arqueo'] = arqueo_query.count() == 0

		role_name = user.rol_nombre if user else ''
		profile_card = _profile_alert_card(user) if user else None

		if role_name == 'admin_general':
			alerts['subtitle'] = 'Vision global: pendientes de todo el equipo.'
			checklists_pendientes = ChecklistPedido.query.filter(
				_lima_day_filter(ChecklistPedido.fecha, target_date),
				ChecklistPedido.estado_general.in_(['Borrador', 'Pendiente']),
			).count()
			admin_sala_scopes = db.session.query(Usuario.id_sede, Usuario.id_turno).join(
				Rol, Rol.id_rol == Usuario.id_rol
			).filter(
				Rol.nombre_rol == 'admin_sala'
			).distinct().all()
			missing_arqueos_count = 0
			for scope in admin_sala_scopes:
				if ArqueoCaja.query.filter_by(
					fecha=selected_date,
					id_sede=scope.id_sede,
					id_turno=scope.id_turno,
				).first() is None:
					missing_arqueos_count += 1

			alerts['cards'] = [
				{'title': 'Stock critico', 'message': f"Hay {alerts['stock_critico_count']} productos con stock critico.", 'state': 'warn' if alerts['stock_critico_count'] > 0 else 'ok', 'link': 'inventario'},
				{'title': 'Pedidos pendientes', 'message': f"Hay {alerts['pedidos_pendientes_count']} pedidos sin cerrar.", 'state': 'warn' if alerts['pedidos_pendientes_count'] > 0 else 'ok', 'link': 'pedidos'},
				{'title': 'Checklist pendientes', 'message': f"Hay {checklists_pendientes} checklist en borrador o pendiente.", 'state': 'warn' if checklists_pendientes > 0 else 'ok', 'link': 'checklist'},
				{'title': 'Arqueos faltantes', 'message': f"Faltan {missing_arqueos_count} arqueos de admin sala por registrar.", 'state': 'warn' if missing_arqueos_count > 0 else 'ok', 'link': 'arqueo'},
			]
			if profile_card:
				alerts['cards'].append(profile_card)
			return alerts

		if role_name in {'cocinero', 'cocina'}:
			alerts['subtitle'] = 'Tu foco es completar y enviar tu checklist del turno.'
			my_checklist = _checklist_base_query(user, selected_date).order_by(ChecklistPedido.id_pedido.desc()).first()
			checklist_done = bool(my_checklist and my_checklist.estado_general in {'Enviado', 'Finalizado'})
			if my_checklist is None:
				message = 'Aun no creaste tu lista de hoy.'
			elif checklist_done:
				message = f'Tu lista ya fue enviada. Estado: {my_checklist.estado_general}.'
			else:
				message = f"Tu lista aun esta en estado {my_checklist.estado_general}."
			alerts['cards'] = [{'title': 'Checklist de cocina', 'message': message, 'state': 'ok' if checklist_done else 'warn', 'link': 'checklist'}]
			if profile_card:
				alerts['cards'].append(profile_card)
			return alerts

		if role_name == 'admin_sala':
			alerts['subtitle'] = 'Hoy debes completar checklist y registrar arqueo de caja.'
			my_checklist = _checklist_base_query(user, selected_date).order_by(ChecklistPedido.id_pedido.desc()).first()
			checklist_done = bool(my_checklist and my_checklist.estado_general in {'Enviado', 'Finalizado'})
			if my_checklist is None:
				checklist_message = 'Aun no creaste tu checklist del turno.'
			elif checklist_done:
				checklist_message = 'Checklist completado correctamente.'
			else:
				checklist_message = f"Checklist en progreso ({my_checklist.estado_general})."
			arqueo_done = not alerts['missing_arqueo']
			alerts['cards'] = [
				{'title': 'Checklist de sala', 'message': checklist_message, 'state': 'ok' if checklist_done else 'warn', 'link': 'checklist'},
				{'title': 'Arqueo de caja', 'message': 'Arqueo registrado para hoy.' if arqueo_done else 'Falta registrar arqueo de caja hoy.', 'state': 'ok' if arqueo_done else 'warn', 'link': 'arqueo'},
			]
			if profile_card:
				alerts['cards'].append(profile_card)
			return alerts

		if role_name == 'personal_prod':
			alerts['subtitle'] = 'Seguimiento de tu lista de pedidos de produccion.'
			my_pedido = ChecklistPedido.query.filter(
				ChecklistPedido.id_usuario == user.id_usuario,
				_lima_day_filter(ChecklistPedido.fecha, target_date),
			).order_by(ChecklistPedido.id_pedido.desc()).first()
			created = my_pedido is not None
			sent = bool(my_pedido and my_pedido.estado_general in {'Enviado', 'Finalizado'})
			alerts['cards'] = [
				{'title': 'Lista creada', 'message': 'Tu lista de pedidos de hoy ya existe.' if created else 'Todavia no creaste tu lista de pedidos de hoy.', 'state': 'ok' if created else 'warn', 'link': 'pedidos'},
				{'title': 'Lista enviada', 'message': 'Tu lista ya fue enviada a sede.' if sent else 'Aun no enviaste la lista a sede.', 'state': 'ok' if sent else 'warn', 'link': 'pedidos'},
			]
			if profile_card:
				alerts['cards'].append(profile_card)
			return alerts

		alerts['cards'] = [
			{'title': 'Stock bajo', 'message': f"Hay {alerts['stock_critico_count']} productos con stock critico.", 'state': 'warn' if alerts['stock_critico_count'] > 0 else 'ok', 'link': 'inventario'},
			{'title': 'Pedidos pendientes', 'message': f"Tienes {alerts['pedidos_pendientes_count']} pedidos por revisar.", 'state': 'warn' if alerts['pedidos_pendientes_count'] > 0 else 'ok', 'link': 'pedidos'},
		]
		if profile_card:
			alerts['cards'].append(profile_card)
		return alerts
	except Exception:
		current_app.logger.exception('No se pudieron calcular las alertas del panel para el usuario %s.', getattr(user, 'id_usuario', 'desconocido'))
		return {
			'stock_critico_count': 0,
			'pedidos_pendientes_count': 0,
			'missing_arqueo': False,
			'subtitle': 'Resumen de tareas para hoy segun tu rol.',
			'cards': [{'title': 'No se pudo cargar el resumen', 'message': 'Ocurrió un error consultando las tareas pendientes. Recarga la página o contacta a soporte.', 'state': 'warn', 'link': None}],
		}


def _inventory_dashboard_metrics(user, selected_date):
	base_inv = db.session.query(Producto, InventarioSede, Sede).join(
		InventarioSede,
		Producto.id_producto == InventarioSede.id_producto,
	).outerjoin(
		Sede,
		Sede.id_sede == InventarioSede.id_sede,
	)
	if user.rol_nombre != 'admin_general':
		base_inv = base_inv.filter(InventarioSede.id_sede == user.id_sede)

	inventory_rows = base_inv.order_by(Producto.nombre_producto.asc()).all()
	por_acabarse = []
	acabados = []
	abastecidos = 0

	for producto, inv, sede in inventory_rows:
		stock = _safe_float(inv.stock_actual, 0.0)
		minimo = _safe_float(inv.punto_minimo, 0.0)
		if stock <= 0:
			acabados.append((producto, inv, sede))
		elif minimo > 0 and stock <= minimo:
			por_acabarse.append((producto, inv, sede))
		else:
			abastecidos += 1

	period_start = selected_date - timedelta(days=29)
	start_utc, _ = _lima_utc_day_bounds(period_start)
	_, end_utc = _lima_utc_day_bounds(selected_date)
	salidas_query = db.session.query(
		MovimientoInventario.id_producto,
		Producto.nombre_producto,
		db.func.sum(MovimientoInventario.cantidad).label('total_salida'),
	).join(
		Producto,
		Producto.id_producto == MovimientoInventario.id_producto,
	).filter(
		db.func.upper(MovimientoInventario.tipo) == 'SALIDA',
		MovimientoInventario.fecha >= start_utc,
		MovimientoInventario.fecha < end_utc,
	)
	if user.rol_nombre != 'admin_general':
		salidas_query = salidas_query.filter(MovimientoInventario.id_sede == user.id_sede)

	top_salidas = salidas_query.group_by(
		MovimientoInventario.id_producto,
		Producto.nombre_producto,
	).order_by(text('total_salida DESC')).limit(8).all()

	return {
		'kpis': {
			'total_items': len(inventory_rows),
			'por_acabarse': len(por_acabarse),
			'acabados': len(acabados),
			'abastecidos': abastecidos,
		},
		'top_salidas': top_salidas,
		'por_acabarse': por_acabarse[:30],
		'acabados': acabados[:30],
		'chart_top_salidas': {
			'labels': [row.nombre_producto or row.id_producto for row in top_salidas],
			'values': [round(_safe_float(row.total_salida, 0.0), 2) for row in top_salidas],
		},
		'chart_stock': {
			'labels': ['Abastecidos', 'Por acabarse', 'Acabados'],
			'values': [abastecidos, len(por_acabarse), len(acabados)],
		},
	}


def _sync_master_stock_rows():
	"""Materialize shared catalog membership without changing independent stocks."""
	db.session.flush()
	known = {(r.id_sede, r.id_producto) for r in InventarioSede.query.all()}
	products = Producto.query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo')).all()
	for site in Sede.query.all():
		for product in products:
			if (site.id_sede, product.id_producto) not in known:
				db.session.add(InventarioSede(id_sede=site.id_sede, id_producto=product.id_producto, stock_actual=0, punto_minimo=0))


def _inventory_query_for_user(user, q='', categoria='', subarea='', unidad='', area=''):
	query = db.session.query(Producto, InventarioSede, Sede).join(
		InventarioSede,
		Producto.id_producto == InventarioSede.id_producto,
	).join(Sede, Sede.id_sede == InventarioSede.id_sede)

	if user.rol_nombre != 'admin_general':
		query = query.filter(InventarioSede.id_sede == user.id_sede)
	else:
		selected_sede = request.args.get('id_sede', type=int) if request else None
		query = query.filter(InventarioSede.id_sede == (selected_sede or user.id_sede))
	query = query.filter(Producto.estado != 'Inactivo')

	if q:
		like_q = f"%{q}%"
		query = query.filter(
			or_(
				Producto.id_producto.ilike(like_q),
				Producto.nombre_producto.ilike(like_q),
				Producto.id_area.ilike(like_q),
				Producto.area.ilike(like_q),
				Producto.subarea.ilike(like_q),
			)
		)

	if categoria:
		query = query.filter(Producto.id_area == categoria)

	if area:
		query = query.filter(Producto.area == _normalize_area(area))

	if subarea:
		query = query.filter(Producto.subarea == subarea)

	if unidad:
		query = query.filter(Producto.unidad == unidad)

	return query.order_by(Producto.nombre_producto.asc())


def _safe_float(value, default=0.0):
	try:
		return float(value)
	except (TypeError, ValueError):
		return default


def _catalog_keys(value):
	value = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().casefold()
	normalized = re.sub(r'\s+', ' ', value).strip()
	phonetic = re.sub(r'[^a-z0-9]', '', normalized)
	phonetic = phonetic.replace('h', '').replace('ll', 'y').replace('v', 'b')
	phonetic = phonetic.replace('z', 's').replace('c', 's')
	return normalized, phonetic


def _valid_peruvian_document(value):
	return bool(re.fullmatch(r'(?:\d{8}|\d{11})', str(value or '').strip()))


def _read_receipt_upload(upload):
	if not upload or not upload.filename:
		return None
	allowed_types = {
		'.jpg': 'image/jpeg',
		'.jpeg': 'image/jpeg',
		'.png': 'image/png',
		'.webp': 'image/webp',
		'.pdf': 'application/pdf',
	}
	extension = os.path.splitext(upload.filename)[1].lower()
	expected_type = allowed_types.get(extension)
	if not expected_type:
		raise ValueError('Adjunta un archivo JPG, PNG, WEBP o PDF.')
	content = upload.stream.read(8 * 1024 * 1024 + 1)
	if len(content) > 8 * 1024 * 1024:
		raise ValueError('El archivo adjunto supera el máximo de 8 MB.')
	signatures = {
		'image/jpeg': content.startswith(b'\xff\xd8\xff'),
		'image/png': content.startswith(b'\x89PNG\r\n\x1a\n'),
		'image/webp': len(content) >= 12 and content.startswith(b'RIFF') and content[8:12] == b'WEBP',
		'application/pdf': content.startswith(b'%PDF-'),
	}
	if not signatures[expected_type]:
		raise ValueError('El contenido del archivo no coincide con su formato.')
	return content, extension, expected_type


def _comprobante_edit_metadata(items):
	item_ids = [item.id_comprobante for item in items if item and item.id_comprobante]
	if not item_ids:
	    return {}
	rows = db.session.query(ArqueoComprobanteHistorial, Usuario).join(
	    Usuario, Usuario.id_usuario == ArqueoComprobanteHistorial.id_usuario,
	).join(
	    Rol, Rol.id_rol == Usuario.id_rol,
	).filter(
	    ArqueoComprobanteHistorial.id_comprobante.in_(item_ids),
	    ArqueoComprobanteHistorial.accion == 'ACTUALIZADO',
	    Rol.nombre_rol == 'admin_general',
	).order_by(ArqueoComprobanteHistorial.fecha_hora.desc()).all()
	metadata = {}
	for history, actor in rows:
	    if history.id_comprobante in metadata:
	        continue
	    metadata[history.id_comprobante] = {
	        'edited_by': actor.nombre_completo or actor.username or actor.id_usuario,
	        'edited_at': _format_peru_datetime(history.fecha_hora, include_seconds=True),
	    }
	return metadata


def _comprobante_payload(item, edit_metadata=None):
	edit_metadata = edit_metadata or {}
	line_items = [
		{
			'concepto': line.concepto,
			'cantidad_medida': line.cantidad_medida or '',
			'destino_nombre': line.destino_nombre or '',
			'importe': float(line.importe),
		}
		for line in item.lineas
	]
	if item.tipo_movimiento == 'egreso' and not line_items:
		line_items = [{
			'concepto': item.concepto,
			'cantidad_medida': '',
			'importe': float(item.importe),
		}]
	return {
		'id': item.id_comprobante,
		'tipo_movimiento': item.tipo_movimiento,
		'fecha': item.fecha_operacion.isoformat() if item.fecha_operacion else '',
		'tipo_comprobante': item.tipo_comprobante or '',
		'serie_correlativo': item.serie_correlativo or '',
		'concepto': item.concepto,
		'line_items': line_items,
		'proveedor': item.proveedor_nombre or '',
		'proveedor_doc': item.proveedor_doc or '',
		'cliente_doc': item.cliente_doc or '',
		'destino': item.destino_nombre or '',
		'medio_pago': item.medio_pago,
		'numero_operacion': item.numero_operacion or '',
		'importe': float(item.importe),
		'sumado_a_cierre': bool(item.sumado_a_cierre),
		'estado': item.estado or 'activo',
		'comprobante_url': item.comprobante_url or '',
		'creado_en': _format_peru_datetime(item.creado_en),
		'edited_by': edit_metadata.get('edited_by', ''),
		'edited_at': edit_metadata.get('edited_at', ''),
	}


def _apply_dispatch_inventory_delta(id_sede, id_producto, delta, pedido_id, detalle_id):
	if not id_sede or not id_producto or delta == 0:
		return

	row = InventarioSede.query.filter_by(id_sede=id_sede, id_producto=id_producto).with_for_update().first()
	if not row:
		row = InventarioSede(id_sede=id_sede, id_producto=id_producto, stock_actual=0.0, punto_minimo=0.0)
		db.session.add(row)

	stock_actual = _safe_float(row.stock_actual, 0.0)
	stock_change = -delta
	new_stock = stock_actual + stock_change
	if new_stock < 0:
		raise ValueError(f'Stock insuficiente para actualizar pedido. Disponible: {stock_actual:.2f}')

	row.stock_actual = new_stock
	db.session.add(
		MovimientoInventario(
			id_sede=id_sede,
			id_producto=id_producto,
			cantidad=abs(delta),
			tipo='SALIDA' if delta > 0 else 'ENTRADA',
			motivo=f'Pedido #{pedido_id} linea #{detalle_id}',
			fecha=datetime.utcnow(),
			id_usuario=current_user.id_usuario,
		)
	)


def _generate_product_id():
	existing_ids = [row[0] for row in db.session.query(Producto.id_producto).all() if row[0]]
	max_number = 0
	for existing_id in existing_ids:
		match = re.match(r'^PROD(\d+)$', existing_id.strip(), re.IGNORECASE)
		if match:
			max_number = max(max_number, int(match.group(1)))

	next_number = max_number + 1
	while True:
		candidate = f'PROD{next_number:04d}'
		if candidate not in existing_ids:
			return candidate
		next_number += 1


def _parse_gastos_from_form(form_data):
	nombres = form_data.getlist('gasto_nombre[]')
	montos = form_data.getlist('gasto_monto[]')
	tipos = form_data.getlist('gasto_tipo[]')
	gastos = []
	allowed_types = {
		'Productos de cocina faltantes', 'Productos de sala faltantes', 'Comida',
		'Propina', 'Marketing', 'Almacén', 'Otros',
	}
	for index, (nombre, monto_raw) in enumerate(zip(nombres, montos)):
		nombre_limpio = (nombre or '').strip()
		monto = _safe_float(monto_raw, 0.0)
		tipo = (tipos[index] if index < len(tipos) else 'Otros').strip()
		if tipo not in allowed_types:
			tipo = 'Otros'
		if not nombre_limpio and monto <= 0:
			continue
		if monto < 0:
			monto = 0.0
		gastos.append({
			'id': f'gasto-{index + 1}',
			'nombre': nombre_limpio or tipo,
			'tipo': tipo,
			'monto': monto,
			'bloqueado': True,
		})
	return gastos


def _normalizar_gastos_arqueo(gastos):
	"""Asegura que cada gasto tenga un identificador persistente y único."""
	normalizados = []
	ids_vistos = set()
	cambio = False
	for gasto in gastos or []:
		if not isinstance(gasto, dict):
			cambio = True
			continue
		item = dict(gasto)
		item_id = str(item.get('id') or '').strip()
		if not item_id or item_id in ids_vistos:
			item_id = f'gasto-{uuid.uuid4().hex}'
			item['id'] = item_id
			cambio = True
		ids_vistos.add(item_id)
		if 'bloqueado' not in item:
			item['bloqueado'] = True
			cambio = True
		normalizados.append(item)
	return normalizados, cambio


def _cambios_gastos_arqueo(anterior, nuevo):
	"""Devuelve sólo las filas de gastos que realmente cambiaron.

	El historial conserva dos columnas (antes/después), por eso una alta se
	registra como ``[] -> [gasto]``, una edición como ``[antes] -> [después]`` y
	una eliminación como ``[gasto] -> []``.
	"""
	antes_por_id = {str(item.get('id')): item for item in anterior if item.get('id')}
	nuevos_por_id = {str(item.get('id')): item for item in nuevo if item.get('id')}
	antes = []
	despues = []
	for item_id in sorted(set(antes_por_id) | set(nuevos_por_id)):
		valor_anterior = antes_por_id.get(item_id)
		valor_nuevo = nuevos_por_id.get(item_id)
		if valor_anterior == valor_nuevo:
			continue
		if valor_anterior is not None:
			antes.append(valor_anterior)
		if valor_nuevo is not None:
			despues.append(valor_nuevo)
	return antes, despues


def _extract_fields_from_form(form_data):
	fields = {}
	for k in ('monto_inicial', 'pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema', 'observaciones', 'efectivo_entregado', 'efectivo_dejado_caja_real'):
		if k in form_data and form_data.get(k, '').strip() != '':
			fields[k] = form_data.get(k).strip()
	gastos = _parse_gastos_from_form(form_data)
	if gastos:
		fields['gastos'] = gastos
	return fields


def _gasto_has_amount(item):
	try:
		value = float(item.get('monto'))
		return isfinite(value) and value >= 0
	except (TypeError, ValueError):
		return False


def _process_arqueo_save(
	cierre, payload, is_admin_general, current_user, target_sede_id,
	allow_locked_fields=False, can_edit_confirmed_stage=False, commit_changes=True,
):
	fields = payload.get('fields') or {}
	is_autosave = payload.get('event') == 'AUTOGUARDADO_5MIN'
	actor_id = getattr(current_user, 'id_usuario', None) or getattr(current_user, 'get_id', lambda: None)()

	def _audit(campo, anterior, nuevo):
		_audit_arqueo_event_with_user(cierre, 'AUTOGUARDADO_5MIN' if is_autosave else 'GUARDADO_MANUAL', campo, anterior, nuevo, actor_id)

	try:
		locked_fields = set(json.loads(cierre.campos_bloqueados_json or '[]'))
	except (TypeError, ValueError):
		locked_fields = set()

	allowed_numeric = {'monto_inicial', 'pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema'}
	for field in allowed_numeric:
		if field not in fields:
			continue
		raw_value = fields.get(field)
		# Ignorar campos vacíos ('', None) para no bloquearlos ni alterarlos erróneamente
		if raw_value in ('', None):
			continue
		if field in locked_fields and not (
			allow_locked_fields or is_admin_general or can_edit_confirmed_stage
		):
			continue
		old_value = getattr(cierre, field)
		new_value = _safe_float(raw_value, old_value or 0.0)
		setattr(cierre, field, new_value)
		locked_fields.add(field)
		if old_value != new_value:
			_audit(field, old_value, new_value)
		if field == 'venta_sistema':
			cierre.venta_sistema_guardada = True

	if 'observaciones' in fields and ('observaciones' not in locked_fields or allow_locked_fields):
		old_value = cierre.observaciones or ''
		new_value = str(fields.get('observaciones') or '')
		if old_value != new_value:
			cierre.observaciones = new_value
			_audit('observaciones', old_value, new_value)
		locked_fields.add('observaciones')

	audit_enabled = bool(
		cierre.venta_sistema_guardada
		and locked_fields.intersection({'pos_tarjetas', 'yape', 'plin', 'efectivo'})
	)

	if 'efectivo_entregado' in fields and (('efectivo_entregado' not in locked_fields) or allow_locked_fields):
		raw_value = fields.get('efectivo_entregado')
		if raw_value not in ('', None) and (audit_enabled or is_admin_general or can_edit_confirmed_stage):
			old_value = cierre.efectivo_entregado
			cierre.efectivo_entregado = _safe_float(raw_value, old_value or 0.0)
			locked_fields.add('efectivo_entregado')
			if old_value != cierre.efectivo_entregado:
				_audit('efectivo_entregado', old_value, cierre.efectivo_entregado)

	if 'efectivo_dejado_caja_real' in fields and (('efectivo_dejado_caja_real' not in locked_fields) or allow_locked_fields):
		raw_value = fields.get('efectivo_dejado_caja_real')
		if raw_value not in ('', None) and (audit_enabled or is_admin_general or can_edit_confirmed_stage):
			recommended = max(0.0, (cierre.efectivo or 0.0) - (cierre.efectivo_entregado or 0.0))
			old_value = cierre.efectivo_dejado_caja_real
			cierre.efectivo_dejado_caja_recomendado = recommended
			cierre.efectivo_dejado_caja_real = _safe_float(raw_value, old_value or 0.0)
			cierre.diferencia_efectivo_dejado = cierre.efectivo_dejado_caja_real - recommended
			locked_fields.add('efectivo_dejado_caja_real')
			if old_value != cierre.efectivo_dejado_caja_real:
				_audit('efectivo_dejado_caja_real', old_value, cierre.efectivo_dejado_caja_real)

	if 'gastos' in fields:
		incoming = fields.get('gastos') or []
		try:
			current_gastos = json.loads(cierre.gastos_json or '[]')
		except (TypeError, ValueError):
			current_gastos = []
		current_gastos, _ = _normalizar_gastos_arqueo(current_gastos)

		# A partial save is an upsert by stable ID, never a replacement snapshot.
		by_id = {str(item['id']): dict(item) for item in current_gastos}
		for item in incoming:
			item_id = str(item.get('id') or f'gasto-{uuid.uuid4().hex}')
			if item.get('deleted'):
				by_id.pop(item_id, None)
				continue
			by_id[item_id] = {
				'id': item_id, 'tipo': str(item.get('tipo') or 'Otros').strip(),
				'nombre': str(item.get('nombre') or '').strip(),
				'monto': _safe_float(item.get('monto'), 0.0) if _gasto_has_amount(item) else None,
				'bloqueado': False,
			}
		cierre.gastos_json = json.dumps(list(by_id.values()), ensure_ascii=True)
		gastos_antes, gastos_despues = _cambios_gastos_arqueo(current_gastos, list(by_id.values()))
		if gastos_antes or gastos_despues:
			_audit('gastos', gastos_antes, gastos_despues)

	sede_obj = Sede.query.get(target_sede_id)
	expected_base = _safe_float(sede_obj.monto_inicial_base_esperado if sede_obj else 0.0)
	cierre.efectivo_a_entregar = max(0.0, (cierre.efectivo or 0.0) - expected_base)
	res_calc = _calc_cierre_operativo(
		cierre.monto_inicial or 0.0,
		cierre.pos_tarjetas or 0.0,
		cierre.yape or 0.0,
		cierre.plin or 0.0,
		cierre.efectivo or 0.0,
		cierre.venta_sistema or 0.0,
		json.loads(cierre.gastos_json or '[]'),
		gastos_detallados=_detailed_expenses_total(cierre.id_arqueo),
		propinas_pendientes=resumen_propinas(cierre.id_arqueo)['pendiente'],
	)
	cierre.monto_final = res_calc['subtotal']
	cierre.efectivo_dejado_caja_recomendado = max(0.0, (cierre.efectivo or 0.0) - (cierre.efectivo_entregado or 0.0))
	cierre.diferencia_efectivo_dejado = (cierre.efectivo_dejado_caja_real or 0.0) - cierre.efectivo_dejado_caja_recomendado
	cierre.campos_bloqueados_json = json.dumps(sorted(locked_fields))
	gastos_esperados = cierre.gastos_json or '[]'
	if commit_changes:
		db.session.commit()

	# Para Admin General no basta con que el commit no lance excepción: se vuelve
	# a leer el cierre desde la base de datos antes de confirmar el guardado.
	if is_admin_general and commit_changes:
		db.session.expire_all()
		cierre_verificado = db.session.get(ArqueoCaja, cierre.id_arqueo)
		if not cierre_verificado or (cierre_verificado.gastos_json or '[]') != gastos_esperados:
			return {
				'ok': False,
				'message': 'No se pudo confirmar el guardado en la base de datos. No se aplicaron cambios visibles; vuelve a intentarlo.',
			}
		cierre = cierre_verificado

	gastos_final = json.loads(cierre.gastos_json or '[]')
	logs = _historial_arqueo_por_alcance(cierre)
	actors = _audit_actor_map(logs)
	logs_payload = [_audit_log_payload(log, actors) for log in logs]
	audit_enabled = bool(
		cierre.venta_sistema_guardada
		and locked_fields.intersection({'pos_tarjetas', 'yape', 'plin', 'efectivo'})
	)
	return {
		'ok': True,
		'locked_fields': sorted(locked_fields),
		'gastos': gastos_final,
		'seccion_1_guardada': bool(cierre.seccion_1_guardada),
		'venta_sistema_guardada': bool(cierre.venta_sistema_guardada),
		'audit_enabled': audit_enabled,
		'efectivo_entregado_guardado': bool(cierre.efectivo_entregado_guardado),
		'efectivo_dejado_guardado': bool(cierre.efectivo_dejado_guardado),
		'closure_complete': bool(cierre.cerrado_en),
		'resumen': res_calc,
		'logs': logs_payload,
		'message': 'Guardado correctamente.',
	}


def _audit_arqueo(arqueo, accion, valor_anterior, valor_nuevo):
	try:
		actor = current_user.id_usuario if current_user and not current_user.is_anonymous else None
	except Exception:
		actor = None
	return _audit_arqueo_event_with_user(arqueo, 'GUARDADO_MANUAL', accion, valor_anterior, valor_nuevo, actor)


def _audit_arqueo_event(arqueo, tipo_evento, campo, valor_anterior, valor_nuevo):
	try:
		actor = current_user.id_usuario if current_user and not current_user.is_anonymous else None
	except Exception:
		actor = None
	_audit_arqueo_event_with_user(arqueo, tipo_evento, campo, valor_anterior, valor_nuevo, actor)


def _audit_arqueo_event_with_user(arqueo, tipo_evento, campo, valor_anterior, valor_nuevo, actor_id):
	db.session.add(
		ArqueoCajaHistorial(
			id_arqueo=arqueo.id_arqueo,
			usuario_id=actor_id,
			accion=campo,
			tipo_evento=tipo_evento,
			campo_o_seccion_afectada=campo,
			valor_anterior=json.dumps(valor_anterior, ensure_ascii=True, default=str),
			valor_nuevo=json.dumps(valor_nuevo, ensure_ascii=True, default=str),
		)
	)


def _historial_arqueo_por_alcance(cierre, limite=50):
	"""Reúne la auditoría del mismo cierre operativo, incluso con IDs históricos duplicados."""
	if not cierre:
		return []
	query = ArqueoCajaHistorial.query.join(
		ArqueoCaja, ArqueoCaja.id_arqueo == ArqueoCajaHistorial.id_arqueo
	).filter(
		ArqueoCaja.fecha == cierre.fecha,
		ArqueoCaja.id_sede == cierre.id_sede,
		ArqueoCaja.id_turno == cierre.id_turno,
	)
	if current_user.rol_nombre != 'admin_general':
		query = query.filter(ArqueoCaja.id_usuario == current_user.id_usuario)
	return query.order_by(ArqueoCajaHistorial.fecha_hora.desc()).limit(limite).all()


_AUDIT_FIELD_LABELS = {
	'monto_inicial': 'Monto de apertura',
	'pos_tarjetas': 'Tarjeta',
	'yape': 'Yape',
	'plin': 'Plin',
	'efectivo': 'Efectivo contado',
	'venta_sistema': 'Venta del Sistema (Wally / Trinosoft)',
	'observaciones': 'Observaciones',
	'efectivo_entregado': 'Efectivo entregado (real)',
	'efectivo_dejado_caja_real': 'Efectivo en caja',
	'gastos': 'Gastos operativos',
}
_AUDIT_EVENT_LABELS = {
	'GUARDADO_MANUAL': 'Guardado manual',
	'AUTOGUARDADO_5MIN': 'Autoguardado (5 min)',
	'NUEVO_GASTO': 'Nuevo gasto',
	'NUEVO_INGRESO': 'Nuevo ingreso',
	'CIERRE_ENVIADO': 'Cierre enviado',
}
_AUDIT_MONEY_FIELDS = {
	'monto_inicial', 'pos_tarjetas', 'yape', 'plin', 'efectivo',
	'venta_sistema', 'efectivo_entregado', 'efectivo_dejado_caja_real',
}


def _audit_actor_map(logs):
	actor_ids = {log.usuario_id for log in logs if log.usuario_id}
	if not actor_ids:
		return {}
	rows = db.session.query(
		Usuario.id_usuario, Usuario.nombre_completo, Usuario.username, Rol.nombre_rol
	).outerjoin(Rol, Rol.id_rol == Usuario.id_rol).filter(
		Usuario.id_usuario.in_(actor_ids)
	).all()
	return {
		user_id: (
			full_name or username or user_id,
			role_label(role_name),
		)
		for user_id, full_name, username, role_name in rows
	}


def _audit_value_display(value, field, monetary=False):
	try:
		parsed = json.loads(value) if isinstance(value, str) else value
	except (TypeError, ValueError):
		parsed = value
	if parsed is None or parsed == '':
		return '—'
	if monetary or field in _AUDIT_MONEY_FIELDS:
		try:
			return f'S/ {_safe_float(parsed, 0.0):,.2f}'
		except (TypeError, ValueError):
			pass
	if field == 'gastos' and isinstance(parsed, list):
		if not parsed:
			return 'Sin gastos'
		return '; '.join(
			f"{item.get('nombre') or item.get('tipo') or 'Gasto'}: S/ {_safe_float(item.get('monto'), 0.0):,.2f}"
			for item in parsed if isinstance(item, dict)
		) or 'Sin gastos'
	if isinstance(parsed, (dict, list)):
		return json.dumps(parsed, ensure_ascii=False, default=str)
	return str(parsed)


def _audit_log_payload(log, actors):
	field = log.campo_o_seccion_afectada or log.accion or ''
	actor_name, role_name = actors.get(log.usuario_id, ('Usuario desconocido', 'Sin rol'))
	created_at = log.fecha_hora
	if created_at:
		if created_at.tzinfo is None:
			created_at = created_at.replace(tzinfo=timezone.utc)
		created_at = created_at.astimezone(LIMA_TZ)
		date_label = created_at.strftime('%d/%m/%Y - %I:%M:%S %p')
	else:
		date_label = ''
	event = log.tipo_evento or 'GUARDADO_MANUAL'
	return {
		'id': log.id_historial,
		'fecha_hora': date_label,
		'usuario_id': f'{actor_name} — {role_name}',
		'usuario_nombre': actor_name,
		'rol_nombre': role_name,
		'rol_clase': (
			'role-admin-general' if role_name == 'Administrador General'
			else 'role-cashier' if role_name in {'Caja', 'Cajero', 'Cajera', 'Administrador de Sede'}
			else ''
		),
		'tipo_evento': _AUDIT_EVENT_LABELS.get(event, event.replace('_', ' ').title()),
		'campo': _AUDIT_FIELD_LABELS.get(field, field.replace('_', ' ').capitalize()),
		'valor_anterior': _audit_value_display(
			log.valor_anterior, field, event in {'NUEVO_GASTO', 'NUEVO_INGRESO'},
		),
		'valor_nuevo': _audit_value_display(
			log.valor_nuevo, field, event in {'NUEVO_GASTO', 'NUEVO_INGRESO'},
		),
	}


def _detailed_expenses_total(id_arqueo):
	total = db.session.query(db.func.coalesce(db.func.sum(ArqueoComprobante.importe), 0)).join(
		ArqueoCaja, ArqueoCaja.id_arqueo == ArqueoComprobante.id_arqueo,
	).filter(
		ArqueoComprobante.id_arqueo == id_arqueo,
		ArqueoComprobante.fecha_operacion == ArqueoCaja.fecha,
		ArqueoComprobante.tipo_movimiento == 'egreso',
		ArqueoComprobante.estado == 'activo',
	).scalar()
	return _safe_float(total, 0.0)


def _detailed_income_total(id_arqueo):
	total = db.session.query(db.func.coalesce(db.func.sum(ArqueoComprobante.importe), 0)).join(
		ArqueoCaja, ArqueoCaja.id_arqueo == ArqueoComprobante.id_arqueo,
	).filter(
		ArqueoComprobante.id_arqueo == id_arqueo,
		ArqueoComprobante.fecha_operacion == ArqueoCaja.fecha,
		ArqueoComprobante.tipo_movimiento == 'ingreso',
		ArqueoComprobante.estado == 'activo',
	).scalar()
	return _safe_float(total, 0.0)


def _arqueo_has_legacy_progress(cierre):
	if not cierre:
		return False
	return bool(
		cierre.seccion_1_guardada
		or cierre.venta_sistema_guardada
		or cierre.efectivo_entregado_guardado
		or cierre.efectivo_dejado_guardado
		or cierre.cerrado_en
		or any(_safe_float(getattr(cierre, field), 0.0) != 0 for field in (
			'monto_inicial', 'pos_tarjetas', 'yape', 'plin', 'efectivo',
			'venta_sistema', 'efectivo_entregado', 'efectivo_dejado_caja_real',
		))
		or bool((cierre.gastos_json or '').strip() not in {'', '[]'})
		or bool((cierre.observaciones or '').strip())
	)


def _unclosed_arqueo_for_scope(id_sede, id_turno, selected_date, lock=False, owner_id=None):
	query = ArqueoCaja.query.filter(
		ArqueoCaja.id_sede == id_sede,
		ArqueoCaja.id_turno == id_turno,
		ArqueoCaja.fecha >= ARQUEO_OPENING_ENFORCEMENT_START,
		ArqueoCaja.cerrado_en.is_(None),
	)
	if owner_id is not None:
		query = query.filter(ArqueoCaja.id_usuario == owner_id)
	if selected_date is not None:
		query = query.filter(ArqueoCaja.fecha != selected_date)
	query = query.order_by(ArqueoCaja.fecha.asc(), ArqueoCaja.id_arqueo.asc())
	if lock:
		query = query.with_for_update()
	for cierre in query.all():
		if cierre.apertura_confirmada_en or _arqueo_has_legacy_progress(cierre):
			return cierre
	return None


def _camera_session_key():
	csrf = session.get('_csrf_token')
	return hashlib.sha256(csrf.encode()).hexdigest() if csrf else None


def _arqueo_scope(user, values):
	admin = user.rol_nombre == 'admin_general'
	site = str(values.get('sede') or user.id_sede or '').strip()
	shift = str(values.get('turno') or user.id_turno or '').strip()
	if not site.isdigit() or not shift:
		abort(400, description='Selecciona una sede y un turno válidos.')
	site = int(site)
	if not admin and (
		(site != user.id_sede and not can_change_site(user))
		or (shift != user.id_turno and not can_change_shift(user))
	):
		abort(403, description='No tienes permiso para cambiar a esa sede o turno.')
	sede = db.session.get(Sede, site)
	if not sede or not db.session.get(Turno, shift) or (not admin and is_warehouse(sede)):
		abort(403, description='El arqueo no está disponible para esa sede y turno.')
	return site, shift


def _arqueo_readonly(user, closure, day):
	return user.rol_nombre != 'admin_general' and (
		(day < _get_operation_date().date() and not closure)
		or bool(closure and (closure.cerrado_en or closure.id_usuario != user.id_usuario))
	)


def _own_arqueo_history(user, day):
	closure_id = request.args.get('cierre_id', type=int)
	if request.method != 'GET' or not closure_id:
		return None
	closure = db.session.get(ArqueoCaja, closure_id)
	if not closure or closure.fecha != day or (
		user.rol_nombre != 'admin_general' and (closure.id_usuario != user.id_usuario
			or not (closure.cerrado_en or day < _get_operation_date().date()))
	):
		abort(403, description='Ese cierre no está disponible en tu historial.')
	return closure


def _morning_arqueo_blocker(site, shift, day):
	turn = db.session.get(Turno, shift)
	if not turn or not {'tarde', 'noche'}.intersection(map(_slugify, (shift, turn.nombre_turno))):
		return None
	rows = db.session.query(ArqueoCaja, Turno).join(Turno, Turno.id_turno == ArqueoCaja.id_turno).filter(
		ArqueoCaja.id_sede == site, ArqueoCaja.fecha == day, ArqueoCaja.cerrado_en.is_(None),
	).with_for_update(of=ArqueoCaja).all()
	return next((row for row, row_turn in rows if 'manana' in {_slugify(row.id_turno), _slugify(row_turn.nombre_turno)}
		and (row.apertura_confirmada_en or _arqueo_has_legacy_progress(row))), None)


def _can_edit_arqueo_stage(user):
	return user.can_write('arqueo', 'update')


def _arqueo_active_stage(cierre, is_historical=False):
	if cierre:
		if cierre.cerrado_en or cierre.efectivo_dejado_guardado:
			return 4
		if cierre.efectivo_entregado_guardado or cierre.seccion_1_guardada:
			return 3
		if cierre.apertura_confirmada_en or _arqueo_has_legacy_progress(cierre):
			return 2
	return 1


def _arqueo_detail_confirmations(cierre, is_historical=False):
	legacy_operation_confirmed = bool(
		cierre and cierre.cerrado_en
	)
	return {
		'egresos': bool(cierre and (cierre.egresos_detallados_confirmados or legacy_operation_confirmed)),
		'ingresos': bool(cierre and (cierre.ingresos_detallados_confirmados or legacy_operation_confirmed)),
	}


def _arqueo_detail_readiness(cierre, is_historical=False):
	confirmations = _arqueo_detail_confirmations(cierre, is_historical)
	active_kinds = set()
	if cierre:
		active_kinds = {
			row[0] for row in db.session.query(ArqueoComprobante.tipo_movimiento).filter(
				ArqueoComprobante.id_arqueo == cierre.id_arqueo,
				ArqueoComprobante.fecha_operacion == cierre.fecha,
				ArqueoComprobante.estado == 'activo',
			).distinct().all()
		}
	return {
		'egresos': {
			'confirmed': confirmations['egresos'],
			'has_active': 'egreso' in active_kinds,
			'ready': confirmations['egresos'] or 'egreso' not in active_kinds,
		},
		'ingresos': {
			'confirmed': confirmations['ingresos'],
			'has_active': 'ingreso' in active_kinds,
			'ready': confirmations['ingresos'] or 'ingreso' not in active_kinds,
		},
	}


def _arqueo_stage_confirmed(cierre, stage, is_historical=False):
	if not cierre:
		return False
	if stage == 1:
		return bool(cierre.apertura_confirmada_en or _arqueo_has_legacy_progress(cierre))
	if stage == 2:
		return bool(
			cierre.seccion_1_guardada or cierre.efectivo_entregado_guardado
			or cierre.efectivo_dejado_guardado or cierre.cerrado_en
			or cierre.egresos_detallados_confirmados
			or cierre.ingresos_detallados_confirmados
			or (is_historical and _arqueo_active_stage(cierre, True) >= 3)
		)
	if stage == 3:
		return bool(
			cierre.cerrado_en
			or (cierre.efectivo_entregado_guardado and cierre.efectivo_dejado_guardado)
			or (is_historical and _arqueo_active_stage(cierre, True) >= 4)
		)
	if stage == 4:
		return bool(cierre.cerrado_en)
	return False


def _arqueo_fields_stage(fields):
	stage_by_field = {
		'monto_inicial': 1,
		'pos_tarjetas': 2,
		'yape': 2,
		'plin': 2,
		'efectivo': 2,
		'venta_sistema': 2,
		'observaciones': 2,
		'gastos': 2,
		'efectivo_entregado': 3,
		'efectivo_dejado_caja_real': 3,
	}
	stages = set()
	for field in fields:
		stage = stage_by_field.get(field)
		if stage is None:
			return None
		stages.add(stage)
	return stages


def _calc_cierre_operativo(monto_inicial, pos_tarjetas, yape, plin, efectivo, venta_sistema, gastos, gastos_detallados=0.0, propinas_pendientes=0.0):
	total_ingresos = pos_tarjetas + yape + plin + efectivo
	gastos_totales = sum(_safe_float(item.get('monto'), 0.0) for item in (gastos or [])) + _safe_float(gastos_detallados, 0.0)
	subtotal = total_ingresos + gastos_totales - propinas_pendientes
	diferencia = round((subtotal - monto_inicial) - venta_sistema, 2)
	estado_diferencia = 'Cuadre exacto'
	if diferencia > 0:
		estado_diferencia = 'Sobra dinero'
	elif diferencia < 0:
		estado_diferencia = 'Falta dinero'
	return {
		'total_ingresos': total_ingresos,
		'gastos_totales': gastos_totales,
		'subtotal': subtotal,
		'diferencia': diferencia,
		'estado_diferencia': estado_diferencia,
	}


def _slugify(value):
	value = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
	return re.sub(r'[^a-z0-9]+', '_', value.lower()).strip('_')


def _normalize_header(text):
	if text is None:
		return ''
	return str(text).strip().lower().replace(' ', '_')


def _normalize_area(value):
	return str(value or '').strip().lower()


def _normalize_subarea(area, value):
	return str(value or '').strip().lower()


def _get_subareas_for_area(area_name):
	area_name = _normalize_area(area_name)
	if not area_name:
		return []
	if has_request_context() and 'subareas_by_area' in g:
		return g.subareas_by_area.get(area_name, [])
	rows = db.session.query(Area.nombre_area, Subarea.nombre_subarea).join(Subarea, Subarea.id_area == Area.id_area).order_by(Subarea.nombre_subarea).all()
	mapping = defaultdict(list)
	for name, subarea in rows:
		mapping[_normalize_area(name)].append(subarea)
	if has_request_context():
		g.subareas_by_area = mapping
	return mapping.get(area_name, [])


def _category_labels():
	if has_request_context() and 'category_labels' in g:
		return g.category_labels
	labels = {}
	for category in Categoria.query.all():
		labels[category.nombre_categoria.casefold()] = category.nombre_categoria
		labels[str(category.id_categoria)] = category.nombre_categoria
	if has_request_context():
		g.category_labels = labels
	return labels


def _checklist_base_query(user, selected_date=None):
	if not user.id_sede or not user.id_turno:
		return ChecklistPedido.query.filter(text('1=0'))
	query = ChecklistPedido.query.filter(
		ChecklistPedido.id_sede == user.id_sede,
		ChecklistPedido.id_turno == user.id_turno,
	)
	if selected_date is not None:
		query = query.filter(_lima_day_filter(ChecklistPedido.fecha, selected_date))
	return query


def _apply_checklist_quantity(user, selected_date, form, values, check_expected=False):
	"""Quantity taps do not build selectors, catalogs or personal templates."""
	action = form['action']
	if not user.can_write('checklist', 'insert') or (
		action != 'confirm_item' and not (user.can_write('checklist', 'update') or user.rol_nombre == 'cocinero')
	):
		abort(403)
	admin = user.rol_nombre == 'admin_general'
	query = db.session.query(DetallePedido, ChecklistPedido).join(ChecklistPedido, ChecklistPedido.id_pedido == DetallePedido.id_pedido).filter(
		DetallePedido.id_detalle == _form_record_id('id_detalle', form=form),
		_lima_day_filter(ChecklistPedido.fecha, selected_date),
	)
	if not admin:
		query = query.filter(ChecklistPedido.id_sede == user.id_sede, ChecklistPedido.id_turno == user.id_turno, DetallePedido.id_usuario == user.id_usuario)
		if values.get('f_user') and values['f_user'] != user.id_usuario:
			abort(403)
	else:
		if values.get('pedido_id'):
			requested_order = values['pedido_id']
			if not requested_order.isdigit():
				abort(400)
			query = query.filter(ChecklistPedido.id_pedido == int(requested_order))
		if values.get('f_user'):
			query = query.filter(DetallePedido.id_usuario == values['f_user'])
	row = query.with_for_update().first()
	if not row:
		abort(409, description='La línea ya no está disponible en esta lista.')
	if row:
		detail, order = row
		if action != 'confirm_item' and user.rol_nombre == 'cocinero' and _checklist_warehouse_locked(order):
			abort(409, description='Bloqueado por Almacén. La lista está disponible solo para consulta.')
		if action == 'confirm_item':
			if detail.estado_sede == 'Recibido':
				return
			if order.estado_general != 'Enviado' or (detail.cantidad_entregada or 0) <= 0:
				abort(409, description='La línea todavía no se puede confirmar como recibida.')
			try:
				_apply_dispatch_inventory_delta(
					order.id_sede, detail.id_producto, -float(detail.cantidad_entregada),
					detail.id_pedido, detail.id_detalle,
				)
			except ValueError as exc:
				abort(409, description=str(exc))
			detail.estado_sede = 'Recibido'
			_complete_checklist_if_all_received(order)
			order.id_ultimo_usuario = user.id_usuario
			order.actualizado_en = datetime.utcnow()
			return
		if not admin and order.estado_general not in {'Borrador', 'Pendiente'}:
			abort(409, description='La lista ya fue enviada.')
		quantity = max(_safe_float(detail.cantidad_pedida), 0)
		if check_expected and 'expected_qty' in form:
			try:
				expected = float(form['expected_qty'])
			except ValueError:
				abort(400)
			if not isfinite(expected) or abs(quantity - expected) > .0001:
				abort(409, description='La cantidad cambió en otro dispositivo.')
		if action == 'qty_plus':
			quantity += 1
		elif action == 'qty_minus' and quantity > 1:
			quantity -= 1
		elif action == 'qty_clear':
			quantity = 0
		elif action == 'qty_set':
			quantity = max(_safe_float(form.get('cantidad_pedida'), quantity), 0)
		detail.cantidad_pedida = quantity
		order.id_ultimo_usuario = user.id_usuario
		order.actualizado_en = datetime.utcnow()


def _save_checklist_quantity(user, selected_date):
	try:
		_apply_checklist_quantity(user, selected_date, request.form, request.values)
	except HTTPException as exc:
		db.session.rollback()
		if exc.code == 409:
			return jsonify(ok=False, message=exc.description), 409
		raise
	db.session.commit()
	if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
		return ('', 204)
	return redirect(url_for('checklist', tab=request.form.get('next_tab', 'list'), fecha=selected_date.isoformat(), pedido_id=request.values.get('pedido_id'), f_user=request.values.get('f_user')))


def _pedido_turno_label(turno):
	if not turno:
		return ''
	turno_key = _pedido_turno_key(turno)
	if turno_key in {'manana', 'noche'}:
		return {'manana': 'Mañana', 'noche': 'Noche'}[turno_key]
	return turno.nombre_turno


def _pedido_turno_key(turno, fallback_id=''):
	for value in ((turno.nombre_turno if turno else ''), fallback_id, (turno.id_turno if turno else '')):
		key = _slugify(value)
		if 'manana' in key:
			return 'manana'
		if 'noche' in key:
			return 'noche'
	return _slugify((turno.nombre_turno if turno else '') or fallback_id) or 'sin_turno'


def _pedido_status_priority(pedido, item_count):
	if pedido.estado_general in {'Pendiente', 'Enviado'}:
		return 3
	if pedido.estado_general in {'Finalizado', 'Recibido', 'Despachado'}:
		return 2
	if item_count:
		return 2
	return 1 if pedido.estado_general != 'Borrador' else 0


def _pedido_ticket_destination(value):
	key = _slugify(value)
	if key in {'cocina', 'cocina_caliente', 'caliente'}:
		return 'Cal'
	if key in {'salon', 'sala'}:
		return 'Sal'
	if key in {'fria', 'cocina_fria'}:
		return 'Fría'
	if key in {'administracion', 'administrativo'}:
		return 'Adm'
	if key in {'almacen', 'warehouse'}:
		return 'Alm'
	return (str(value or 'Sin área').strip()[:12] or 'Sin área')


def _pedido_ticket_groups(items, sent):
	products = {}
	for detail, product in items:
		requested = max(_safe_float(detail.cantidad_pedida, 0), 0)
		delivered = max(_safe_float(detail.cantidad_entregada, 0), 0)
		quantity = min(delivered, requested) if not sent else delivered
		if sent:
			if quantity <= 0:
				continue
		else:
			quantity = max(requested - delivered, 0)
			if quantity <= 0:
				continue
		category = product.id_area or 'Sin categoría'
		key = (product.id_producto, category.casefold())
		entry = products.setdefault(key, {
			'category': category,
			'name': product.nombre_producto,
			'unit': product.unidad or 'unid',
			'quantity': 0.0,
			'destinations': defaultdict(int),
		})
		entry['quantity'] += quantity
		entry['destinations'][_pedido_ticket_destination(detail.area_destino or product.area)] += 1

	grouped = defaultdict(list)
	for entry in products.values():
		destinations = sorted(entry.pop('destinations').items())
		if len(destinations) == 1 and destinations[0][1] == 1:
			entry['destination_label'] = destinations[0][0]
		else:
			entry['destination_label'] = ' · '.join(
				f'{count} {name}' for name, count in destinations
			)
		grouped[entry['category']].append(entry)

	return [
		{
			'category': category,
			'items': sorted(rows, key=lambda row: row['name'].casefold()),
		}
		for category, rows in sorted(grouped.items(), key=lambda item: item[0].casefold())
	]


def _pedido_ticket_timestamp(value):
	if not value:
		return ''
	dt = value if isinstance(value, datetime) else datetime.combine(value, datetime.min.time())
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=timezone.utc)
	return dt.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%y %I:%M %p').lower()


def _pedido_audit_timestamp(value):
	if not value:
		return ''
	dt = value if isinstance(value, datetime) else datetime.combine(value, datetime.min.time())
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=timezone.utc)
	return dt.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%Y — %I:%M:%S %p')


def _deduplicate_pedido_products(items):
	# Prefer the line that already has fulfillment history.
	best_by_product = {}
	for detail, product in items:
		previous = best_by_product.get(detail.id_producto)
		priority = (detail.estado_sede == 'Recibido', (detail.cantidad_entregada or 0) > 0, detail.id_detalle)
		if previous is None or priority > previous[0]:
			best_by_product[detail.id_producto] = (priority, (detail, product))
	return [item for _, item in best_by_product.values()]


def _checklist_date_error(user, day, writing=False):
	today = _get_operation_date().date()
	if writing and user.rol_nombre in {'admin_sala', 'cocinero'} and day < today:
		order = _get_visible_checklist(user, day)
		if (not order or order.estado_general not in {'Pendiente', 'Enviado'}
			or order.id_sede != user.id_sede or order.id_turno != user.id_turno):
			return 'Las listas de días pasados están disponibles solo para consulta.'
	if user.rol_nombre != 'cocinero' or day <= today:
		return None
	if day > today + timedelta(days=1):
		return 'Aún no puedes hacer pedido para esa fecha. Solo puedes seleccionar hasta mañana.'
	# Tomorrow is independent of previous lists and warehouse confirmation.
	return None


def _checklist_warehouse_locked(order):
	return bool(order and (order.bloqueado_almacen_en or order.estado_general in {'Enviado', 'Finalizado'}))


def _visible_checklist_scope(user, day):
	if user.rol_nombre in {'admin_sala', 'cocinero'} and day and day < _get_operation_date().date():
		query = ChecklistPedido.query.filter(
			_lima_day_filter(ChecklistPedido.fecha, day),
			or_(ChecklistPedido.id_usuario == user.id_usuario, ChecklistPedido.id_pedido.in_(
				db.session.query(DetallePedido.id_pedido).filter(DetallePedido.id_usuario == user.id_usuario)
			)),
		)
	else:
		query = _checklist_base_query(user, day)
	if has_request_context() and request.values.get('pedido_id'):
		query = query.filter(ChecklistPedido.id_pedido == _form_record_id('pedido_id', form=request.values))
	return query


def _get_active_checklist(user, selected_date=None):
	return _visible_checklist_scope(user, selected_date).filter(
		ChecklistPedido.estado_general.in_(['Borrador', 'Pendiente', 'Enviado'])
	).order_by(ChecklistPedido.id_pedido.desc()).first()


def _get_visible_checklist(user, selected_date=None):
	active = _get_active_checklist(user, selected_date)
	if active:
		return active
	return _visible_checklist_scope(user, selected_date).order_by(ChecklistPedido.id_pedido.desc()).first()


def _get_checklist_items(pedido, user=None, include_all=False, target_user_id='', target_area=''):
	if not pedido:
		return []
	cache = g.setdefault('checklist_items', {}) if has_request_context() else {}
	key = (pedido.id_pedido, user.id_usuario if user else None, include_all, target_user_id, target_area)
	if key in cache:
		return cache[key]
	query = db.session.query(DetallePedido, Producto).join(
		Producto, Producto.id_producto == DetallePedido.id_producto
	).filter(
		DetallePedido.id_pedido == pedido.id_pedido
	)
	if not include_all and user is not None:
		effective_user_id = target_user_id or user.id_usuario
		owner_filter = DetallePedido.id_usuario == effective_user_id
		if pedido.id_usuario == effective_user_id:
			owner_filter = or_(owner_filter, DetallePedido.id_usuario.is_(None))
		query = query.filter(owner_filter)
	if include_all and target_user_id:
		query = query.filter(DetallePedido.id_usuario == target_user_id)
	if include_all and target_area:
		query = query.filter(db.func.lower(Producto.area) == target_area.lower())
	# No filtrar los items del pedido por inventario central: los items ya
	# existentes en `DetallePedido` deben seguir mostrándose en "Lista" y
	# "Editar lista" aunque el inventario central cambie. Solo el catálogo
	# (fuente para agregar items) se obtiene desde el inventario central.
	rows = query.order_by(Producto.nombre_producto.asc()).all()

	if rows:
		labels = _category_labels()
		for detail, product in rows:
			product.categoria_display = labels.get((product.id_area or '').casefold(), product.id_area or '')
		rows.sort(key=lambda pair: ((pair[1].categoria_display or '').casefold(), (pair[1].nombre_producto or '').casefold()))

	cache[key] = rows
	return rows


def _attach_request_metadata(rows, fallback_owner):
	owners = {detail.id_usuario or fallback_owner for detail, _ in rows}
	requesters = {
		user_id: (full_name or username or 'Sin usuario', role_name)
		for user_id, full_name, username, role_name in db.session.query(
			Usuario.id_usuario, Usuario.nombre_completo, Usuario.username, Rol.nombre_rol
		).outerjoin(Rol, Rol.id_rol == Usuario.id_rol).filter(Usuario.id_usuario.in_(owners)).all()
	} if owners else {}
	for detail, product in rows:
		requester_name, role_name = requesters.get(detail.id_usuario or fallback_owner, ('Sin usuario', 'Sin rol'))
		detail.solicitante_nombre = requester_name
		detail.rol_solicitante = detail.rol_solicitante or role_name or 'Sin rol'
		detail.area_destino = detail.area_destino or product.area or 'Sin área'


def _get_checklist_catalog(user, q='', id_sede=None):
	query = Producto.query.filter(Producto.estado != 'Inactivo')
	if q:
		like_q = f"%{q}%"
		query = query.filter(
			or_(
				Producto.nombre_producto.ilike(like_q),
				Producto.id_producto.ilike(like_q),
				Producto.id_area.ilike(like_q),
				Producto.area.ilike(like_q),
				Producto.subarea.ilike(like_q),
			)
		)

	preferred_area = _preferred_area_for_user(user)
	productos = query.all()

	labels = _category_labels()
	for product in productos:
		product.categoria_display = labels.get((product.id_area or '').casefold(), product.id_area or '')
	# Ordenar por categoria legible y luego por nombre de producto para que en la
	# interfaz las categorias aparezcan agrupadas.
	def _sort_key(p):
		return ((p.categoria_display or '').lower(), (p.nombre_producto or '').lower())

	if not preferred_area:
		return sorted(productos, key=_sort_key)
	# Si hay preferencia de area, mantenerla como prioridad secundaria
	return sorted(
		productos,
		key=lambda p: (0 if (p.area or '').lower() == preferred_area else 1, _sort_key(p)),
	)


def _preferred_area_for_user(user):
	cache = g.setdefault('preferred_areas', {}) if has_request_context() else {}
	if user.id_sede not in cache:
		rows = db.session.query(AreaSedeRol.id_rol, Area.nombre_area).join(Area, Area.id_area == AreaSedeRol.id_area).filter(AreaSedeRol.id_sede == user.id_sede).order_by(Area.nombre_area).all()
		mapping = {}
		for role_id, name in rows:
			mapping.setdefault(role_id, name)
		cache[user.id_sede] = mapping
	return cache[user.id_sede].get(user.id_rol, _preferred_area_for_role_name(user.rol_nombre))


def _preferred_area_for_role_name(role_name):
	if role_name == 'cocinero':
		return 'cocina'
	if role_name in {'admin_sala', 'cajera', 'bartender'}:
		return 'sala'
	return ''


def _checklist_scope_users(user):
	preferred_area = _preferred_area_for_user(user)
	users = Usuario.query.join(Rol, Rol.id_rol == Usuario.id_rol).filter(
		Usuario.id_sede == user.id_sede,
		Usuario.id_turno == user.id_turno,
	).options(joinedload(Usuario.rol), joinedload(Usuario.sede)).all()
	users = [scope_user for scope_user in users if scope_user.can_view('checklist')]
	if preferred_area:
		users = [scope_user for scope_user in users if _preferred_area_for_user(scope_user) == preferred_area]
	if not users:
		return [user]
	return users


def _template_scope_query(user):
	return PlantillaChecklistItem.query.filter_by(
		id_usuario=user.id_usuario,
		id_sede=user.id_sede,
		id_turno=user.id_turno,
		area=_preferred_area_for_user(user),
	)


def _get_template_product_ids(user):
	return _get_template_product_ids_for_user(user, user.id_usuario)


def _get_template_product_ids_for_user(user, target_user_id):
	target_user_id = (target_user_id or '').strip()
	if not target_user_id:
		return set()
	return {
		id_producto
		for (id_producto,) in PlantillaChecklistItem.query.join(
			Producto, Producto.id_producto == PlantillaChecklistItem.id_producto
		).filter(
			PlantillaChecklistItem.id_usuario == target_user_id,
			PlantillaChecklistItem.id_sede == user.id_sede,
			PlantillaChecklistItem.id_turno == user.id_turno,
			PlantillaChecklistItem.area == _preferred_area_for_user(user),
		).filter(
			or_(Producto.estado.is_(None), Producto.estado == '', Producto.estado == 'Activo')
		).with_entities(PlantillaChecklistItem.id_producto).all()
	}


def _build_template_export_payload(user, target_user_id=None):
	target_user_id = (target_user_id or user.id_usuario or '').strip()
	target_user = db.session.get(Usuario, target_user_id) if target_user_id else user
	items = (
		db.session.query(PlantillaChecklistItem, Producto)
		.join(Producto, Producto.id_producto == PlantillaChecklistItem.id_producto)
		.filter(
			PlantillaChecklistItem.id_usuario == target_user_id,
			PlantillaChecklistItem.id_sede == user.id_sede,
			PlantillaChecklistItem.id_turno == user.id_turno,
			PlantillaChecklistItem.area == _preferred_area_for_user(user),
		)
		.order_by(Producto.nombre_producto.asc())
		.all()
	)
	return {
		'meta': {
			'tipo': 'plantilla_checklist',
			'usuario': target_user.username if target_user else '',
			'id_usuario': target_user_id,
			'id_sede': user.id_sede,
			'id_turno': user.id_turno,
			'area': _preferred_area_for_user(user),
			'exportado_en': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
		},
		'productos': [
			{
				'id_producto': producto.id_producto,
				'nombre_producto': producto.nombre_producto,
				'unidad': producto.unidad or '',
				'area': producto.area or '',
			}
			for _, producto in items
		],
	}


def _normalize_template_import_payload(payload):
	if isinstance(payload, dict):
		products = payload.get('productos') or payload.get('items') or payload.get('products') or []
	else:
		products = payload or []

	product_ids = []
	for item in products:
		if isinstance(item, str):
			candidate = item.strip()
		elif isinstance(item, dict):
			candidate = str(item.get('id_producto') or item.get('producto_id') or item.get('id') or '').strip()
		else:
			candidate = ''
		if candidate:
			product_ids.append(candidate)

	seen = set()
	ordered_unique = []
	for id_producto in product_ids:
		if id_producto in seen:
			continue
		seen.add(id_producto)
		ordered_unique.append(id_producto)
	return ordered_unique


def _replace_template_from_import(user, target_user_id, payload):
	product_ids = _normalize_template_import_payload(payload)
	if not product_ids:
		return {'importados': 0, 'omitidos': 0, 'total': 0}

	target_user = db.session.get(Usuario, target_user_id) if target_user_id else None
	if not target_user:
		target_user = user

	allowed_ids = set(
		row[0]
		for row in db.session.query(Producto.id_producto).filter(
			Producto.id_producto.in_(product_ids),
			or_(Producto.estado.is_(None), Producto.estado == '', Producto.estado == 'Activo'),
		).all()
	)
	PlantillaChecklistItem.query.filter_by(
		id_usuario=target_user.id_usuario,
		id_sede=target_user.id_sede,
		id_turno=target_user.id_turno,
		area=_preferred_area_for_user(target_user),
	).delete(synchronize_session=False)

	importados = 0
	omitidos = 0
	for id_producto in product_ids:
		if id_producto not in allowed_ids:
			omitidos += 1
			continue
		db.session.add(
			PlantillaChecklistItem(
				id_usuario=target_user.id_usuario,
				id_sede=target_user.id_sede,
				id_turno=target_user.id_turno,
				area=_preferred_area_for_user(target_user),
				id_producto=id_producto,
			)
		)
		importados += 1

	return {'importados': importados, 'omitidos': omitidos, 'total': len(product_ids)}


def _sync_checklist_items_with_template(checklist, template_product_ids, user_id):
	if not checklist or checklist.estado_general not in {'Borrador', 'Pendiente'}:
		return

	user_id = (user_id or '').strip()
	if not user_id:
		return

	existing_items = DetallePedido.query.filter(
		DetallePedido.id_pedido == checklist.id_pedido,
		DetallePedido.id_usuario == user_id,
	).all()

	existing_by_product = {item.id_producto: item for item in existing_items}
	missing = set(template_product_ids) - set(existing_by_product)
	areas = dict(db.session.query(Producto.id_producto, Producto.area).filter(Producto.id_producto.in_(missing)).all()) if missing else {}
	role_name = db.session.query(Rol.nombre_rol).join(Usuario, Usuario.id_rol == Rol.id_rol).filter(Usuario.id_usuario == user_id).scalar() if missing else ''
	for id_producto in template_product_ids:
		if id_producto in existing_by_product:
			continue
		db.session.add(
			DetallePedido(
				id_pedido=checklist.id_pedido,
				id_usuario=user_id,
				id_producto=id_producto,
				area_destino=areas.get(id_producto) or '',
				rol_solicitante=role_name or '',
				cantidad_pedida=0.0,
				estado_sede='Pendiente',
			)
		)

	for item in existing_items:
		if item.id_producto in template_product_ids:
			continue
		if item.estado_sede == 'Recibido' or _safe_float(item.cantidad_entregada, 0.0) > 0:
			continue
		db.session.delete(item)


def _sync_open_checklists_with_template(user, selected_date):
	template_product_ids = _get_template_product_ids(user)

	checklist = _consolidate_open_checklists_for_scope(user, selected_date)
	if checklist:
		_sync_checklist_items_with_template(checklist, template_product_ids, user.id_usuario)


def _consolidate_open_checklists_for_scope(user, selected_date):
	"""Reuse the open list for this site, shift and operating date."""
	return _checklist_base_query(user, selected_date).filter(
		ChecklistPedido.estado_general.in_(['Borrador', 'Pendiente', 'Enviado'])
	).order_by(ChecklistPedido.id_pedido.desc()).with_for_update().first()


def _build_checklist_from_template_if_needed(user, selected_date, force_new=False):
	today = _get_operation_date().date()
	if selected_date < today:
		return None

	if user.id_sede and user.id_turno:
		db.session.query(Usuario.id_usuario).filter(
			Usuario.id_sede == user.id_sede,
			Usuario.id_turno == user.id_turno,
		).order_by(Usuario.id_usuario.asc()).with_for_update().all()

	current = _consolidate_open_checklists_for_scope(user, selected_date)
	template_product_ids = _get_template_product_ids(user)
	if not template_product_ids and not force_new:
		return current
	if current:
		if current.estado_general in {'Borrador', 'Pendiente'}:
			_sync_checklist_items_with_template(current, template_product_ids, user.id_usuario)
		return current

	locked = _checklist_base_query(user, selected_date).filter(
		ChecklistPedido.estado_general.in_(['Enviado', 'Finalizado'])
	).first()
	if locked and not force_new:
		return None

	checklist = ChecklistPedido(
		id_sede=user.id_sede,
		id_turno=user.id_turno,
		id_usuario=user.id_usuario,
		fecha=datetime.combine(selected_date, datetime.min.time()),
		creado_en=datetime.utcnow(),
		id_ultimo_usuario=user.id_usuario,
		estado_general='Borrador',
	)
	db.session.add(checklist)
	db.session.flush()
	_sync_checklist_items_with_template(checklist, template_product_ids, user.id_usuario)

	return checklist


def _complete_checklist_if_all_received(pedido):
	if not pedido or pedido.estado_general != 'Enviado':
		return
	pending = DetallePedido.query.filter(
		DetallePedido.id_pedido == pedido.id_pedido,
		DetallePedido.cantidad_entregada > 0,
		DetallePedido.estado_sede != 'Recibido',
	).count()
	if pending == 0:
		pedido.estado_general = 'Finalizado'


def _ensure_inventory_schema(app):
	inspector = inspect(db.engine)
	line_columns = {column['name'] for column in inspector.get_columns('arqueo_comprobante_lineas')}
	if 'destino_nombre' not in line_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_comprobante_lineas ADD COLUMN destino_nombre VARCHAR(60)'))
	provider_columns = {column['name'] for column in inspector.get_columns('proveedores')}
	if 'tipo_comprobante_habitual' not in provider_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE proveedores ADD COLUMN tipo_comprobante_habitual VARCHAR(30)'))
	event_columns = {column['name'] for column in inspector.get_columns('eventos_sistema')}
	if 'origen' not in event_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE eventos_sistema ADD COLUMN origen VARCHAR(80)'))
	columns = {column['name'] for column in inspector.get_columns('productos')}
	if 'unidad' not in columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE productos ADD COLUMN unidad VARCHAR(50)'))
	if 'area' not in columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE productos ADD COLUMN area VARCHAR(20)'))
	if 'costo_unitario' not in columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE productos ADD COLUMN costo_unitario FLOAT DEFAULT 0'))

	detalle_columns = {column['name'] for column in inspector.get_columns('detalle_pedido')}
	for column_name in ('area_destino', 'rol_solicitante'):
		if column_name not in detalle_columns:
			with db.engine.begin() as connection:
				connection.execute(text(f'ALTER TABLE detalle_pedido ADD COLUMN {column_name} VARCHAR(50)'))
	if 'id_usuario' not in detalle_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE detalle_pedido ADD COLUMN id_usuario VARCHAR(50)'))

	arqueo_columns = {column['name'] for column in inspector.get_columns('arqueo_caja')}
	if 'pos_tarjetas' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN pos_tarjetas FLOAT DEFAULT 0'))
	if 'yape' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN yape FLOAT DEFAULT 0'))
	if 'plin' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN plin FLOAT DEFAULT 0'))
	if 'efectivo' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN efectivo FLOAT DEFAULT 0'))
	if 'efectivo_a_entregar' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN efectivo_a_entregar FLOAT DEFAULT 0'))
	if 'venta_sistema' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN venta_sistema FLOAT DEFAULT 0'))
	if 'gastos_json' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text("ALTER TABLE arqueo_caja ADD COLUMN gastos_json TEXT DEFAULT '[]'"))
	if 'efectivo_entregado' not in arqueo_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE arqueo_caja ADD COLUMN efectivo_entregado FLOAT DEFAULT 0'))
	for column_name, column_type in (
		('cerrado_en', 'TIMESTAMP WITHOUT TIME ZONE'),
		('cerrado_por', "VARCHAR(50) REFERENCES usuarios(id_usuario)"),
		('efectivo_dejado_caja_recomendado', 'FLOAT DEFAULT 0'),
		('efectivo_dejado_caja_real', 'FLOAT DEFAULT 0'),
		('diferencia_efectivo_dejado', 'FLOAT DEFAULT 0'),
		('seccion_1_guardada', 'BOOLEAN DEFAULT FALSE'),
		('egresos_detallados_confirmados', 'BOOLEAN DEFAULT FALSE'),
		('ingresos_detallados_confirmados', 'BOOLEAN DEFAULT FALSE'),
		('efectivo_entregado_guardado', 'BOOLEAN DEFAULT FALSE'),
		('efectivo_dejado_guardado', 'BOOLEAN DEFAULT FALSE'),
		('campos_bloqueados_json', "TEXT DEFAULT '[]'"),
		('venta_sistema_guardada', 'BOOLEAN DEFAULT FALSE'),
		('apertura_confirmada_en', 'TIMESTAMP WITHOUT TIME ZONE'),
		('apertura_confirmada_por', "VARCHAR(50) REFERENCES usuarios(id_usuario)"),
		('etapa_edicion', 'INTEGER'),
	):
		if column_name not in arqueo_columns:
			with db.engine.begin() as connection:
				connection.execute(text(f'ALTER TABLE arqueo_caja ADD COLUMN {column_name} {column_type}'))

	if inspect(db.engine).has_table('arqueo_comprobantes'):
		comprobante_columns = {
			column['name'] for column in inspect(db.engine).get_columns('arqueo_comprobantes')
		}
		for column_name, column_type in (
			('id_concepto_ingreso', 'INTEGER REFERENCES catalogo_conceptos_ingreso(id_concepto_ingreso)'),
			('estado', "VARCHAR(12) NOT NULL DEFAULT 'activo'"),
		):
			if column_name not in comprobante_columns:
				with db.engine.begin() as connection:
					connection.execute(text(
						f'ALTER TABLE arqueo_comprobantes ADD COLUMN {column_name} {column_type}'
					))

	historial_columns = {column['name'] for column in inspector.get_columns('arqueo_caja_historial')}
	for column_name, column_type in (
		('tipo_evento', "VARCHAR(30) DEFAULT 'GUARDADO_MANUAL'"),
		('campo_o_seccion_afectada', 'VARCHAR(120)'),
	):
		if column_name not in historial_columns:
			with db.engine.begin() as connection:
				connection.execute(text(f'ALTER TABLE arqueo_caja_historial ADD COLUMN {column_name} {column_type}'))

	# Asegurar columna en tabla sedes para Monto base esperado en caja
	sedes_columns = {column['name'] for column in inspector.get_columns('sedes')}
	if 'monto_inicial_base_esperado' not in sedes_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE sedes ADD COLUMN monto_inicial_base_esperado FLOAT DEFAULT 0'))

	usuario_columns = {column['name'] for column in inspector.get_columns('usuarios')}
	if 'dni' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN dni VARCHAR(20)'))
	if 'fecha_nacimiento' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN fecha_nacimiento DATE'))
	if 'email' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN email VARCHAR(120)'))
	if 'telefono' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN telefono VARCHAR(30)'))
	if 'direccion' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN direccion VARCHAR(180)'))
	if 'bio' not in usuario_columns:
		with db.engine.begin() as connection:
			connection.execute(text('ALTER TABLE usuarios ADD COLUMN bio VARCHAR(240)'))

	additive_columns = {
		'operaciones_locales': {'resultado_id': 'INTEGER'},
		'checklist_pedidos': {
			'bloqueado_almacen_en': 'TIMESTAMP',
			'creado_en': 'TIMESTAMP',
			'actualizado_en': 'TIMESTAMP',
			'id_ultimo_usuario': 'VARCHAR(50) REFERENCES usuarios(id_usuario)',
		},
		'arqueo_camara_vinculos': {
			'pc_nombre': 'VARCHAR(100)', 'movil_nombre': 'VARCHAR(100)',
			'pc_visto_en': 'TIMESTAMP', 'movil_visto_en': 'TIMESTAMP',
			'sesion_pc': 'VARCHAR(64)', 'invitacion_hash': 'VARCHAR(64)', 'token_movil_hash': 'VARCHAR(64)',
			'captura_id': 'VARCHAR(36)', 'fila_id': 'VARCHAR(64)', 'entregada_en': 'TIMESTAMP',
		},
		'usuarios': {
			'foto_perfil_url': 'VARCHAR(500)',
			'nombres': 'VARCHAR(120)',
			'apellidos': 'VARCHAR(120)',
			'subarea': 'VARCHAR(40)',
			'puede_cambiar_turno_sede': 'BOOLEAN NOT NULL DEFAULT FALSE',
			'nombre_completo': 'VARCHAR(120)',
			'activo': 'BOOLEAN NOT NULL DEFAULT TRUE',
			'puede_cambiar_turno': 'BOOLEAN NOT NULL DEFAULT FALSE',
			'puede_cambiar_sede': 'BOOLEAN NOT NULL DEFAULT FALSE',
		},
		'productos': {
			'proveedor_id': 'INTEGER REFERENCES proveedores(id_proveedor)',
		},
		'inventario_sedes': {
			'estado_stock': "VARCHAR(20) NOT NULL DEFAULT 'normal'",
			'ultimo_costo': 'NUMERIC(12, 4) NOT NULL DEFAULT 0',
			'costo_promedio': 'NUMERIC(12, 4) NOT NULL DEFAULT 0',
		},
	}
	for table_name, columns_to_add in additive_columns.items():
		existing_columns = {column['name'] for column in inspect(db.engine).get_columns(table_name)}
		for column_name, column_definition in columns_to_add.items():
			if column_name in existing_columns:
				continue
			if db.engine.dialect.name == 'postgresql':
				statement = f'ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {column_name} {column_definition}'
			else:
				statement = f'ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}'
			with db.engine.begin() as connection:
				connection.execute(text(statement))

	with db.engine.begin() as connection:
		connection.execute(text(
			'CREATE INDEX IF NOT EXISTS ix_arqueo_camara_vinculos_token_movil_hash '
			'ON arqueo_camara_vinculos (token_movil_hash)'
		))
		connection.execute(text(
			'UPDATE checklist_pedidos SET id_ultimo_usuario = id_usuario WHERE id_ultimo_usuario IS NULL'
		))
		if not inspect(db.engine).has_table('recordatorios_cierre'):
			RecordatorioCierre.__table__.create(bind=db.engine)
		connection.execute(text("UPDATE arqueo_caja SET venta_sistema_guardada = TRUE WHERE venta_sistema IS NOT NULL AND venta_sistema != 0 AND venta_sistema_guardada = FALSE"))
		connection.execute(
			text(
				"""
				UPDATE detalle_pedido
				SET id_usuario = (
					SELECT checklist_pedidos.id_usuario
					FROM checklist_pedidos
					WHERE checklist_pedidos.id_pedido = detalle_pedido.id_pedido
				)
				WHERE id_usuario IS NULL
				"""
			)
		)

	if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
		with db.engine.begin() as connection:
			connection.execute(text("UPDATE productos SET unidad = COALESCE(unidad, 'unidad') WHERE unidad IS NULL OR unidad = ''"))
			connection.execute(text("UPDATE productos SET area = COALESCE(NULLIF(area, ''), 'cocina')"))
			connection.execute(text("UPDATE productos SET subarea = 'cocina_caliente' WHERE area = 'cocina' AND (subarea IS NULL OR subarea = '')"))
			connection.execute(text("UPDATE productos SET subarea = 'sala' WHERE area = 'sala' AND (subarea IS NULL OR subarea = '')"))
			connection.execute(text("UPDATE arqueo_caja SET gastos_json = '[]' WHERE gastos_json IS NULL OR gastos_json = ''"))

	# Nunca eliminar arqueos duplicados históricos para crear el índice.
	with db.engine.begin() as connection:
		duplicate_count = connection.execute(text("""
			SELECT COUNT(*) FROM (
				SELECT 1
				FROM arqueo_caja
				WHERE id_sede IS NOT NULL AND id_turno IS NOT NULL AND fecha IS NOT NULL
				GROUP BY id_sede, id_turno, fecha
				HAVING COUNT(*) > 1
			) AS duplicate_scopes
		""")).scalar()
		if duplicate_count:
			app.logger.warning(
				'No se crea uq_arqueo_caja_sede_turno_fecha: hay %s alcances duplicados; se conservan todas las filas.',
				duplicate_count,
			)
		else:
			has_scope_index = any(
				index.get('unique')
				and tuple(index.get('column_names') or ()) == ('id_sede', 'id_turno', 'fecha')
				for index in inspect(connection).get_indexes('arqueo_caja')
			)
			has_scope_constraint = any(
				tuple(constraint.get('column_names') or ()) == ('id_sede', 'id_turno', 'fecha')
				for constraint in inspect(connection).get_unique_constraints('arqueo_caja')
			)
			if not has_scope_index and not has_scope_constraint:
				connection.execute(text(
					'CREATE UNIQUE INDEX IF NOT EXISTS uq_arqueo_caja_sede_turno_fecha '
					'ON arqueo_caja (id_sede, id_turno, fecha)'
				))


def _rename_usuario_id(usuario, new_id):
	"""Cambiar el ID y sus referencias dentro de la transaccion del llamador."""
	db.session.flush()
	old_id = usuario.id_usuario
	users = Usuario.__table__
	values = {column.name: getattr(usuario, column.name) for column in users.columns}
	values['id_usuario'] = new_id
	# Liberar el username unico antes de crear el reemplazo, conservando todo el perfil.
	temporary_username = f'_rename_{uuid.uuid4().hex}'
	while Usuario.query.filter_by(username=temporary_username).first():
		temporary_username = f'_rename_{uuid.uuid4().hex}'
	db.session.execute(users.update().where(users.c.id_usuario == old_id).values(username=temporary_username))
	db.session.execute(users.insert().values(**values))
	# Incluir tambien historiales, mermas, incidencias y agenda, no solo pedidos y caja.
	for table in db.metadata.sorted_tables:
		for foreign_key in table.foreign_keys:
			if foreign_key.target_fullname == 'usuarios.id_usuario':
				column = foreign_key.parent
				db.session.execute(table.update().where(column == old_id).values({column.name: new_id}))
	for model in (OperacionLocal, EventoSistema):
		db.session.execute(model.__table__.update().where(model.id_usuario == old_id).values(id_usuario=new_id))
	db.session.execute(users.delete().where(users.c.id_usuario == old_id))
	db.session.expunge(usuario)
	db.session.expire_all()
	return db.session.get(Usuario, new_id)


COUPON_MODULE = 'cupones'
COUPON_AMOUNTS = {20, 50, 100}
def _coupon_now():
	return datetime.now(LIMA_TZ)


def _coupon_status(coupon, now=None):
	now = now or _coupon_now()
	if coupon.estado == 'usado':
		return 'utilizado'
	if coupon.estado == 'anulado':
		return 'anulado'
	if coupon.fecha_vencimiento < now.date():
		return 'vencido'
	if now.weekday() >= 5:
		return 'fuera_de_horario'
	return 'disponible'


def _coupon_payload(coupon):
	status = _coupon_status(coupon)
	return {
		'codigo': coupon.codigo,
		'monto': coupon.monto,
		'fecha_vencimiento': coupon.fecha_vencimiento.isoformat(),
		'estado': status,
		'estado_almacenado': coupon.estado,
		'utilizado_en': _format_peru_datetime(coupon.utilizado_en) if coupon.utilizado_en else '',
		'utilizado_por': coupon.utilizado_por or '',
	}


def _decode_coupon_image(file_storage):
	try:
		from PIL import Image, ImageEnhance, ImageOps
		import zxingcpp
	except ImportError as exc:
		raise ValueError('El lector de imágenes no está disponible en este servidor.') from exc

	raw = file_storage.read(16 * 1024 * 1024 + 1)
	if len(raw) > 16 * 1024 * 1024:
		raise ValueError('La imagen supera el límite de 16 MB.')
	try:
		image = Image.open(BytesIO(raw))
		image = ImageOps.exif_transpose(image)
		if image.width * image.height > 24_000_000:
			raise ValueError('La imagen supera el límite de 24 megapíxeles.')
		if image.mode in ('RGBA', 'LA'):
			background = Image.new('RGB', image.size, 'white')
			background.paste(image, mask=image.getchannel('A'))
			image = background
		else:
			image = image.convert('RGB')
	except ValueError:
		raise
	except Exception as exc:
		raise ValueError('El archivo no es una imagen válida.') from exc

	images = [image, ImageOps.grayscale(image)]
	if image.width > 2600 or image.height > 2600:
		scale = min(2600 / image.width, 2600 / image.height)
		small = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))))
	else:
		small = image
	gray = ImageOps.grayscale(small)
	gray = ImageEnhance.Contrast(gray).enhance(1.7)
	images.append(gray)
	band_height = max(1, int(small.height * 0.4))
	for offset in (0, .2, .4, .6):
		top = min(int(small.height * offset), max(0, small.height - band_height))
		band = gray.crop((0, top, small.width, min(small.height, top + band_height)))
		images.append(band.resize((band.width * 2, band.height * 2)))

	results = set()
	for candidate in images:
		try:
			codes = zxingcpp.read_barcodes(
				candidate,
				formats=zxingcpp.BarcodeFormat.Code128,
				try_rotate=True,
				try_downscale=True,
				try_invert=True,
			)
		except Exception:
			continue
		for code in codes:
			value = (getattr(code, 'text', '') or '').strip()
			if 1 <= len(value) <= 100:
				results.add(value)
	if len(results) > 1:
		raise ValueError('Se detectaron varios códigos. Carga una imagen con un solo cupón.')
	if not results:
		raise ValueError('No se encontró un código CODE128 en la imagen.')
	return next(iter(results))


def create_app():
	app = Flask(__name__)
	with open(os.path.join(app.root_path, 'VERSION'), encoding='utf-8') as version_file:
		app_version = version_file.read().strip()
		app.jinja_env.globals['app_version'] = app_version

	is_production = bool(
		os.environ.get('RAILWAY_ENVIRONMENT')
		or os.environ.get('RENDER')
		or os.environ.get('FLASK_ENV') == 'production'
		or os.environ.get('PRODUCTION')
	)
	database_url_value = os.environ.get('DATABASE_URL')
	if is_production and not (database_url_value or '').strip():
		raise RuntimeError('DATABASE_URL is required in production; configure Railway PostgreSQL.')

	# Usar psycopg 3, declarado en requirements.txt, para PostgreSQL.
	database_url = database_uri(database_url_value)
	if is_production and not database_url.startswith('postgresql+psycopg://'):
		raise RuntimeError('A PostgreSQL DATABASE_URL is required in production.')

	# Fallback local para desarrollo cuando no existe DATABASE_URL
	app.config['SQLALCHEMY_DATABASE_URI'] = database_url or 'sqlite:///mi_app.db'
	app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
	app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 300}
	# En producción las plantillas permanecen compiladas entre solicitudes.
	app.config['TEMPLATES_AUTO_RELOAD'] = not is_production
	app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400
	asset_version = str(max((os.path.getmtime(os.path.join(root, name)) for root, _, names in os.walk(app.static_folder) for name in names), default=0))
	app.jinja_env.globals['asset_version'] = asset_version
	cache_build_id = os.environ.get('RAILWAY_GIT_COMMIT_SHA') or asset_version
	cache_build_id = re.sub(r'[^A-Za-z0-9._-]', '-', cache_build_id)
	app.config['P29_CACHE_VERSION'] = f'punto29-v{app_version}-{cache_build_id}'

	@app.url_defaults
	def version_static_assets(endpoint, values):
		if endpoint == 'static':
			values['v'] = asset_version

	secret_key = os.environ.get('SECRET_KEY')
	if not secret_key:
		if is_production:
			raise RuntimeError('SECRET_KEY environment variable is required in production!')
		secret_key = 'dev_key_punto29_' + secrets.token_hex(16)
	app.config['SECRET_KEY'] = secret_key

	if is_production:
		from storage_drive import DriveConfigurationError, validate_configuration
		try:
			validate_configuration()
		except DriveConfigurationError as exc:
			raise RuntimeError(
				'Configure GOOGLE_DRIVE_FOLDER_ID and either the Google Drive OAuth variables '
				'or GOOGLE_SERVICE_ACCOUNT_JSON with valid credentials in production.'
			) from exc

	try:
		session_lifetime_days = int(os.environ.get('SESSION_LIFETIME_DAYS', '7'))
		if session_lifetime_days < 1:
			raise ValueError
	except ValueError as exc:
		raise RuntimeError('SESSION_LIFETIME_DAYS must be a positive integer.') from exc
	app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=session_lifetime_days)
	app.config['REMEMBER_COOKIE_REFRESH_EACH_REQUEST'] = True
	app.config['REMEMBER_COOKIE_HTTPONLY'] = True
	app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
	app.config['REMEMBER_COOKIE_SECURE'] = is_production
	app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=session_lifetime_days)
	app.config['SESSION_COOKIE_HTTPONLY'] = True
	app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
	app.config['SESSION_COOKIE_SECURE'] = is_production
	app.jinja_env.filters['peru_datetime'] = _format_peru_datetime
	app.jinja_env.globals['_coupon_status'] = _coupon_status

	def _get_csrf_token():
		if '_csrf_token' not in session:
			session['_csrf_token'] = secrets.token_hex(32)
		return session['_csrf_token']

	app.jinja_env.globals['csrf_token'] = _get_csrf_token

	@app.before_request
	def csrf_protect():
		if request.endpoint in {'login', 'api_login', 'subir_foto_camara_arqueo', 'emparejar_camara_arqueo'}:
			return
		if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
			token = (
				request.headers.get('X-CSRFToken')
				or request.headers.get('X-CSRF-Token')
				or request.form.get('csrf_token')
			)
			if not token and request.is_json:
				payload = request.get_json(silent=True) or {}
				if isinstance(payload, dict):
					token = payload.get('csrf_token')
			expected = session.get('_csrf_token')
			if not expected or not token or not hmac.compare_digest(str(token), str(expected)):
				if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
					return jsonify({'ok': False, 'error': 'csrf_error', 'message': 'Token CSRF inválido o expirado. Recarga la página.'}), 403
				flash('Sesión o token de seguridad inválido. Por favor intenta de nuevo.', 'error')
				return redirect(request.referrer or url_for('dashboard'))

	register_operations(app, _get_csrf_token)
	register_users(app, _rename_usuario_id, _allowed_views)

	@app.after_request
	def disable_browser_cache(response):
		if request.endpoint == 'static':
			response.headers['Cache-Control'] = 'public, max-age=86400'
			return response
		if request.endpoint in {'service_worker', 'manifest'}:
			response.headers['Cache-Control'] = 'no-cache'
			return response
		if (
			request.endpoint in {'drive_file_view', 'profile_file_view'}
			and response.status_code == 200
			and response.headers.get('Cache-Control') == 'private, max-age=86400'
		):
			return response
		if current_user.is_authenticated:
			response.headers['X-App-User'] = current_user.id_usuario
			response.headers['X-App-Date'] = _explicit_operation_date() or session.get('app_date', '')
		response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
		response.headers['Pragma'] = 'no-cache'
		response.headers['Expires'] = '0'
		return response

	db.init_app(app)
	login_manager.init_app(app)

	with app.app_context():
		db.create_all()
		_ensure_inventory_schema(app)
		_seed_catalogs()
		_sync_master_stock_rows()
		db.session.commit()
		print('Base de datos vinculada y tablas creadas.')

	@app.get('/health')
	def health():
		try:
			db.session.execute(text('SELECT 1'))
			return jsonify({'ok': True})
		except Exception:
			db.session.rollback()
			return jsonify({'ok': False}), 503

	@app.route('/')
	def index():
		if current_user.is_authenticated:
			return redirect(url_for('dashboard'))
		return redirect(url_for('login'))

	@app.get('/politica-de-privacidad')
	def privacy_policy():
		return render_template('privacy_policy.html')

	def google_drive_oauth_settings():
		client_id = os.environ.get('GOOGLE_DRIVE_OAUTH_CLIENT_ID', '').strip()
		client_secret = os.environ.get('GOOGLE_DRIVE_OAUTH_CLIENT_SECRET', '').strip()
		redirect_uri = os.environ.get('GOOGLE_DRIVE_OAUTH_REDIRECT_URI', '').strip()
		if not client_id or not client_secret:
			abort(503, description='Configura las credenciales OAuth de Google Drive en Railway.')
		if not redirect_uri:
			if is_production:
				abort(503, description='Configura GOOGLE_DRIVE_OAUTH_REDIRECT_URI en Railway.')
			redirect_uri = url_for('google_drive_oauth_callback', _external=True)
		parsed_redirect = urlsplit(redirect_uri)
		if (
			parsed_redirect.scheme != 'https'
			or not parsed_redirect.netloc
			or parsed_redirect.path != url_for('google_drive_oauth_callback')
			or parsed_redirect.query
			or parsed_redirect.fragment
		):
			abort(503, description='GOOGLE_DRIVE_OAUTH_REDIRECT_URI no coincide con la ruta OAuth.')
		return client_id, client_secret, redirect_uri

	def google_drive_oauth_admin():
		if current_user.rol_nombre != 'admin_general':
			abort(403)

	@app.get('/admin/google-drive/oauth/authorize')
	@login_required
	def google_drive_oauth_authorize():
		google_drive_oauth_admin()
		client_id, _, redirect_uri = google_drive_oauth_settings()
		state = secrets.token_urlsafe(32)
		session['google_drive_oauth_state'] = state
		session['google_drive_oauth_user'] = str(current_user.get_id())
		authorization_url = 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
			'client_id': client_id,
			'redirect_uri': redirect_uri,
			'response_type': 'code',
			'scope': 'https://www.googleapis.com/auth/drive',
			'access_type': 'offline',
			'prompt': 'consent',
			'state': state,
		})
		response = redirect(authorization_url)
		response.headers['Cache-Control'] = 'no-store'
		response.headers['Referrer-Policy'] = 'no-referrer'
		return response

	@app.get('/admin/google-drive/oauth/callback')
	@login_required
	def google_drive_oauth_callback():
		google_drive_oauth_admin()
		expected_state = session.pop('google_drive_oauth_state', None)
		started_by = session.pop('google_drive_oauth_user', None)
		return_to = request.args.get('state', '')
		if (
			not isinstance(expected_state, str)
			or not isinstance(started_by, str)
			or started_by != str(current_user.get_id())
			or not return_to
			or not hmac.compare_digest(expected_state, return_to)
		):
			abort(400, description='La autorización OAuth expiró o no es válida. Iníciala nuevamente.')

		if request.args.get('error'):
			result = app.make_response(render_template(
				'admin/drive_oauth_result.html',
				error='Google no completó la autorización. Inicia el proceso nuevamente.',
			))
			result.status_code = 400
			return _secure_drive_oauth_response(result)

		code = request.args.get('code', '')
		if not code:
			abort(400, description='Google no devolvió un código de autorización.')
		client_id, client_secret, redirect_uri = google_drive_oauth_settings()
		import requests
		try:
			token_response = requests.post(
				'https://oauth2.googleapis.com/token',
				data={
					'code': code,
					'client_id': client_id,
					'client_secret': client_secret,
					'redirect_uri': redirect_uri,
					'grant_type': 'authorization_code',
				},
				timeout=(10, 30),
			)
		except requests.RequestException:
			app.logger.warning('No se pudo completar el intercambio OAuth de Google Drive.')
			result = app.make_response(render_template(
				'admin/drive_oauth_result.html',
				error='No se pudo contactar a Google para completar la autorización.',
			))
			result.status_code = 502
			return _secure_drive_oauth_response(result)

		try:
			token_data = token_response.json()
		except ValueError:
			token_data = {}
		if token_response.status_code != 200:
			app.logger.warning(
				'Google Drive OAuth token exchange failed with HTTP %s.',
				token_response.status_code,
			)
			result = app.make_response(render_template(
				'admin/drive_oauth_result.html',
				error='Google rechazó el intercambio del código. Revisa el redirect URI y vuelve a autorizar.',
			))
			result.status_code = 502
			return _secure_drive_oauth_response(result)

		refresh_token = token_data.get('refresh_token') if isinstance(token_data, dict) else None
		if not isinstance(refresh_token, str) or not refresh_token:
			result = app.make_response(render_template(
				'admin/drive_oauth_result.html',
				error='Google no entregó un refresh token. Revoca el acceso anterior de la cuenta y repite la autorización.',
			))
			result.status_code = 502
			return _secure_drive_oauth_response(result)
		result = app.make_response(render_template(
			'admin/drive_oauth_result.html',
			refresh_token=refresh_token,
		))
		return _secure_drive_oauth_response(result)

	def _secure_drive_oauth_response(response):
		response.headers['Cache-Control'] = 'no-store, private'
		response.headers['Pragma'] = 'no-cache'
		response.headers['Referrer-Policy'] = 'no-referrer'
		response.headers['X-Robots-Tag'] = 'noindex, nofollow'
		response.headers['X-Content-Type-Options'] = 'nosniff'
		response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"
		return response

	@app.route('/set-app-date', methods=['POST'])
	@login_required
	def set_app_date():
		selected_date = request.form.get('app_date', '').strip()
		try:
			day = datetime.strptime(selected_date, '%Y-%m-%d').date()
		except ValueError:
			flash('Fecha invalida.', 'error')
			return redirect(request.referrer or url_for('dashboard'))

		if message := _checklist_date_error(current_user, day):
			flash(message, 'error')
			return redirect(request.referrer or url_for('dashboard'))
		session['app_date'] = selected_date
		referrer = urlsplit(request.referrer or '')
		query = urlencode([(key, value) for key, value in parse_qsl(referrer.query)
			if key not in {'fecha', 'cierre_id', 'etapa', 'pedido_id'}])
		path = referrer.path if referrer.path.startswith('/') and not referrer.path.startswith('//') else url_for('dashboard')
		return redirect(path + ('?' + query if query else ''))

	@app.route('/login', methods=['GET', 'POST'])
	def login():
		if request.method == 'GET' and current_user.is_authenticated:
			return redirect(url_for('dashboard'))

		if request.method == 'POST':
			payload = request.form
			user, error = _authenticate_login(
				payload.get('username', '').strip(),
				payload.get('password', ''),
				payload.get('csrf_token', ''),
			)
			if user:
				return redirect(url_for('dashboard'))
			flash(error, 'error')
			return _expire_remember_cookie(app.make_response((render_template('login.html'), 401)))

		return render_template('login.html')

	def _expire_remember_cookie(response):
		response.delete_cookie(
			app.config.get('REMEMBER_COOKIE_NAME', 'remember_token'),
			path=app.config.get('REMEMBER_COOKIE_PATH') or '/',
			domain=app.config.get('REMEMBER_COOKIE_DOMAIN'),
			secure=app.config.get('REMEMBER_COOKIE_SECURE', False),
			httponly=app.config.get('REMEMBER_COOKIE_HTTPONLY', True),
			samesite=app.config.get('REMEMBER_COOKIE_SAMESITE', 'Lax'),
		)
		return response

	def _authenticate_login(username, password, submitted_csrf):
		expected_csrf = session.get('_csrf_token', '')
		valid_csrf = bool(
			expected_csrf
			and submitted_csrf
			and hmac.compare_digest(str(expected_csrf), str(submitted_csrf))
		)
		if current_user.is_authenticated:
			revoke_camera_pairing(current_user.id_usuario, _camera_session_key())
		logout_user()
		session.clear()
		if not valid_csrf:
			return None, 'La sesión expiró. Intenta iniciar sesión nuevamente.'

		user = Usuario.query.filter_by(username=username).first()
		is_valid = bool(
			user
			and user.activo
			and (check_password_hash(user.password_hash, password) or user.password_hash == password)
		)
		if not is_valid:
			return None, 'Usuario o contraseña incorrectos'

		session.permanent = True
		login_user(user, remember=True, duration=app.config['REMEMBER_COOKIE_DURATION'])
		session['_csrf_token'] = secrets.token_hex(32)
		return user, None

	@app.post('/api/login')
	def api_login():
		payload = request.get_json(silent=True) if request.is_json else request.form
		if not isinstance(payload, dict) and not hasattr(payload, 'get'):
			payload = {}
		user, error = _authenticate_login(
			str(payload.get('username', '')).strip(),
			str(payload.get('password', '')),
			str(
				request.headers.get('X-CSRFToken')
				or request.headers.get('X-CSRF-Token')
				or payload.get('csrf_token', '')
			),
		)
		if not user:
			message = error
			response = jsonify(ok=False, message=message, csrf_token=_get_csrf_token())
			response.status_code = 401 if error == 'Usuario o contraseña incorrectos' else 403
			return _expire_remember_cookie(response)
		return jsonify(ok=True, next=url_for('dashboard'), csrf_token=session['_csrf_token'])

	@app.route('/logout')
	@login_required
	def logout():
		if current_user.is_authenticated:
			revoke_camera_pairing(current_user.id_usuario, _camera_session_key())
		logout_user()
		session.clear()
		return _expire_remember_cookie(redirect(url_for('login')))

	@app.route('/dashboard')
	@login_required
	def dashboard():
		selected_date = _get_selected_app_date()
		try:
			stats = _stats_for_user(current_user)
			alerts = _home_alerts_for_user(current_user, selected_date)
		except Exception:
			current_app.logger.exception('No se pudieron cargar las métricas del panel para el usuario %s.', current_user.id_usuario)
			stats = {'productos': '—', 'movimientos': '—', 'pedidos': '—', 'arqueos': '—'}
			alerts = {
				'stock_critico_count': 0,
				'pedidos_pendientes_count': 0,
				'missing_arqueo': False,
				'subtitle': 'No se pudo consultar el estado operativo.',
				'cards': [{
					'title': 'No se pudo cargar el resumen',
					'message': 'Ocurrió un error consultando los datos. Recarga la página o contacta a soporte.',
					'state': 'warn',
					'link': None,
				}],
			}
		return render_template(
			'dashboard/home.html',
			allowed_views=_allowed_views(current_user),
			stats=stats,
			alerts=alerts,
			operation_time=_get_operation_date().strftime('%H:%M:%S'),
			is_cook=current_user.rol_nombre in {'cocinero', 'cocina'},
		)

	@app.route('/cupones')
	@login_required
	def cupones():
		if not current_user.can_view(COUPON_MODULE):
			return _forbidden_redirect()
		coupons = CuponConsumo.query.order_by(CuponConsumo.creado_en.desc()).limit(200).all()
		counts = {
			'disponibles': CuponConsumo.query.filter_by(estado='disponible').count(),
			'utilizados': CuponConsumo.query.filter_by(estado='usado').count(),
			'anulados': CuponConsumo.query.filter_by(estado='anulado').count(),
		}
		return render_template('dashboard/cupones.html', allowed_views=_allowed_views(current_user), coupons=coupons, counts=counts, today=_coupon_now().date().isoformat())

	@app.post('/api/escanear')
	@login_required
	def coupon_scan():
		if not current_user.can_view(COUPON_MODULE):
			return jsonify(ok=False, message='No tienes permisos para usar el validador.'), 403
		file_storage = request.files.get('imagen')
		if not file_storage:
			return jsonify(ok=False, message='Selecciona una imagen.'), 400
		try:
			code = _decode_coupon_image(file_storage)
		except ValueError as exc:
			return jsonify(ok=False, message=str(exc)), 422
		return jsonify(ok=True, codigo=code)

	@app.get('/api/cupon/<path:codigo>')
	@login_required
	def coupon_lookup(codigo):
		if not current_user.can_view(COUPON_MODULE):
			return jsonify(ok=False, message='No tienes permisos para consultar cupones.'), 403
		code = codigo.strip()
		coupon = CuponConsumo.query.filter_by(codigo=code).first()
		if not coupon:
			return jsonify(ok=False, message='Cupón no registrado.', estado='no_registrado'), 404
		return jsonify(ok=True, coupon=_coupon_payload(coupon))

	@app.post('/api/crear')
	@login_required
	def coupon_create():
		if not current_user.can_write(COUPON_MODULE, 'insert'):
			return jsonify(ok=False, message='No tienes permisos para crear cupones.'), 403
		payload = request.get_json(silent=True) or {}
		try:
			amount = int(payload.get('monto'))
			quantity = int(payload.get('cantidad'))
			expiry = datetime.strptime(str(payload.get('fecha_vencimiento')), '%Y-%m-%d').date()
		except (TypeError, ValueError):
			return jsonify(ok=False, message='Monto, cantidad y vencimiento son obligatorios.'), 400
		if amount not in COUPON_AMOUNTS or not 1 <= quantity <= 200:
			return jsonify(ok=False, message='El monto o la cantidad no son válidos.'), 400
		if expiry < _coupon_now().date():
			return jsonify(ok=False, message='La fecha de vencimiento no puede ser anterior a hoy.'), 400
		created = []
		try:
			for _ in range(quantity):
				for _attempt in range(10):
					code = f'P29-{amount}-{secrets.token_hex(5).upper()}'
					if not CuponConsumo.query.filter_by(codigo=code).first():
						break
				else:
					raise ValueError('No se pudo generar un código único.')
				db.session.add(CuponConsumo(codigo=code, monto=amount, fecha_vencimiento=expiry))
				db.session.add(AuditoriaCupon(codigo=code, accion='creacion', id_usuario=current_user.id_usuario))
				created.append({'codigo': code, 'monto': amount, 'fecha_vencimiento': expiry.isoformat()})
			db.session.commit()
		except Exception:
			db.session.rollback()
			app.logger.exception('No se pudieron crear cupones')
			return jsonify(ok=False, message='No se pudieron crear los cupones.'), 500
		return jsonify(ok=True, cupones=created)

	@app.post('/api/registrar')
	@login_required
	def coupon_register():
		if not current_user.can_write(COUPON_MODULE, 'insert'):
			return jsonify(ok=False, message='No tienes permisos para registrar cupones.'), 403
		payload = request.get_json(silent=True) or {}
		code = str(payload.get('codigo') or '').strip()
		try:
			amount = int(payload.get('monto'))
			expiry = datetime.strptime(str(payload.get('fecha_vencimiento')), '%Y-%m-%d').date()
		except (TypeError, ValueError):
			return jsonify(ok=False, message='Código, monto y vencimiento son obligatorios.'), 400
		if not code or len(code) > 100 or amount not in COUPON_AMOUNTS or expiry < _coupon_now().date():
			return jsonify(ok=False, message='Los datos del cupón impreso no son válidos.'), 400
		if CuponConsumo.query.filter_by(codigo=code).first():
			return jsonify(ok=False, message='Ese código ya está registrado.'), 409
		coupon = CuponConsumo(codigo=code, monto=amount, fecha_vencimiento=expiry)
		db.session.add(coupon)
		db.session.add(AuditoriaCupon(codigo=code, accion='registro', id_usuario=current_user.id_usuario))
		try:
			db.session.commit()
		except IntegrityError:
			db.session.rollback()
			return jsonify(ok=False, message='Ese código ya está registrado.'), 409
		return jsonify(ok=True, coupon=_coupon_payload(coupon))

	@app.post('/api/canjear')
	@login_required
	def coupon_redeem():
		if not current_user.can_write(COUPON_MODULE, 'update'):
			return jsonify(ok=False, message='No tienes permisos para canjear cupones.'), 403
		payload = request.get_json(silent=True) or {}
		code = str(payload.get('codigo') or '').strip()
		if not code:
			return jsonify(ok=False, message='Indica el código del cupón.'), 400
		now = _coupon_now()
		try:
			if db.engine.dialect.name == 'sqlite':
				db.session.rollback()
				db.session.execute(text('BEGIN IMMEDIATE'))
			coupon = CuponConsumo.query.filter_by(codigo=code).with_for_update().first()
			if not coupon:
				return jsonify(ok=False, message='Cupón no registrado.'), 404
			if _coupon_status(coupon, now) != 'disponible':
				return jsonify(ok=False, message='El cupón no es canjeable.', coupon=_coupon_payload(coupon)), 409
			updated = CuponConsumo.query.filter_by(id_cupon=coupon.id_cupon, estado='disponible').update({
				'estado': 'usado', 'utilizado_en': now.astimezone(timezone.utc).replace(tzinfo=None), 'utilizado_por': current_user.id_usuario,
			}, synchronize_session=False)
			if updated != 1:
				db.session.rollback()
				return jsonify(ok=False, message='El cupón ya fue utilizado por otra persona.'), 409
			db.session.add(AuditoriaCupon(codigo=code, accion='canje', id_usuario=current_user.id_usuario))
			db.session.commit()
		except Exception:
			db.session.rollback()
			app.logger.exception('No se pudo canjear el cupón %s', code)
			return jsonify(ok=False, message='No se pudo completar el canje. Inténtalo nuevamente.'), 500
		return jsonify(ok=True, coupon=_coupon_payload(CuponConsumo.query.filter_by(codigo=code).first()))

	@app.get('/exportar.csv')
	@login_required
	def coupon_export():
		if not current_user.can_view(COUPON_MODULE):
			return _forbidden_redirect()
		buffer = BytesIO()
		text_buffer = __import__('io').StringIO()
		writer = csv.writer(text_buffer)
		writer.writerow(['Código', 'Monto', 'Vencimiento', 'Estado almacenado', 'Fecha de creación', 'Fecha de utilización', 'Usuario'])
		for coupon in CuponConsumo.query.order_by(CuponConsumo.creado_en.desc()).all():
			writer.writerow([coupon.codigo, coupon.monto, coupon.fecha_vencimiento.isoformat(), coupon.estado, coupon.creado_en.isoformat(), coupon.utilizado_en.isoformat() if coupon.utilizado_en else '', coupon.utilizado_por or ''])
		buffer.write(b'\xef\xbb\xbf' + text_buffer.getvalue().encode('utf-8'))
		buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name='cupones_consumo.csv', mimetype='text/csv; charset=utf-8')

	@app.route('/inventario/dashboard')
	@login_required
	def inventario_dashboard():
		if not current_user.can_view('inventario'):
			return _forbidden_redirect()
		selected_date = _get_selected_app_date()
		metrics = _inventory_dashboard_metrics(current_user, selected_date)
		return render_template(
			'dashboard/inventario_dashboard.html',
			allowed_views=_allowed_views(current_user),
			selected_date=selected_date,
			metrics=metrics,
		)

	@app.route('/inventario/dashboard/export')
	@login_required
	def inventario_dashboard_export():
		if not current_user.can_view('inventario'):
			return _forbidden_redirect()

		selected_date = _get_selected_app_date()
		metrics = _inventory_dashboard_metrics(current_user, selected_date)
		openpyxl = importlib.import_module('openpyxl')
		wb = openpyxl.Workbook()

		ws_low = wb.active
		ws_low.title = 'Por acabarse'
		ws_low.append(['ID', 'Producto', 'Stock', 'Minimo', 'Sede'])
		for producto, inv, sede in metrics.get('por_acabarse', []):
			ws_low.append([
				producto.id_producto,
				producto.nombre_producto,
				inv.stock_actual if inv else 0,
				inv.punto_minimo if inv else 0,
				sede.nombre_sede if sede else '',
			])

		ws_zero = wb.create_sheet('Acabados')
		ws_zero.append(['ID', 'Producto', 'Stock', 'Sede'])
		for producto, inv, sede in metrics.get('acabados', []):
			ws_zero.append([
				producto.id_producto,
				producto.nombre_producto,
				inv.stock_actual if inv else 0,
				sede.nombre_sede if sede else '',
			])

		output = BytesIO()
		wb.save(output)
		output.seek(0)
		stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
		return send_file(
			output,
			as_attachment=True,
			download_name=f'inventario_alertas_{stamp}.xlsx',
			mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
		)

	@app.route('/perfil', methods=['GET', 'POST'])
	@login_required
	def perfil():
		if request.method == 'POST':
			profile_upload = None
			photo = request.files.get('foto_perfil')
			if photo and photo.filename:
				try:
					profile_upload = _read_receipt_upload(photo)
				except ValueError as exc:
					flash(str(exc), 'error')
					return redirect(url_for('perfil'))
				if profile_upload and profile_upload[2] == 'application/pdf':
					flash('La foto de perfil debe ser una imagen JPG, PNG o WEBP.', 'error')
					return redirect(url_for('perfil'))

			nombres = request.form.get('nombres', '').strip()
			apellidos = request.form.get('apellidos', '').strip()
			email = request.form.get('email', '').strip()
			if not nombres or not apellidos or len(nombres + ' ' + apellidos) > 120:
				flash('Nombres y apellidos son obligatorios y juntos admiten hasta 120 caracteres.', 'error')
				return redirect(url_for('perfil'))
			if email and (len(email) > 120 or not re.fullmatch(r'[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+', email)):
				flash('Escribe un correo válido, con @ y un dominio con punto.', 'error')
				return redirect(url_for('perfil'))
			current_user.nombres, current_user.apellidos = nombres, apellidos
			current_user.nombre_completo = nombres + ' ' + apellidos
			current_user.email = email or None
			current_user.telefono = request.form.get('telefono', '').strip() or None
			current_user.direccion = request.form.get('direccion', '').strip() or None
			current_user.bio = request.form.get('bio', '').strip() or None

			fecha_nacimiento_raw = request.form.get('fecha_nacimiento', '').strip()
			if fecha_nacimiento_raw:
				try:
					current_user.fecha_nacimiento = datetime.strptime(fecha_nacimiento_raw, '%Y-%m-%d').date()
				except ValueError:
					flash('Fecha de nacimiento invalida.', 'error')
					return redirect(url_for('perfil'))
			else:
				current_user.fecha_nacimiento = None

			password_actual = request.form.get('password_actual', '')
			nueva_password = request.form.get('nueva_password', '')
			confirm_password = request.form.get('confirm_password', '')
			if password_actual or nueva_password or confirm_password:
				password_ok = check_password_hash(current_user.password_hash, password_actual) or current_user.password_hash == password_actual
				if not password_ok:
					flash('La contraseña actual no coincide.', 'error')
					return redirect(url_for('perfil'))
				if not nueva_password:
					flash('Debes ingresar una nueva contraseña.', 'error')
					return redirect(url_for('perfil'))
				if nueva_password != confirm_password:
					flash('La confirmación de contraseña no coincide.', 'error')
					return redirect(url_for('perfil'))
				if not valid_password(nueva_password):
					db.session.rollback()
					flash('La contraseña debe tener al menos 8 caracteres e incluir letras y números.', 'error')
					return redirect(url_for('perfil'))
				current_user.password_hash = generate_password_hash(nueva_password)

			flash_message = 'Perfil actualizado correctamente.'
			if profile_upload:
				content, extension, mime_type = profile_upload
				drive_id = None
				try:
					from storage_drive import DriveConfigurationError, DriveStorageError, upload_private_file
				except ImportError as exc:
					app.logger.info('Google Drive no está disponible para fotos de perfil: %s', exc)
					if is_production:
						db.session.rollback()
						flash('No está disponible el almacenamiento de Google Drive; no se guardaron los cambios.', 'error')
						return redirect(url_for('perfil'))
				else:
					try:
						drive_id = upload_private_file(
							content, f'punto29-perfil-{uuid.uuid4().hex}{extension}', mime_type,
						)
					except (DriveConfigurationError, DriveStorageError) as exc:
						app.logger.warning('No se pudo guardar la foto del perfil en Google Drive para %s: %s', current_user.id_usuario, exc)
						if is_production:
							db.session.rollback()
							flash('No se pudo guardar la foto en Google Drive; no se guardaron los cambios.', 'error')
							return redirect(url_for('perfil'))
				if drive_id:
					current_user.foto_perfil_url = url_for('drive_file_view', file_id=drive_id)
				else:
					filename = f'{uuid.uuid4().hex}{extension}'
					upload_directory = Path(app.instance_path) / 'profile-uploads'
					try:
						upload_directory.mkdir(parents=True, exist_ok=True)
						(upload_directory / filename).write_bytes(content)
					except OSError:
						db.session.rollback()
						app.logger.exception('No se pudo guardar localmente la foto del perfil de %s', current_user.id_usuario)
						flash('No se pudo guardar la foto de perfil. Inténtalo nuevamente.', 'error')
						return redirect(url_for('perfil'))
					current_user.foto_perfil_url = url_for('profile_file_view', filename=filename)
					flash_message += ' La foto quedó guardada en almacenamiento local privado.'
			db.session.commit()
			flash(flash_message, 'ok')
			return redirect(url_for('perfil'))

		return render_template(
			'perfil.html',
			allowed_views=_allowed_views(current_user),
		)

	@app.get('/media/drive/<path:file_id>')
	@login_required
	def drive_file_view(file_id):
		file_url = url_for('drive_file_view', file_id=file_id)
		profile_owner = Usuario.query.filter_by(foto_perfil_url=file_url).first()
		receipt = ArqueoComprobante.query.filter_by(comprobante_url=file_url).first()
		if not profile_owner and not receipt:
			abort(404)
		if receipt:
			cierre = db.session.get(ArqueoCaja, receipt.id_arqueo)
			if not current_user.can_view('arqueo') or (
				current_user.rol_nombre != 'admin_general'
				and (not cierre or cierre.id_usuario != current_user.id_usuario)
			):
				abort(403)
		try:
			from storage_drive import DriveConfigurationError, DriveStorageError, download_private_file
		except ImportError as exc:
			app.logger.warning('No está disponible el almacenamiento de Drive para el archivo %s: %s', file_id, exc)
			abort(503, description='El almacenamiento del archivo no está disponible en este momento.')
		try:
			content, mime_type, filename = download_private_file(file_id)
		except (DriveConfigurationError, DriveStorageError) as exc:
			app.logger.warning('No se pudo leer archivo privado de Drive %s: %s', file_id, exc)
			abort(503, description='El archivo no está disponible en este momento.')
		response = send_file(
			BytesIO(content),
			mimetype=mime_type,
			as_attachment=request.args.get('descargar') == '1',
			download_name=filename,
		)
		response.headers['Cache-Control'] = (
			'private, max-age=86400'
			if profile_owner and request.args.get('descargar') != '1'
			else 'private, no-store'
		)
		return response

	@app.get('/media/profile/<filename>')
	@login_required
	def profile_file_view(filename):
		if not re.fullmatch(r'[0-9a-f]{32}\.(?:jpg|jpeg|png|webp)', filename):
			abort(404)
		file_url = url_for('profile_file_view', filename=filename)
		if not Usuario.query.filter_by(foto_perfil_url=file_url).first():
			abort(404)
		mime_type = {
			'.jpg': 'image/jpeg',
			'.jpeg': 'image/jpeg',
			'.png': 'image/png',
			'.webp': 'image/webp',
		}[Path(filename).suffix.lower()]
		response = send_from_directory(
			Path(app.instance_path) / 'profile-uploads',
			filename,
			mimetype=mime_type,
		)
		response.headers['Cache-Control'] = 'private, max-age=86400'
		response.headers['X-Content-Type-Options'] = 'nosniff'
		return response

	@app.route('/inventario', methods=['GET', 'POST'])
	@login_required
	def inventario():
		if not current_user.can_view('inventario'):
			return _forbidden_redirect()

		if request.method == 'POST':
			if not current_user.can_write('inventario', 'update'):
				return _forbidden_redirect()

			action = request.form.get('action', 'update_row')
			if action != 'upsert_product' and current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
				abort(403)
			id_producto = request.form.get('id_producto', '').strip()
			target_sede = current_user.id_sede if current_user.rol_nombre != 'admin_general' else _form_record_id('id_sede', current_user.id_sede)

			if action == 'upsert_product':
				if current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
					producto = db.session.get(Producto, id_producto)
					if not producto or not target_sede:
						abort(403)
					row = db.session.get(InventarioSede, (target_sede, id_producto))
					if not row:
						row = InventarioSede(id_sede=target_sede, id_producto=id_producto, stock_actual=0, punto_minimo=0)
						db.session.add(row)
					previous = float(row.stock_actual or 0)
					row.stock_actual = _safe_float(request.form.get('stock_actual'), previous)
					row.punto_minimo = _safe_float(request.form.get('punto_minimo'), row.punto_minimo or 0)
					delta = row.stock_actual - previous
					if delta:
						db.session.add(MovimientoInventario(id_sede=target_sede, id_producto=id_producto, cantidad=abs(delta), tipo='ENTRADA' if delta > 0 else 'SALIDA', motivo='Ajuste inventario sede', id_usuario=current_user.id_usuario))
					db.session.commit()
					flash('Stock de sede actualizado.', 'ok')
					return redirect(url_for('inventario'))
				if not id_producto:
					id_producto = _generate_product_id()

				producto = Producto.query.filter_by(id_producto=id_producto).first()
				if not producto:
					producto = Producto(id_producto=id_producto)
					db.session.add(producto)

				producto.nombre_producto = request.form.get('nombre_producto', '').strip()
				producto.id_area = request.form.get('id_area', '').strip()
				producto.area = _normalize_area(request.form.get('area', '')) or 'cocina'
				producto.subarea = _normalize_subarea(producto.area, request.form.get('subarea', ''))
				producto.unidad = request.form.get('unidad', '').strip()
				proveedor_id_raw = request.form.get('proveedor_id', '').strip()
				if proveedor_id_raw:
					if not proveedor_id_raw.isdigit() or not db.session.get(Proveedor, int(proveedor_id_raw)):
						flash('Selecciona un proveedor válido.', 'error')
						db.session.rollback()
						return redirect(url_for('inventario'))
					producto.proveedor_id = int(proveedor_id_raw)
				elif 'proveedor_id' in request.form:
					producto.proveedor_id = None
				producto.estado = request.form.get('estado', 'Activo').strip() or 'Activo'

				row = InventarioSede.query.filter_by(id_sede=target_sede, id_producto=id_producto).first()
				if not row:
					row = InventarioSede(id_sede=target_sede, id_producto=id_producto, stock_actual=0.0, punto_minimo=0.0)
					db.session.add(row)

				# Registrar movimiento si hay cambio de stock
				prev_stock = float(row.stock_actual or 0.0)
				new_stock = _safe_float(request.form.get('stock_actual'), prev_stock)
				row.stock_actual = new_stock
				row.punto_minimo = _safe_float(request.form.get('punto_minimo'), row.punto_minimo or 0.0)
				row.ultimo_costo = _safe_float(
					request.form.get('ultimo_costo'), row.ultimo_costo or producto.costo_unitario or 0.0,
				)
				row.costo_promedio = _safe_float(
					request.form.get('costo_promedio'), row.costo_promedio or row.ultimo_costo,
				)
				row.estado_stock = 'agotado' if new_stock <= 0 else (
					'critico' if row.punto_minimo > 0 and new_stock <= row.punto_minimo else 'normal'
				)
				stock_delta = new_stock - prev_stock
				if abs(stock_delta) > 0.0001:
					tipo = 'ENTRADA' if stock_delta > 0 else 'SALIDA'
					motivo = 'Ajuste inventario (edicion producto)'
					db.session.add(
						MovimientoInventario(
							id_sede=target_sede,
							id_producto=id_producto,
							cantidad=abs(stock_delta),
							tipo=tipo,
							motivo=motivo,
							fecha=datetime.utcnow(),
							id_usuario=current_user.id_usuario,
						)
					)
				_sync_master_stock_rows()
				db.session.commit()
				flash('Producto guardado en inventario.', 'ok')

			elif action == 'delete_product':
				if current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
					abort(403)
				producto = db.session.get(Producto, id_producto)
				if producto:
					producto.estado = 'Inactivo'
					PlantillaChecklistItem.query.filter_by(id_producto=id_producto).delete(synchronize_session=False)
					db.session.commit()
					flash('Producto retirado del catálogo de todas las sedes. Historial conservado.', 'ok')

			elif action == 'create_category':
				nombre_categoria = request.form.get('nombre_categoria', '').strip()
				if nombre_categoria and not Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == nombre_categoria.lower()).first():
					db.session.add(Categoria(nombre_categoria=nombre_categoria))
					db.session.commit()
					flash('Categoria creada.', 'ok')
				else:
					flash('La categoria ya existe o esta vacia.', 'error')

			elif action == 'delete_category':
				nombre_categoria = request.form.get('nombre_categoria', '').strip()
				if nombre_categoria and not Producto.query.filter(Producto.id_area == nombre_categoria).first():
					categoria = Categoria.query.filter_by(nombre_categoria=nombre_categoria).first()
					if categoria:
						db.session.delete(categoria)
						db.session.commit()
						flash('Categoria eliminada.', 'ok')
				else:
					flash('No se puede eliminar una categoria con productos asociados.', 'error')

			elif action == 'create_unit':
				nombre_unidad = request.form.get('nombre_unidad', '').strip()
				if nombre_unidad and not Unidad.query.filter(db.func.lower(Unidad.nombre_unidad) == nombre_unidad.lower()).first():
					db.session.add(Unidad(nombre_unidad=nombre_unidad))
					db.session.commit()
					flash('Unidad creada.', 'ok')
				else:
					flash('La unidad ya existe o esta vacia.', 'error')

			elif action == 'create_area':
				nombre_area = request.form.get('nombre_area', '').strip()
				if nombre_area and not Area.query.filter(db.func.lower(Area.nombre_area) == nombre_area.lower()).first():
					db.session.add(Area(nombre_area=nombre_area))
					db.session.commit()
					flash('Area creada.', 'ok')
				else:
					flash('El area ya existe o esta vacia.', 'error')

		q = request.args.get('q', '').strip()
		categoria = request.args.get('categoria', '').strip()
		area = _normalize_area(request.args.get('area', '').strip())
		subarea = request.args.get('subarea', '').strip()
		unidad = request.args.get('unidad', '').strip()

		inventario_rows = _inventory_query_for_user(current_user, q=q, categoria=categoria, subarea=subarea, unidad=unidad, area=area).all()
		categorias = Categoria.query.order_by(Categoria.nombre_categoria).all()
		unidades = Unidad.query.order_by(Unidad.nombre_unidad).all()
		areas = Area.query.order_by(Area.nombre_area).all()
		category_counts = dict(db.session.query(Producto.id_area, db.func.count()).group_by(Producto.id_area).all())
		unit_counts = dict(db.session.query(Producto.unidad, db.func.count()).group_by(Producto.unidad).all())
		subareas = _get_subareas_for_area(area or 'cocina')
		return render_template(
			'dashboard/inventario.html',
			allowed_views=_allowed_views(current_user),
			inventario_rows=inventario_rows,
			productos=Producto.query.order_by(Producto.nombre_producto).all(),
			categorias=categorias,
			unidades=unidades,
			areas=areas,
			proveedores=Proveedor.query.filter_by(activo=True).order_by(Proveedor.nombre_razon_social).all(),
			category_counts=category_counts,
			unit_counts=unit_counts,
			subareas=subareas,
			stock_sedes=Sede.query.all(),
			selected_stock_sede=request.args.get('id_sede', type=int) or current_user.id_sede,
			selected_q=q,
			selected_categoria=categoria,
			selected_area=area,
			selected_subarea=subarea,
			selected_unidad=unidad,
			areas_subareas={area.nombre_area: _get_subareas_for_area(area.nombre_area) for area in areas},
			can_edit=current_user.can_write('inventario', 'update'),
			can_manage_catalog=current_user.rol_nombre == 'admin_general' or is_warehouse(current_user.sede),
		)

	@app.route('/inventario/export')
	@login_required
	def inventario_export():
		if not current_user.can_view('inventario'):
			return _forbidden_redirect()

		q = request.args.get('q', '').strip()
		categoria = request.args.get('categoria', '').strip()
		area = _normalize_area(request.args.get('area', '').strip())
		subarea = request.args.get('subarea', '').strip()
		unidad = request.args.get('unidad', '').strip()
		rows = _inventory_query_for_user(current_user, q=q, categoria=categoria, subarea=subarea, unidad=unidad, area=area).all()
		openpyxl = importlib.import_module('openpyxl')

		wb = openpyxl.Workbook()
		ws = wb.active
		ws.title = 'Inventario'
		ws.append(['ID', 'Producto', 'Categoria', 'Area', 'Subarea', 'Unidad', 'Punto minimo', 'Stock central', 'Estado', 'Sede'])
		for producto, inv, sede in rows:
			ws.append([
				producto.id_producto,
				producto.nombre_producto,
				producto.id_area,
				producto.area,
				producto.subarea,
				producto.unidad or 'unidad',
				inv.punto_minimo if inv else 0,
				inv.stock_actual if inv else 0,
				producto.estado,
				sede.nombre_sede if sede else '',
			])

		output = BytesIO()
		wb.save(output)
		output.seek(0)
		stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
		return send_file(
			output,
			as_attachment=True,
			download_name=f'inventario_{stamp}.xlsx',
			mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
		)

	@app.route('/inventario/import', methods=['POST'])
	@login_required
	def inventario_import():
		if current_user.rol_nombre != 'admin_general' and not is_warehouse(current_user.sede):
			abort(403)
		if not current_user.can_write('inventario', 'update'):
			return _forbidden_redirect()

		file = request.files.get('excel_file')
		if not file or not file.filename.lower().endswith('.xlsx'):
			flash('Sube un archivo .xlsx valido.', 'error')
			return redirect(url_for('inventario'))

		try:
			openpyxl = importlib.import_module('openpyxl')
			wb = openpyxl.load_workbook(file)
		except ModuleNotFoundError:
			flash('No se encontro openpyxl en el entorno. Instala dependencias y vuelve a intentar.', 'error')
			return redirect(url_for('inventario'))
		except Exception as exc:
			flash(f'No se pudo leer el archivo Excel: {exc}', 'error')
			return redirect(url_for('inventario'))

		ws = wb.active
		rows = ws.iter_rows(values_only=True)
		headers = next(rows, None)
		if not headers:
			flash('El archivo no tiene encabezados.', 'error')
			return redirect(url_for('inventario'))

		header_map = {_normalize_header(name): idx for idx, name in enumerate(headers)}
		aliases = {
			'id': ['id', 'id_producto', 'codigo'],
			'producto': ['producto', 'nombre', 'nombre_producto'],
			'categoria': ['categoria', 'id_area'],
			'area': ['area'],
			'subarea': ['subarea', 'sub_area'],
			'unidad': ['unidad', 'unidad_medida'],
			'punto_minimo': ['punto_minimo', 'punto_min', 'minimo'],
			'stock_central': ['stock_central', 'stock_actual', 'stock'],
			'estado': ['estado'],
			'sede': ['sede', 'sede_nombre', 'nombre_sede'],
		}

		def idx(key):
			for alias in aliases[key]:
				if alias in header_map:
					return header_map[alias]
			return None

		def cell_value(row_values, column_idx):
			if column_idx is None or column_idx >= len(row_values):
				return None
			return row_values[column_idx]

		def ensure_categoria(nombre_categoria):
			nombre_categoria = (nombre_categoria or '').strip()
			if not nombre_categoria:
				return ''
			categoria = Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == nombre_categoria.lower()).first()
			if categoria:
				return categoria.nombre_categoria
			db.session.add(Categoria(nombre_categoria=nombre_categoria))
			return nombre_categoria

		def ensure_unidad(nombre_unidad):
			nombre_unidad = (nombre_unidad or '').strip()
			if not nombre_unidad:
				return ''
			unidad = Unidad.query.filter(db.func.lower(Unidad.nombre_unidad) == nombre_unidad.lower()).first()
			if unidad:
				return unidad.nombre_unidad
			db.session.add(Unidad(nombre_unidad=nombre_unidad))
			return nombre_unidad

		def ensure_area(nombre_area):
			nombre_area = _slugify(nombre_area)
			if not nombre_area:
				return ''
			area = Area.query.filter(db.func.lower(Area.nombre_area) == nombre_area).first()
			if area:
				return area.nombre_area
			db.session.add(Area(nombre_area=nombre_area))
			db.session.flush()
			return nombre_area

		def ensure_subarea(nombre_area, nombre_subarea):
			nombre_subarea = _slugify(nombre_subarea)
			if not nombre_subarea or not nombre_area:
				return ''
			area = Area.query.filter(db.func.lower(Area.nombre_area) == _slugify(nombre_area)).first()
			if not area:
				return ''
			exists = Subarea.query.filter_by(id_area=area.id_area, nombre_subarea=nombre_subarea).first()
			if not exists:
				db.session.add(Subarea(id_area=area.id_area, nombre_subarea=nombre_subarea))
			return nombre_subarea

		def ensure_sede(nombre_sede):
			nombre_sede = (nombre_sede or '').strip()
			if not nombre_sede:
				return None
			sede = Sede.query.filter(db.func.lower(Sede.nombre_sede) == nombre_sede.lower()).first()
			if sede:
				return sede
			sede = Sede(nombre_sede=nombre_sede)
			db.session.add(sede)
			db.session.flush()
			return sede

		id_idx = idx('id')
		name_idx = idx('producto')
		if id_idx is None or name_idx is None:
			flash('El Excel debe incluir columnas ID y Producto.', 'error')
			return redirect(url_for('inventario'))

		cat_idx = idx('categoria')
		area_idx = idx('area')
		sub_idx = idx('subarea')
		unit_idx = idx('unidad')
		min_idx = idx('punto_minimo')
		stock_idx = idx('stock_central')
		estado_idx = idx('estado')
		sede_idx = idx('sede')

		processed = 0
		deleted = 0
		errors = []
		imported_pairs = set()
		sedes_objetivo = set()

		try:
			for row_number, row in enumerate(rows, start=2):
				id_producto = str(cell_value(row, id_idx)).strip() if cell_value(row, id_idx) is not None else ''
				nombre_producto = str(cell_value(row, name_idx)).strip() if cell_value(row, name_idx) is not None else ''

				# Ignora filas completamente vacias
				if not id_producto and not nombre_producto:
					continue

				if not id_producto or not nombre_producto:
					errors.append(f'Fila {row_number}: ID y Producto son obligatorios.')
					continue

				sede_nombre = ''
				if sede_idx is not None and cell_value(row, sede_idx) is not None:
					sede_nombre = str(cell_value(row, sede_idx)).strip()

				if current_user.rol_nombre == 'admin_general':
					target_sede_obj = ensure_sede(sede_nombre) if sede_nombre else current_user.sede
					if not target_sede_obj:
						errors.append(f'Fila {row_number}: no se pudo resolver la sede.')
						continue
				else:
					target_sede_obj = current_user.sede

				sedes_objetivo.add(target_sede_obj.id_sede)

				categoria_val = str(cell_value(row, cat_idx)).strip() if cat_idx is not None and cell_value(row, cat_idx) is not None else ''
				if categoria_val:
					categoria_val = ensure_categoria(categoria_val)

				area_val_raw = str(cell_value(row, area_idx)).strip() if area_idx is not None and cell_value(row, area_idx) is not None else ''
				area_val = ensure_area(area_val_raw or 'cocina')

				subarea_val_raw = str(cell_value(row, sub_idx)).strip() if sub_idx is not None and cell_value(row, sub_idx) is not None else ''
				subarea_val = ensure_subarea(area_val, subarea_val_raw) if subarea_val_raw else ''

				unidad_val = str(cell_value(row, unit_idx)).strip() if unit_idx is not None and cell_value(row, unit_idx) is not None else ''
				if unidad_val:
					unidad_val = ensure_unidad(unidad_val)

				estado_val = str(cell_value(row, estado_idx)).strip() if estado_idx is not None and cell_value(row, estado_idx) is not None else 'Activo'
				estado_val = estado_val or 'Activo'

				producto = Producto.query.filter_by(id_producto=id_producto).first()
				if not producto:
					producto = Producto(id_producto=id_producto)
					db.session.add(producto)

				producto.nombre_producto = nombre_producto
				producto.id_area = categoria_val or producto.id_area or ''
				producto.area = area_val or 'cocina'
				if subarea_val:
					producto.subarea = subarea_val
				else:
					producto.subarea = _normalize_subarea(producto.area, producto.subarea)
				producto.unidad = unidad_val or producto.unidad or 'unidad'
				producto.estado = estado_val

				inv = InventarioSede.query.filter_by(id_sede=target_sede_obj.id_sede, id_producto=id_producto).first()
				if not inv:
					inv = InventarioSede(id_sede=target_sede_obj.id_sede, id_producto=id_producto)
					db.session.add(inv)

				if min_idx is not None:
					inv.punto_minimo = _safe_float(cell_value(row, min_idx), inv.punto_minimo or 0.0)
				if stock_idx is not None:
					inv.stock_actual = _safe_float(cell_value(row, stock_idx), inv.stock_actual or 0.0)

				imported_pairs.add((target_sede_obj.id_sede, id_producto))
				processed += 1

			if errors:
				db.session.rollback()
				preview = '; '.join(errors[:5])
				remaining = len(errors) - 5
				if remaining > 0:
					preview += f'; y {remaining} error(es) mas'
				flash(f'No se subio el Excel. Motivos: {preview}', 'error')
				return redirect(url_for('inventario'))

			if not sedes_objetivo:
				sedes_objetivo.add(current_user.id_sede)

			_sync_master_stock_rows()
			db.session.commit()
		except Exception as exc:
			db.session.rollback()
			flash(f'No se pudo subir el Excel: {exc}', 'error')
			return redirect(url_for('inventario'))

		flash(f'Importacion OK. Filas sincronizadas: {processed}. Registros eliminados por sincronizacion: {deleted}.', 'ok')
		return redirect(url_for('inventario'))

	@app.route('/movimientos', methods=['GET', 'POST'])
	@login_required
	def movimientos():
		if not current_user.can_view('movimientos'):
			return _forbidden_redirect()

		if request.method == 'POST':
			if not current_user.can_write('movimientos', 'insert'):
				return _forbidden_redirect()

			motivo = request.form.get('motivo', '').strip()
			motivo_nuevo = request.form.get('motivo_nuevo', '').strip()
			if motivo == 'OTRO':
				motivo = motivo_nuevo
			elif motivo == '':
				motivo = motivo_nuevo

			if not motivo:
				flash('Debes seleccionar o escribir un motivo.', 'error')
				return redirect(url_for('movimientos'))

			id_producto = request.form.get('id_producto', '').strip()
			cantidad = _safe_float(request.form.get('cantidad'), 0.0)
			tipo_movimiento = (request.form.get('tipo', 'ENTRADA') or 'ENTRADA').strip().upper()

			if not id_producto:
				flash('Debes seleccionar un producto valido.', 'error')
				return redirect(url_for('movimientos'))
			if cantidad <= 0:
				flash('La cantidad debe ser mayor a 0.', 'error')
				return redirect(url_for('movimientos'))
			if tipo_movimiento not in {'ENTRADA', 'SALIDA'}:
				flash('Tipo de movimiento invalido.', 'error')
				return redirect(url_for('movimientos'))

			producto = Producto.query.filter_by(id_producto=id_producto).first()
			if not producto:
				flash('El producto seleccionado no existe.', 'error')
				return redirect(url_for('movimientos'))

			inventario_row = InventarioSede.query.filter_by(
				id_sede=current_user.id_sede,
				id_producto=id_producto,
			).first()
			if not inventario_row:
				inventario_row = InventarioSede(
					id_sede=current_user.id_sede,
					id_producto=id_producto,
					stock_actual=0.0,
					punto_minimo=0.0,
				)
				db.session.add(inventario_row)

			stock_actual = _safe_float(inventario_row.stock_actual, 0.0)
			if tipo_movimiento == 'SALIDA' and cantidad > stock_actual:
				flash(f'Stock insuficiente. Disponible: {stock_actual:.2f}', 'error')
				return redirect(url_for('movimientos'))

			if tipo_movimiento == 'ENTRADA':
				inventario_row.stock_actual = stock_actual + cantidad
			else:
				inventario_row.stock_actual = stock_actual - cantidad

			db.session.add(
				MovimientoInventario(
					id_sede=current_user.id_sede,
					id_producto=id_producto,
					cantidad=cantidad,
					tipo=tipo_movimiento,
					motivo=motivo,
					fecha=datetime.utcnow(),
					id_usuario=current_user.id_usuario,
				)
			)
			db.session.commit()
			flash('Movimiento registrado y stock actualizado.', 'ok')

		q = request.args.get('q', '').strip()
		fecha_desde = request.args.get('fecha_desde', '').strip()
		fecha_hasta = request.args.get('fecha_hasta', '').strip()
		tipo = request.args.get('tipo', '').strip()
		categoria = request.args.get('categoria', '').strip()
		usuario_id = request.args.get('usuario_id', '').strip()

		movs_query = (
			db.session.query(MovimientoInventario, Usuario, Producto)
			.outerjoin(Usuario, Usuario.id_usuario == MovimientoInventario.id_usuario)
			.outerjoin(Producto, Producto.id_producto == MovimientoInventario.id_producto)
		)

		if current_user.rol_nombre != 'admin_general':
			movs_query = movs_query.filter(MovimientoInventario.id_sede == current_user.id_sede)

		if fecha_desde:
			try:
				movs_query = movs_query.filter(db.func.date(MovimientoInventario.fecha) >= date.fromisoformat(fecha_desde))
			except ValueError:
				flash('Fecha inicial invalida. Usa el formato AAAA-MM-DD.', 'error')
		if fecha_hasta:
			try:
				movs_query = movs_query.filter(db.func.date(MovimientoInventario.fecha) <= date.fromisoformat(fecha_hasta))
			except ValueError:
				flash('Fecha final invalida. Usa el formato AAAA-MM-DD.', 'error')
		if tipo:
			movs_query = movs_query.filter(MovimientoInventario.tipo == tipo)
		if categoria:
			movs_query = movs_query.filter(Producto.id_area == categoria)
		if usuario_id:
			movs_query = movs_query.filter(MovimientoInventario.id_usuario == usuario_id)
		if q:
			like_q = f"%{q}%"
			movs_query = movs_query.filter(
				or_(
					MovimientoInventario.id_producto.ilike(like_q),
					Producto.nombre_producto.ilike(like_q),
					Producto.id_area.ilike(like_q),
					MovimientoInventario.motivo.ilike(like_q),
					MovimientoInventario.tipo.ilike(like_q),
					Usuario.username.ilike(like_q),
				)
			)

		movs = movs_query.order_by(MovimientoInventario.id_movimiento.desc()).all()

		usuarios_query = db.session.query(Usuario.id_usuario, Usuario.username).join(
			MovimientoInventario, MovimientoInventario.id_usuario == Usuario.id_usuario
		).distinct()
		if current_user.rol_nombre != 'admin_general':
			usuarios_query = usuarios_query.filter(MovimientoInventario.id_sede == current_user.id_sede)
		usuarios_filtro = usuarios_query.order_by(Usuario.username.asc()).all()
		categorias_filtro = [
			categoria.nombre_categoria
			for categoria in Categoria.query.order_by(Categoria.nombre_categoria.asc()).all()
		]
		categorias_extra = [
			row[0]
			for row in db.session.query(Producto.id_area)
				.filter(Producto.id_area.isnot(None), Producto.id_area != '')
				.distinct()
				.order_by(Producto.id_area.asc())
				.all()
			if row[0] not in categorias_filtro
		]
		categorias_filtro.extend(categorias_extra)
		productos_query = db.session.query(Producto).join(
			InventarioSede,
			InventarioSede.id_producto == Producto.id_producto,
		)
		if current_user.rol_nombre != 'admin_general':
			productos_query = productos_query.filter(InventarioSede.id_sede == current_user.id_sede)
		productos = productos_query.distinct().order_by(Producto.nombre_producto.asc()).all()
		stock_rows = InventarioSede.query.filter_by(id_sede=current_user.id_sede).all()
		stock_por_producto = {row.id_producto: _safe_float(row.stock_actual, 0.0) for row in stock_rows}

		return render_template(
			'dashboard/movimientos.html',
			allowed_views=_allowed_views(current_user),
			movimientos=movs,
			productos=productos,
			stock_por_producto=stock_por_producto,
			categorias_filtro=categorias_filtro,
			usuarios_filtro=usuarios_filtro,
			selected_q=q,
			selected_fecha_desde=fecha_desde,
			selected_fecha_hasta=fecha_hasta,
			selected_tipo=tipo,
			selected_categoria=categoria,
			selected_usuario_id=usuario_id,
			can_insert=current_user.can_write('movimientos', 'insert'),
		)

	@app.route('/pedidos', methods=['GET', 'POST'])
	@login_required
	def pedidos():
		if not current_user.can_view('pedidos'):
			return _forbidden_redirect()
		selected_date = _get_selected_app_date()
		can_update = current_user.can_write('pedidos', 'update')
		can_delete_requested = current_user.can_write('pedidos', 'delete')

		pedido_id_raw = request.args.get('pedido_id', '').strip()
		pedido_id = int(pedido_id_raw) if pedido_id_raw.isdigit() else None
		is_async_request = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

		def _pedidos_post_response(target_pedido_id=None):
			if is_async_request:
				return ('', 204)
			return redirect(
				url_for(
					'pedidos',
					pedido_id=target_pedido_id if target_pedido_id else pedido_id,
					scroll_y=form_scroll if form_scroll else None,
				)
			)

		def _pedidos_post_error(message, status=409):
			if is_async_request:
				return jsonify({'ok': False, 'message': message}), status
			flash(message, 'error')
			return _pedidos_post_response(request.form.get('pedido_id') or pedido_id)

		if request.method == 'POST':
			action = request.form.get('action', '').strip()
			form_scroll = request.form.get('scroll_y', '').strip()
			if action == 'mark_sent':
				if not can_update:
					return _forbidden_redirect()
				pedido = db.session.get(ChecklistPedido, _form_record_id('id_pedido'), with_for_update=True)
				if pedido and current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'} and pedido.id_sede != current_user.id_sede:
					abort(403)
				if pedido and pedido.estado_general in {'Pendiente', 'Borrador'}:
					# The send request carries the UI snapshot; save it and dispatch atomically.
					if 'dispatch_lines' in request.form:
						try:
							lines = json.loads(request.form['dispatch_lines'])
							if not isinstance(lines, list) or not lines or len(lines) > 2000:
								raise ValueError('La selección del pedido no es válida.')
							updates, seen = [], set()
							for line in lines:
								if not isinstance(line, dict) or type(line.get('selected')) is not bool:
									raise ValueError('La selección del pedido no es válida.')
								line_id = str(line.get('id_detalle', ''))
								if not line_id.isdigit() or not 0 < int(line_id) <= 2147483647 or int(line_id) in seen:
									raise ValueError('La selección contiene líneas inválidas o repetidas.')
								seen.add(int(line_id))
								detail = DetallePedido.query.filter_by(id_detalle=int(line_id), id_pedido=pedido.id_pedido).with_for_update().populate_existing().first()
								if not detail or detail.estado_sede == 'Recibido':
									raise ValueError('Una línea ya no está disponible para enviar. Revisa el pedido.')
								quantity = float(line.get('cantidad_entregada', 0))
								if not isfinite(quantity) or quantity < 0 or (line['selected'] and quantity <= 0):
									raise ValueError('Las líneas seleccionadas deben tener una cantidad mayor a cero.')
								quantity = quantity if line['selected'] else 0.0
								updates.append((detail, quantity, quantity - (detail.cantidad_entregada or 0)))
							if not any(quantity > 0 for _, quantity, _ in updates):
								raise ValueError('Selecciona al menos una línea antes de enviar el pedido.')
							InventarioSede.query.filter(
								InventarioSede.id_sede == current_user.id_sede,
								InventarioSede.id_producto.in_({detail.id_producto for detail, _, _ in updates}),
							).order_by(InventarioSede.id_producto).with_for_update().populate_existing().all()
							# Return deselected stock before allocating the selected lines.
							for detail, quantity, delta in sorted(updates, key=lambda item: (item[2] > 0, item[0].id_producto, item[0].id_detalle)):
								_apply_dispatch_inventory_delta(current_user.id_sede, detail.id_producto, delta, pedido.id_pedido, detail.id_detalle)
								detail.cantidad_entregada = quantity
								detail.estado_sede = 'Pendiente'
						except (ValueError, TypeError, OverflowError) as exc:
							db.session.rollback()
							return _pedidos_post_error(str(exc) or 'La selección del pedido no es válida.')
					total = DetallePedido.query.filter(
						DetallePedido.id_pedido == pedido.id_pedido,
						DetallePedido.cantidad_entregada > 0,
					).count()
					if total == 0:
						return _pedidos_post_error('Selecciona al menos una linea antes de enviar el pedido.')
					else:
						pedido.estado_general = 'Enviado'
						pedido.bloqueado_almacen_en = datetime.utcnow()
						pedido.id_ultimo_usuario = current_user.id_usuario
						pedido.actualizado_en = datetime.utcnow()
						db.session.add(EventoSistema(
							modulo='checklist', id_sede=pedido.id_sede, id_usuario=current_user.id_usuario,
							origen=request.headers.get('X-Client-ID', '')[:80],
						))
						db.session.commit()
						flash('Pedido enviado a sede. Cocina confirmara solo las lineas enviadas.', 'ok')
				elif pedido and pedido.estado_general in {'Enviado', 'Finalizado'}:
					return _pedidos_post_response(pedido.id_pedido)
				else:
					return _pedidos_post_error('Pedido no encontrado o no disponible para confirmar.')
				return _pedidos_post_response(pedido.id_pedido if pedido else pedido_id)
			elif action == 'save_dispatch_line':
				if not can_update:
					return _forbidden_redirect()
				detalle = db.session.get(DetallePedido, _form_record_id('id_detalle'))
				if not detalle:
					flash('Linea no encontrada.', 'error')
					return _pedidos_post_response(request.form.get('pedido_id'))

				pedido = db.session.get(ChecklistPedido, detalle.id_pedido, with_for_update=True, populate_existing=True)
				db.session.refresh(detalle)
				if not pedido:
					flash('Pedido no encontrado.', 'error')
					return _pedidos_post_response(request.form.get('pedido_id'))
				if current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'} and pedido.id_sede != current_user.id_sede:
					abort(403)
				if pedido.estado_general == 'Finalizado' or detalle.estado_sede == 'Recibido':
					return _pedidos_post_error('No se puede modificar una linea ya recibida.')
				if pedido.estado_general == 'Enviado':
					return _pedidos_post_error('El envío ya fue confirmado. No se pueden aplicar cambios pendientes anteriores.')
				if pedido.estado_general not in {'Borrador', 'Pendiente', 'Enviado'}:
					return _pedidos_post_error('El pedido no permite cambios en su estado actual.')
				if pedido.estado_general == 'Finalizado' or detalle.estado_sede == 'Recibido':
					flash('No se puede modificar una linea ya recibida.', 'error')
					return _pedidos_post_response(pedido.id_pedido)
				if pedido.estado_general not in {'Borrador', 'Pendiente', 'Enviado'}:
					flash('El pedido no permite cambios en su estado actual.', 'error')
					return _pedidos_post_response(pedido.id_pedido)
				cantidad = _safe_float(request.form.get('cantidad_entregada'), detalle.cantidad_pedida or 0.0)
				cantidad = max(cantidad, 0.0)
				checked = request.form.get('enviar_linea') == 'on'
				if checked and cantidad <= 0:
					cantidad = max(detalle.cantidad_pedida or 0.0, 1.0)

				cantidad_anterior = _safe_float(detalle.cantidad_entregada, 0.0)
				cantidad_nueva = cantidad if checked else 0.0
				delta = cantidad_nueva - cantidad_anterior

				try:
					_apply_dispatch_inventory_delta(
						current_user.id_sede,
						detalle.id_producto,
						delta,
						detalle.id_pedido,
						detalle.id_detalle,
					)
				except ValueError as exc:
					db.session.rollback()
					flash(str(exc), 'error')
					return _pedidos_post_response(request.form.get('pedido_id'))

				detalle.cantidad_entregada = cantidad_nueva
				if detalle.estado_sede != 'Recibido':
					detalle.estado_sede = 'Pendiente'
				pedido.id_ultimo_usuario = current_user.id_usuario
				pedido.actualizado_en = datetime.utcnow()
				db.session.commit()
				return _pedidos_post_response(request.form.get('pedido_id'))
			elif action == 'delete_requested_order':
				if not can_delete_requested:
					return _forbidden_redirect()
				pedido = db.session.get(ChecklistPedido, _form_record_id('id_pedido'))
				if not pedido:
					flash('Pedido no encontrado.', 'error')
					return _pedidos_post_response(pedido_id)
				if pedido.estado_general != 'Borrador' or not _is_lima_day(pedido.fecha, _get_operation_date().date()):
					return _pedidos_post_error('Solo se pueden eliminar borradores del dia actual. Los pedidos enviados e historicos se conservan.')

				deleted_sede_id = pedido.id_sede
				deleted_turno_id = pedido.id_turno
				DetallePedido.query.filter_by(id_pedido=pedido.id_pedido).delete(synchronize_session=False)
				db.session.delete(pedido)

				# Si ya no quedan pedidos cerrados para ese alcance y fecha,
				# vuelve a crear lista editable desde las plantillas de cada usuario.
				scope_users = Usuario.query.join(Rol, Rol.id_rol == Usuario.id_rol).filter(
					Usuario.id_sede == deleted_sede_id,
					Usuario.id_turno == deleted_turno_id,
					Rol.nombre_rol.in_(['cocinero', 'admin_sala']),
				).all()
				for scope_user in scope_users:
					_build_checklist_from_template_if_needed(scope_user, selected_date)

				db.session.commit()
				flash('Pedido eliminado correctamente. Cocina puede volver a generar su lista.', 'ok')
				return _pedidos_post_response(None)
			else:
				if not current_user.can_write('pedidos', 'insert'):
					return _forbidden_redirect()
				if not current_user.id_sede or not current_user.id_turno:
					return _pedidos_post_error('Asigna una sede y un turno antes de crear pedidos.')
				db.session.query(Usuario.id_usuario).filter(
					Usuario.id_sede == current_user.id_sede,
					Usuario.id_turno == current_user.id_turno,
				).order_by(Usuario.id_usuario.asc()).with_for_update().all()
				existing_order = _consolidate_open_checklists_for_scope(current_user, selected_date)
				if existing_order:
					return _pedidos_post_error(
						f'Ya existe el pedido #{existing_order.id_pedido} abierto para esta sede y turno. '
						'Agrega los productos a esa lista en lugar de crear otra.'
					)

				pedido = ChecklistPedido(
					id_sede=current_user.id_sede,
					id_turno=current_user.id_turno,
					id_usuario=current_user.id_usuario,
					fecha=datetime.combine(selected_date, datetime.min.time()),
					creado_en=datetime.utcnow(),
					id_ultimo_usuario=current_user.id_usuario,
					estado_general='Pendiente',
				)
				db.session.add(pedido)
				db.session.flush()

				db.session.add(
					DetallePedido(
						id_pedido=pedido.id_pedido,
						id_usuario=current_user.id_usuario,
						id_producto=request.form.get('id_producto'),
						cantidad_pedida=float(request.form.get('cantidad_pedida', 0)),
					)
				)
				db.session.commit()
				flash('Pedido creado.', 'ok')
				if is_async_request:
					return ('', 204)
				return redirect(url_for('pedidos', pedido_id=pedido.id_pedido))

		pedidos_query = db.session.query(ChecklistPedido, Sede, Turno).outerjoin(
			Sede, Sede.id_sede == ChecklistPedido.id_sede
		).outerjoin(
			Turno, Turno.id_turno == ChecklistPedido.id_turno
		)
		pedidos_query = pedidos_query.filter(_lima_day_filter(ChecklistPedido.fecha, selected_date))
		requested_site = request.args.get('sede', type=int)
		if requested_site is not None:
			pedidos_query = pedidos_query.filter(ChecklistPedido.id_sede == requested_site)
		if current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'}:
			pedidos_query = pedidos_query.filter(ChecklistPedido.id_sede == current_user.id_sede)
		pedidos_query = pedidos_query.order_by(ChecklistPedido.id_pedido.desc())
		candidate_rows = pedidos_query.all()
		candidate_ids = [pedido.id_pedido for pedido, _, _ in candidate_rows]
		item_counts = dict(db.session.query(
			DetallePedido.id_pedido, db.func.count(DetallePedido.id_detalle)
		).filter(
			DetallePedido.id_pedido.in_(candidate_ids),
			DetallePedido.cantidad_pedida > 0,
		).group_by(DetallePedido.id_pedido).all()) if candidate_ids else {}
		best_by_scope = {}
		row_scope_by_id = {}
		for row in candidate_rows:
			pedido, _, turno = row
			scope = (pedido.id_sede, _pedido_turno_key(turno, pedido.id_turno))
			row_scope_by_id[pedido.id_pedido] = scope
			priority = (
				_pedido_status_priority(pedido, item_counts.get(pedido.id_pedido, 0)),
				item_counts.get(pedido.id_pedido, 0),
				pedido.creado_en or pedido.fecha or datetime.min,
				pedido.id_pedido,
			)
			if scope not in best_by_scope or priority > best_by_scope[scope][0]:
				best_by_scope[scope] = (priority, row)
		winner_by_scope = {scope: value[1] for scope, value in best_by_scope.items()}
		winner_ids = {row[0].id_pedido for row in winner_by_scope.values()}
		pedido_rows = [row for row in candidate_rows if row[0].id_pedido in winner_ids][:80]
		if pedido_id in row_scope_by_id and pedido_id not in winner_ids:
			pedido_id = winner_by_scope[row_scope_by_id[pedido_id]][0].id_pedido

		group_rows = defaultdict(list)
		for row in pedido_rows:
			pedido, _, turno = row
			group_rows[_pedido_turno_key(turno, pedido.id_turno)].append(row)
		turno_groups = []
		for key, label in (('manana', '1. Turno Mañana'), ('noche', '2. Turno Noche')):
			rows = group_rows.pop(key, [])
			rows.sort(key=lambda row: (
				row[0].estado_general in {'Enviado', 'Finalizado', 'Recibido', 'Despachado'},
				-row[0].id_pedido,
			))
			turno_groups.append({'key': key, 'label': label, 'rows': rows})
		for index, key in enumerate(sorted(group_rows), start=3):
			rows = group_rows[key]
			rows.sort(key=lambda row: (
				row[0].estado_general in {'Enviado', 'Finalizado', 'Recibido', 'Despachado'},
				-row[0].id_pedido,
			))
			label = rows[0][2].nombre_turno if rows[0][2] else key.replace('_', ' ').title()
			turno_groups.append({'key': key, 'label': f'{index}. Turno {label}', 'rows': rows})

		if pedido_id is None and pedido_rows:
			pedido_id = pedido_rows[0][0].id_pedido

		selected_pedido = None
		selected_items = []
		selected_sede_nombre = ''
		selected_turno_nombre = ''
		selected_actor_name = ''
		selected_actor_role = ''
		selected_uploaded_at = None
		selected_last_updated_at = None
		selected_uploaded_display = ''
		selected_last_updated_display = ''
		if pedido_id is not None:
			selected_pedido = ChecklistPedido.query.get(pedido_id)
			if selected_pedido:
				selected_uploaded_at = selected_pedido.creado_en
				selected_last_updated_at = selected_pedido.actualizado_en
				selected_uploaded_display = _pedido_audit_timestamp(selected_uploaded_at)
				selected_last_updated_display = _pedido_audit_timestamp(selected_last_updated_at)
				if current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'} and selected_pedido.id_sede != current_user.id_sede:
					abort(403)
				selected_items_query = db.session.query(DetallePedido, Producto).join(
					Producto, Producto.id_producto == DetallePedido.id_producto
				).filter(
					DetallePedido.id_pedido == selected_pedido.id_pedido,
					DetallePedido.cantidad_pedida > 0,
				)
				if current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'}:
					selected_items_query = selected_items_query.filter(
						or_(
							DetallePedido.id_usuario == current_user.id_usuario,
							DetallePedido.id_usuario.is_(None),
						)
					)
				selected_items = _deduplicate_pedido_products(selected_items_query.order_by(
					Producto.id_area.asc(), db.func.lower(Producto.nombre_producto).asc(),
				).all())
				_attach_request_metadata(selected_items, selected_pedido.id_usuario)

				# Nombre legible de sede/turno para la UI de impresión
				if selected_pedido:
					last_user = db.session.get(
						Usuario,
						selected_pedido.id_ultimo_usuario or selected_pedido.id_usuario,
					)
					if last_user:
						selected_actor_name = last_user.nombre_completo or last_user.username or last_user.id_usuario
						last_role = db.session.get(Rol, last_user.id_rol) if last_user.id_rol else None
						selected_actor_role = role_label(last_role.nombre_rol) if last_role else 'Sin rol'
					if selected_pedido.id_sede:
						sede_obj = Sede.query.get(selected_pedido.id_sede)
						selected_sede_nombre = sede_obj.nombre_sede if sede_obj else ''
					if selected_pedido.id_turno:
						turno_obj = Turno.query.get(selected_pedido.id_turno)
						selected_turno_nombre = _pedido_turno_label(turno_obj)

		pedido_area_map = {p.id_pedido: '-' for p, _, _ in pedido_rows}
		area_groups = defaultdict(set)
		if pedido_area_map:
			area_rows = db.session.query(DetallePedido.id_pedido, Producto.area).join(Producto, Producto.id_producto == DetallePedido.id_producto).filter(DetallePedido.id_pedido.in_(pedido_area_map)).distinct().all()
			for order_id, name in area_rows:
				if name:
					area_groups[order_id].add(_normalize_area(name).title())
			for order_id, names in area_groups.items():
				pedido_area_map[order_id] = ', '.join(sorted(names))

		return render_template(
			'dashboard/pedidos.html',
			allowed_views=_allowed_views(current_user),
			pedido_rows=pedido_rows,
			turno_groups=turno_groups,
			selected_pedido=selected_pedido,
			selected_items=selected_items,
			pedido_area_map=pedido_area_map,
			turno_labels={pedido.id_pedido: _pedido_turno_label(turno) for pedido, _, turno in pedido_rows},
			requested_site=requested_site,
			productos=Producto.query.order_by(Producto.nombre_producto).all(),
			can_insert=current_user.can_write('pedidos', 'insert'),
			selected_sede_nombre=selected_sede_nombre,
			selected_turno_nombre=selected_turno_nombre,
			selected_actor_name=selected_actor_name,
			selected_actor_role=selected_actor_role,
			selected_uploaded_at=selected_uploaded_at,
			selected_last_updated_at=selected_last_updated_at,
			selected_uploaded_display=selected_uploaded_display,
			selected_last_updated_display=selected_last_updated_display,
			can_update=can_update,
			can_delete_requested=can_delete_requested,
		)

	@app.route('/pedidos/<int:id_pedido>/imprimir', methods=['GET', 'POST'])
	@login_required
	def imprimir_pedido(id_pedido):
		if not current_user.can_view('pedidos'):
			return _forbidden_redirect()

		pedido = db.session.get(ChecklistPedido, id_pedido)
		if not pedido:
			flash('Pedido no encontrado.', 'error')
			return redirect(url_for('pedidos'))
		if current_user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'} and pedido.id_sede != current_user.id_sede:
			return _forbidden_redirect()

		formato = request.values.get('formato', 'A4')
		if formato not in {'A4', '80mm'}:
			formato = 'A4'
		items = db.session.query(DetallePedido, Producto).join(
			Producto, Producto.id_producto == DetallePedido.id_producto
		).filter(
			DetallePedido.id_pedido == pedido.id_pedido,
			DetallePedido.cantidad_pedida > 0,
		).order_by(Producto.id_area.asc(), Producto.nombre_producto.asc()).all()
		selected_ids = request.args.getlist('selected', type=int)
		if selected_ids:
			items = [(d, p) for d, p in items if d.id_detalle in selected_ids]
		if request.method == 'POST' and 'dispatch_lines' in request.form:
			from types import SimpleNamespace
			try:
				lines = json.loads(request.form['dispatch_lines'])
				if not isinstance(lines, list):
					raise ValueError()
				known = {detail.id_detalle for detail, _ in items}
				snapshot = {}
				for line in lines:
					key = int(line['id_detalle'])
					quantity = float(line['cantidad_entregada'])
					if key not in known or key in snapshot or type(line['selected']) is not bool or not isfinite(quantity) or quantity < 0:
						raise ValueError()
					snapshot[key] = quantity if line['selected'] else 0
			except (ValueError, TypeError, KeyError):
				abort(400, description='La selección de impresión no es válida.')
			# Detached presentation values: printing never commits a dispatch or stock change.
			items = [(SimpleNamespace(**{column.key: (snapshot.get(detail.id_detalle, detail.cantidad_entregada)
				if column.key == 'cantidad_entregada' else getattr(detail, column.key))
				for column in DetallePedido.__table__.columns}), product) for detail, product in items]
		_attach_request_metadata(items, pedido.id_usuario)
		ticket_sending_groups = _pedido_ticket_groups(items, sent=True)
		ticket_missing_groups = _pedido_ticket_groups(items, sent=False)
		ticket_accounts = sorted({
			f"{detail.solicitante_nombre} ({_pedido_ticket_destination(detail.area_destino or product.area)})"
			for detail, product in items
		})
		ticket_registered_at = _pedido_ticket_timestamp(pedido.creado_en)
		ticket_delivery_date = pedido.fecha.strftime('%d/%m/%y') if pedido.fecha else ''
		items = _deduplicate_pedido_products(items)
		items.sort(key=lambda pair: ((pair[1].id_area or '').casefold(), pair[1].nombre_producto.casefold()))
		sede = db.session.get(Sede, pedido.id_sede) if pedido.id_sede else None
		turno = db.session.get(Turno, pedido.id_turno) if pedido.id_turno else None
		return render_template(
			'dashboard/pedido_print.html',
			pedido=pedido,
			items=items,
			sede=sede,
			turno=turno,
			formato=formato,
			ticket_sending_groups=ticket_sending_groups,
			ticket_missing_groups=ticket_missing_groups,
			ticket_accounts=ticket_accounts,
			ticket_registered_at=ticket_registered_at,
			ticket_delivery_date=ticket_delivery_date,
		)

	@app.post('/api/checklist/batch')
	@login_required
	def checklist_batch():
		if not current_user.can_view('checklist'):
			abort(403)
		payload = request.get_json(silent=True)
		changes = payload.get('changes') if isinstance(payload, dict) else None
		if not isinstance(changes, list) or not 1 <= len(changes) <= 50:
			return jsonify(ok=False, message='Lote de checklist inválido.'), 400
		selected_date = _get_selected_app_date()
		if message := _checklist_date_error(current_user, selected_date, writing=True):
			return jsonify(ok=False, message=message), 409
		begin_local_operation()
		applied = []
		failure = None
		for change in changes:
			try:
				with db.session.begin_nested():
					if not isinstance(change, dict):
						abort(400)
					client_uuid = change.get('client_uuid')
					fields = change.get('fields')
					if not isinstance(client_uuid, str) or not re.fullmatch(r'[a-f0-9-]{36}', client_uuid):
						abort(400)
					if not isinstance(fields, dict) or any(not isinstance(value, str) for value in fields.values()):
						abort(400)
					if fields.get('action') not in {'qty_plus', 'qty_minus', 'qty_clear', 'qty_set', 'confirm_item'}:
						abort(400)
					form = MultiDict(fields)
					_, duplicate = reserve_client_operation(client_uuid, ['checklist-batch', selected_date.isoformat(), fields])
					if not duplicate:
						_apply_checklist_quantity(current_user, selected_date, form, form, check_expected=True)
				applied.append(client_uuid)
			except HTTPException as exc:
				failure = exc.description
				break
		if applied:
			db.session.add(EventoSistema(
				modulo='checklist', id_sede=current_user.id_sede, id_usuario=current_user.id_usuario,
				origen=request.headers.get('X-Client-ID', '')[:80],
			))
		db.session.commit()
		return jsonify(applied=applied, message=failure)

	@app.route('/checklist', methods=['GET', 'POST'])
	@login_required
	def checklist():
		if not current_user.can_view('checklist'):
			return _forbidden_redirect()
		selected_date = _get_selected_app_date()
		if message := _checklist_date_error(current_user, selected_date, request.method == 'POST'):
			if request.method == 'POST' or request.headers.get('X-Operation-Date'):
				return jsonify(ok=False, message=message), 409
			abort(409, description=message)
		historical = selected_date < _get_operation_date().date()
		if request.method == 'POST' and request.form.get('action') in {'qty_plus', 'qty_minus', 'qty_clear', 'qty_set', 'confirm_item'}:
			return _save_checklist_quantity(current_user, selected_date)
		if request.method == 'POST' and request.form.get('action') == 'new_list':
			if not current_user.can_write('checklist', 'insert') or not current_user.id_sede or not current_user.id_turno:
				abort(403)
			order = _build_checklist_from_template_if_needed(current_user, selected_date, force_new=True)
			if order is None:
				abort(409)
			db.session.commit()
			return redirect(url_for('checklist', pedido_id=order.id_pedido, fecha=selected_date.isoformat(), tab='list'))
		is_admin_general = current_user.rol_nombre == 'admin_general'
		selected_pedido_raw = request.values.get('pedido_id', '').strip()
		selected_pedido_id = int(selected_pedido_raw) if selected_pedido_raw.isdigit() else None
		checklist_selector_options = []
		selected_filter_turno = request.values.get('f_turno', '').strip()
		selected_filter_sede = request.values.get('f_sede', '').strip()
		selected_filter_area = request.values.get('f_area', '').strip().lower()
		selected_filter_user = request.values.get('f_user', '').strip()
		is_async_request = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
		admin_turno_options = []
		admin_sede_options = []
		admin_area_options = []
		admin_user_options = []
		checklist_user_options = []
		can_edit_selected_user = True

		if not is_admin_general:
			if selected_pedido_id and not _visible_checklist_scope(current_user, selected_date).filter(ChecklistPedido.id_pedido == selected_pedido_id).first():
				abort(404)
			selected_order = db.session.get(ChecklistPedido, selected_pedido_id) if selected_pedido_id else None
			seeded_checklist = None
			if not historical and not _checklist_warehouse_locked(selected_order):
				seeded_checklist = _build_checklist_from_template_if_needed(current_user, selected_date)
			if seeded_checklist is not None:
				if request.method == 'GET':
					if db.session.new or db.session.dirty or db.session.deleted:
						db.session.commit()
				else:
					db.session.flush()
			scope_users = [current_user] if historical else _checklist_scope_users(current_user)
			checklist_user_options = [
				{'id': scope_user.id_usuario, 'label': scope_user.username}
				for scope_user in sorted(scope_users, key=lambda item: (item.username or '').lower())
			]
			allowed_user_ids = {option['id'] for option in checklist_user_options}
			if not selected_filter_user or selected_filter_user not in allowed_user_ids:
				selected_filter_user = current_user.id_usuario

		active_checklist = None
		visible_checklist = None
		if is_admin_general:
			admin_rows = db.session.query(ChecklistPedido, Sede, Turno, Usuario).outerjoin(
				Sede, Sede.id_sede == ChecklistPedido.id_sede
			).outerjoin(
				Turno, Turno.id_turno == ChecklistPedido.id_turno
			).outerjoin(
				Usuario, Usuario.id_usuario == ChecklistPedido.id_usuario
			).filter(
				_lima_day_filter(ChecklistPedido.fecha, selected_date)
			).order_by(ChecklistPedido.id_pedido.desc()).all()

			turno_map = {}
			for _, _, turno, _ in admin_rows:
				if turno:
					turno_map[turno.id_turno] = turno.nombre_turno
			admin_turno_options = [
				{'id': turno_id, 'label': f"{turno_label} ({turno_id})"}
				for turno_id, turno_label in sorted(turno_map.items(), key=lambda item: (item[1] or '', item[0] or ''))
			]
			if not selected_filter_turno and admin_turno_options:
				selected_filter_turno = admin_turno_options[0]['id']

			rows_by_turno = [row for row in admin_rows if not selected_filter_turno or (row[2] and row[2].id_turno == selected_filter_turno)]

			sede_map = {}
			for _, sede, _, _ in rows_by_turno:
				if sede:
					sede_map[sede.id_sede] = sede.nombre_sede
			admin_sede_options = [
				{'id': str(sede_id), 'label': sede_name}
				for sede_id, sede_name in sorted(sede_map.items(), key=lambda item: (item[1] or '', item[0]))
			]
			if not selected_filter_sede and admin_sede_options:
				selected_filter_sede = admin_sede_options[0]['id']

			rows_by_sede = [
				row for row in rows_by_turno
				if not selected_filter_sede or (row[1] and str(row[1].id_sede) == selected_filter_sede)
			]
			pedido_ids_by_sede = [pedido.id_pedido for pedido, _, _, _ in rows_by_sede]

			for pedido, sede, turno, usuario in rows_by_sede:
				checklist_selector_options.append({
					'id_pedido': pedido.id_pedido,
					'label': f"#{pedido.id_pedido} | {usuario.username if usuario else '-'} | {sede.nombre_sede if sede else '-'} | {turno.nombre_turno if turno else '-'} | {pedido.estado_general}",
				})

			if selected_pedido_id and selected_pedido_id in pedido_ids_by_sede:
				visible_checklist = ChecklistPedido.query.get(selected_pedido_id)
			elif rows_by_sede:
				visible_checklist = rows_by_sede[0][0]
				selected_pedido_id = visible_checklist.id_pedido
			else:
				selected_pedido_id = None

			if pedido_ids_by_sede:
				area_rows = db.session.query(Producto.area).join(
					DetallePedido, DetallePedido.id_producto == Producto.id_producto
				).filter(
					DetallePedido.id_pedido.in_(pedido_ids_by_sede)
				).distinct().all()
				area_values = [(_slugify(area_name) if area_name else '') for (area_name,) in area_rows if area_name]
				admin_area_options = [
					{'id': area_value, 'label': area_value.replace('_', ' ').title()}
					for area_value in sorted(set(area_values))
				]
				if selected_filter_area and selected_filter_area not in {option['id'] for option in admin_area_options}:
					selected_filter_area = ''

				user_query = db.session.query(Usuario.id_usuario, Usuario.username).join(
					DetallePedido, DetallePedido.id_usuario == Usuario.id_usuario
				).join(
					Producto, Producto.id_producto == DetallePedido.id_producto
				).filter(
					DetallePedido.id_pedido.in_(pedido_ids_by_sede)
				)
				if selected_filter_area:
					user_query = user_query.filter(db.func.lower(Producto.area) == selected_filter_area)
				user_rows = user_query.distinct().all()
				admin_user_options = [
					{'id': user_id, 'label': username}
					for user_id, username in sorted(user_rows, key=lambda item: (item[1] or '').lower())
				]
				if selected_filter_user and selected_filter_user not in {option['id'] for option in admin_user_options}:
					selected_filter_user = ''

			if visible_checklist:
				active_checklist = visible_checklist
		else:
			active_checklist = _get_active_checklist(current_user, selected_date)
			visible_checklist = active_checklist or _get_visible_checklist(current_user, selected_date)

		if request.method == 'POST':
			if current_user.rol_nombre == 'cocinero' and visible_checklist:
				order = db.session.get(ChecklistPedido, visible_checklist.id_pedido, populate_existing=True, with_for_update=True)
				if _checklist_warehouse_locked(order):
					return jsonify(ok=False, message='Bloqueado por Almacén. La lista está disponible solo para consulta.'), 409
			action = request.form.get('action', '').strip()
			if action in {'qty_set', 'qty_plus', 'qty_minus', 'qty_clear', 'remove_item', 'remove_selected'} and not (current_user.can_write('checklist', 'update') or current_user.rol_nombre == 'cocinero'):
				abort(403)
			if not current_user.can_write('checklist', 'insert'):
				return _forbidden_redirect()

			is_viewing_other_user = bool(
				not is_admin_general and selected_filter_user and selected_filter_user != current_user.id_usuario
			)
			if is_viewing_other_user and action in {
				'add_item', 'remove_selected', 'qty_plus', 'qty_minus', 'qty_clear', 'qty_set', 'remove_item', 'send_list', 'confirm_item'
			}:
				flash('Solo puedes editar tu propia lista. La vista de otro usuario es solo lectura.', 'error')
				db.session.rollback()
				return redirect(
					url_for(
						'checklist',
						tab=request.form.get('next_tab', request.args.get('tab', 'view')).strip() or 'view',
					fecha=selected_date.isoformat(),
						q=request.form.get('q', request.args.get('q', '')).strip(),
						f_user=selected_filter_user or None,
					)
				)

			if action == 'import_template':
				if not can_edit_selected_user:
					return _forbidden_redirect()

				upload = request.files.get('template_file')
				if not upload or not upload.filename:
					flash('Debes seleccionar un archivo JSON.', 'error')
					return redirect(url_for('checklist', tab='edit', f_user=selected_filter_user or None))

				try:
					payload = json.loads(upload.read().decode('utf-8'))
				except Exception:
					flash('El archivo no es un JSON valido.', 'error')
					return redirect(url_for('checklist', tab='edit', f_user=selected_filter_user or None))

				target_user = current_user
				if is_admin_general and selected_filter_user:
					target_user = db.session.get(Usuario, selected_filter_user) or current_user

				result = _replace_template_from_import(target_user, target_user.id_usuario, payload)
				db.session.commit()
				_build_checklist_from_template_if_needed(target_user, selected_date)
				_sync_open_checklists_with_template(target_user, selected_date)
				flash(
					f"Plantilla importada. Productos agregados: {result['importados']}. Omitidos: {result['omitidos']}",
					'ok',
				)
				return redirect(url_for('checklist', tab='edit', f_user=selected_filter_user or None))

			def _get_target_detail():
				detail_query = DetallePedido.query.filter_by(
					id_detalle=_form_record_id('id_detalle'),
					id_pedido=active_checklist.id_pedido if active_checklist else None,
				)
				if is_admin_general and selected_filter_user:
					detail_query = detail_query.filter_by(id_usuario=selected_filter_user)
				elif not is_admin_general:
					detail_query = detail_query.filter_by(id_usuario=current_user.id_usuario)
				return detail_query.first()

			if action == 'add_item':
				id_producto = request.form.get('id_producto', '').strip()
				if not id_producto:
					flash('Producto invalido.', 'error')
				elif is_admin_general and active_checklist and selected_filter_user:
					exists = DetallePedido.query.filter_by(
						id_pedido=active_checklist.id_pedido,
						id_usuario=selected_filter_user,
						id_producto=id_producto,
					).first()
					if exists:
						flash('Ese producto ya esta en la lista de ese usuario.', 'ok')
					else:
						db.session.add(
							DetallePedido(
								id_pedido=active_checklist.id_pedido,
								id_usuario=selected_filter_user,
								id_producto=id_producto,
								cantidad_pedida=0.0,
								estado_sede='Pendiente',
							)
						)
						flash('Producto agregado a la lista del usuario seleccionado.', 'ok')
				else:
					exists = _template_scope_query(current_user).filter_by(id_producto=id_producto).first()
					if exists:
						flash('Ese producto ya esta en tu plantilla.', 'ok')
					else:
						db.session.add(
							PlantillaChecklistItem(
								id_usuario=current_user.id_usuario,
								id_sede=current_user.id_sede,
								id_turno=current_user.id_turno,
								area=_preferred_area_for_user(current_user),
								id_producto=id_producto,
							)
						)
						flash('Producto agregado a tu plantilla personal.', 'ok')
				if not is_admin_general:
					_build_checklist_from_template_if_needed(current_user, selected_date)
					_sync_open_checklists_with_template(current_user, selected_date)

			elif action == 'remove_selected':
				id_producto = request.form.get('id_producto', '').strip()
				if not id_producto:
					flash('Producto invalido.', 'error')
				elif is_admin_general and active_checklist and selected_filter_user:
					item = DetallePedido.query.filter_by(
						id_pedido=active_checklist.id_pedido,
						id_usuario=selected_filter_user,
						id_producto=id_producto,
					).first()
					if item:
						db.session.delete(item)
						flash('Producto quitado de la lista del usuario seleccionado.', 'ok')
				else:
					removed_count = _template_scope_query(current_user).filter_by(id_producto=id_producto).delete(synchronize_session=False)
					if removed_count:
						flash('Producto quitado de tu plantilla personal.', 'ok')
					if not is_admin_general:
						_build_checklist_from_template_if_needed(current_user, selected_date)
						_sync_open_checklists_with_template(current_user, selected_date)

			elif action == 'qty_plus':
				if not active_checklist or (not is_admin_general and active_checklist.estado_general not in {'Borrador', 'Pendiente'}):
					flash('La lista ya fue enviada.', 'error')
				else:
					detalle = _get_target_detail()
					if detalle:
						detalle.cantidad_pedida = max((detalle.cantidad_pedida or 0.0) + 1.0, 0.0)

			elif action == 'qty_minus':
				if not active_checklist or (not is_admin_general and active_checklist.estado_general not in {'Borrador', 'Pendiente'}):
					flash('La lista ya fue enviada.', 'error')
				else:
					detalle = _get_target_detail()
					if detalle:
						actual = max(_safe_float(detalle.cantidad_pedida, 0.0), 0.0)
						if actual > 1.0:
							detalle.cantidad_pedida = actual - 1.0

			elif action == 'qty_clear':
				if not active_checklist or (not is_admin_general and active_checklist.estado_general not in {'Borrador', 'Pendiente'}):
					flash('La lista ya fue enviada.', 'error')
				else:
					detalle = _get_target_detail()
					if detalle:
						detalle.cantidad_pedida = 0.0

			elif action == 'qty_set':
				if not active_checklist or (not is_admin_general and active_checklist.estado_general not in {'Borrador', 'Pendiente'}):
					flash('La lista ya fue enviada.', 'error')
				else:
					detalle = _get_target_detail()
					if detalle:
						cantidad = max(_safe_float(request.form.get('cantidad_pedida'), detalle.cantidad_pedida or 0.0), 0.0)
						detalle.cantidad_pedida = cantidad

			elif action == 'remove_item':
				if not active_checklist or (not is_admin_general and active_checklist.estado_general not in {'Borrador', 'Pendiente'}):
					flash('La lista ya fue enviada.', 'error')
				else:
					detalle = _get_target_detail()
					if detalle:
						db.session.delete(detalle)
						flash('Producto quitado de la lista.', 'ok')

			elif action == 'send_list':
				if not active_checklist:
					flash('No hay lista para enviar.', 'error')
				elif active_checklist.estado_general != 'Borrador':
					flash('La lista ya fue enviada.', 'error')
				elif DetallePedido.query.filter(
					DetallePedido.id_pedido == active_checklist.id_pedido,
					DetallePedido.cantidad_pedida > 0,
				).count() == 0:
					flash('Agrega productos antes de enviar.', 'error')
				else:
					active_checklist.estado_general = 'Pendiente'
					flash('Lista enviada. Esperando a almacén.', 'ok')


			if active_checklist and action in {
				'add_item', 'remove_selected', 'qty_plus', 'qty_minus', 'qty_clear',
				'qty_set', 'remove_item', 'send_list',
			}:
				active_checklist.id_ultimo_usuario = current_user.id_usuario
				active_checklist.actualizado_en = datetime.utcnow()
			db.session.commit()
			scroll_y = request.form.get('scroll_y', '').strip()
			if is_async_request:
				return ('', 204)
			return redirect(
				url_for(
					'checklist',
					tab=request.form.get('next_tab', request.args.get('tab', 'view')).strip() or 'view',
					q=request.form.get('q', request.args.get('q', '')).strip(),
					scroll_y=scroll_y if scroll_y else None,
					pedido_id=request.form.get('pedido_id', str(active_checklist.id_pedido if active_checklist else '')).strip(),
					f_turno=request.form.get('f_turno', selected_filter_turno).strip() if is_admin_general else None,
					f_sede=request.form.get('f_sede', selected_filter_sede).strip() if is_admin_general else None,
					f_area=request.form.get('f_area', selected_filter_area).strip() if is_admin_general else None,
					f_user=request.form.get('f_user', selected_filter_user).strip() or None,
				)
			)

		if not is_admin_general:
			active_checklist = _get_active_checklist(current_user, selected_date)
			visible_checklist = active_checklist or _get_visible_checklist(current_user, selected_date)

		if not is_admin_general:
			selected_pedido_id = visible_checklist.id_pedido if visible_checklist else None
			checklist_selector_options = [
				{'id_pedido': order.id_pedido, 'label': f'Lista #{order.id_pedido} - {order.estado_general}'}
				for order in _checklist_base_query(current_user, selected_date).order_by(ChecklistPedido.id_pedido.desc()).all()
			]
		checklist_items = _get_checklist_items(
			visible_checklist,
			include_all=is_admin_general,
			user=current_user,
			target_user_id=selected_filter_user if (is_admin_general or selected_filter_user) else '',
			target_area=selected_filter_area if is_admin_general else '',
		)
		active_items = _get_checklist_items(
			active_checklist,
			include_all=is_admin_general,
			user=current_user,
			target_user_id=selected_filter_user if (is_admin_general or selected_filter_user) else '',
			target_area=selected_filter_area if is_admin_general else '',
		)
		active_positive_items = [row for row in active_items if _safe_float(row[0].cantidad_pedida, 0.0) > 0]
		visible_positive_items = [row for row in checklist_items if _safe_float(row[0].cantidad_pedida, 0.0) > 0]
		if is_admin_general and active_checklist and selected_filter_user:
			selected_product_ids = {
				row.id_producto
				for row in DetallePedido.query.filter_by(
					id_pedido=active_checklist.id_pedido,
					id_usuario=selected_filter_user,
				).all()
			}
		elif not is_admin_general and selected_filter_user and selected_filter_user != current_user.id_usuario:
			selected_product_ids = _get_template_product_ids_for_user(current_user, selected_filter_user)
		else:
			selected_product_ids = _get_template_product_ids(current_user)
		can_edit_selected_user = is_admin_general or not selected_filter_user or selected_filter_user == current_user.id_usuario
		warehouse_locked = current_user.rol_nombre == 'cocinero' and _checklist_warehouse_locked(visible_checklist)
		read_only = warehouse_locked or (historical and current_user.rol_nombre in {'admin_sala', 'cocinero'} and (not visible_checklist or visible_checklist.estado_general != 'Pendiente'))
		can_receive = can_edit_selected_user and current_user.can_write('checklist', 'insert')
		can_edit_selected_user = can_edit_selected_user and not read_only
		selected_q = request.args.get('q', '').strip()
		catalog_sede_id = current_user.id_sede
		if is_admin_general and selected_filter_sede:
			try:
				catalog_sede_id = int(selected_filter_sede)
			except (TypeError, ValueError):
				catalog_sede_id = current_user.id_sede
		catalog_products = _get_checklist_catalog(current_user, selected_q, id_sede=catalog_sede_id)
		all_catalog_products = catalog_products if not selected_q else _get_checklist_catalog(current_user, '', id_sede=catalog_sede_id)
		active_tab = request.args.get('tab', 'view').strip().lower() or 'view'
		if read_only or active_tab not in {'view', 'list', 'edit'}:
			active_tab = 'view'
		return render_template(
			'dashboard/checklist.html',
			allowed_views=_allowed_views(current_user),
			current_checklist=visible_checklist,
			active_checklist=active_checklist,
			checklist_items=checklist_items,
			active_items=active_items,
			active_positive_items=active_positive_items,
			visible_positive_items=visible_positive_items,
			selected_product_ids=selected_product_ids,
			catalog_products=catalog_products,
			all_catalog_products=all_catalog_products,
			active_tab=active_tab,
			selected_q=selected_q,
			is_admin_general=is_admin_general,
			checklist_selector_options=checklist_selector_options,
			selected_pedido_id=selected_pedido_id,
			selected_filter_turno=selected_filter_turno,
			selected_filter_sede=selected_filter_sede,
			selected_filter_area=selected_filter_area,
			selected_filter_user=selected_filter_user,
			admin_turno_options=admin_turno_options,
			admin_sede_options=admin_sede_options,
			admin_area_options=admin_area_options,
			admin_user_options=admin_user_options,
			checklist_user_options=checklist_user_options,
			can_edit_selected_user=can_edit_selected_user,
			can_receive=can_receive,
			can_insert=not read_only and current_user.can_write('checklist', 'insert'),
			read_only=read_only, warehouse_locked=warehouse_locked,
		)

	@app.get('/api/offline/bootstrap')
	@login_required
	def offline_bootstrap():
		user = current_user
		modules = [url_for(module) for module in ('dashboard', 'checklist', 'arqueo', 'pedidos') if user.can_view(module)]
		sites = Sede.query
		areas = Area.query
		if user.rol_nombre not in {'admin_general', 'admin_almacen', 'personal_prod'}:
			sites = sites.filter(Sede.id_sede == user.id_sede)
			areas = areas.join(AreaSede, AreaSede.id_area == Area.id_area).filter(AreaSede.id_sede == user.id_sede)
		products = Producto.query.filter(Producto.id_producto.in_(_get_template_product_ids(user))).all() if user.can_view('checklist') else []
		concepts = CatalogoConceptoEgreso.query.filter_by(activo=True).all() if user.can_view('arqueo') else []
		return jsonify(
			user={'id': user.id_usuario, 'username': user.username, 'rol': user.rol_nombre,
				'id_sede': user.id_sede, 'id_turno': user.id_turno},
			date=_get_selected_app_date().isoformat(), modules=modules,
			views=[
				url_for('checklist', tab=tab, f_user=user.id_usuario if user.rol_nombre != 'admin_general' else None)
				for tab in ('view', 'list', 'edit')
			] if '/checklist' in modules else [],
			sites=[{'id': site.id_sede, 'label': site.nombre_sede} for site in sites.all()],
			areas=[{'id': area.id_area, 'label': area.nombre_area} for area in areas.all()],
			checklist=[{'id': product.id_producto, 'label': product.nombre_producto, 'area': product.area} for product in products],
			expenseConcepts=[{'id': concept.id_concepto, 'label': concept.nombre} for concept in concepts],
		)

	@app.route('/manifest.webmanifest')
	def manifest():
		response = send_from_directory(app.static_folder, 'manifest.webmanifest')
		response.headers['Content-Type'] = 'application/manifest+json'
		response.headers['Cache-Control'] = 'no-cache'
		return response

	@app.route('/service-worker.js')
	def service_worker():
		response = send_from_directory(app.static_folder, 'js/service-worker.js')
		cache_version = app.config['P29_CACHE_VERSION']
		response.direct_passthrough = False
		response.set_data(response.get_data().replace(b'__CACHE_VERSION__', cache_version.encode('ascii')))
		response.headers['Content-Type'] = 'application/javascript'
		response.headers['Service-Worker-Allowed'] = '/'
		response.headers['Cache-Control'] = 'no-cache'
		return response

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
		turnos = [turno for turno in canonical_shifts() if turno.id_turno != 'NA']
		registro = db.session.get(AgendaPersistencia, 1)
		persistidos = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		config_sedes = {str(item.get('id')): item for item in persistidos.get('sedes', []) if isinstance(item, dict)}
		config_turnos = {str(item.get('id_global', item.get('id'))): item for item in persistidos.get('turnos', []) if isinstance(item, dict)}
		def turno_id(turno):
			if turno.id_turno == 'MANANA':
				return 1
			if turno.id_turno == 'NOCHE':
				return 2
			return 1000 + sum((index + 1) * ord(char) for index, char in enumerate(turno.id_turno)) % 8000
		return jsonify({
			'sedes': [{**{'id': sede.id_sede, 'nombre': sede.nombre_sede, 'estado': 'activo'}, **config_sedes.get(str(sede.id_sede), {})} for sede in Sede.query.order_by(Sede.id_sede).all()],
			'turnos': [{**config_turnos.get(turno.id_turno, {}), 'id': turno_id(turno), 'id_global': turno.id_turno, 'nombre': turno.nombre_turno, 'horaInicio': config_turnos.get(turno.id_turno, {}).get('horaInicio', '12:00' if turno.id_turno == 'MANANA' else '18:30'), 'horaFin': config_turnos.get(turno.id_turno, {}).get('horaFin', '17:30' if turno.id_turno == 'MANANA' else '00:30'), 'toleranciaMinutos': config_turnos.get(turno.id_turno, {}).get('toleranciaMinutos', 10), 'estado': config_turnos.get(turno.id_turno, {}).get('estado', 'activo')} for turno in turnos],
		})

	def _validar_datos_agenda(datos):
		if not isinstance(datos, dict):
			return False
		colecciones = ('areas', 'cargos', 'sedes', 'turnos', 'trabajadores', 'permisos', 'excepciones', 'asistencias', 'historial')
		if any(not isinstance(datos.get(nombre, []), list) for nombre in colecciones):
			return False
		if not isinstance(datos.get('configuracion', {}), dict):
			return False
		for trabajador in datos.get('trabajadores', []):
			if not isinstance(trabajador, dict) or not trabajador.get('id') or not str(trabajador.get('dni', '')).strip():
				return False
			if not isinstance(trabajador.get('cargos', []), list) or not isinstance(trabajador.get('otrosCargos', []), list):
				return False
		return True

	def _filtrar_agenda_por_alcance(datos, user):
		resultado = dict(datos)
		if user.rol_nombre == 'admin_general':
			return resultado
		excepciones = datos.get('excepciones', []) if isinstance(datos.get('excepciones', []), list) else []
		def visible(trabajador):
			if str(trabajador.get('sedeId')) == str(user.id_sede) and str(trabajador.get('turnoId')) in {str(user.id_turno), str({'MANANA': 1, 'NOCHE': 2}.get(user.id_turno))}:
				return True
			return any(
				str(item.get('trabajadorId')) == str(trabajador.get('id'))
				and item.get('tipo') in {'apoyo', 'cambio_turno'}
				and str(item.get('sedeId')) == str(user.id_sede)
				and str(item.get('turnoId')) in {str(user.id_turno), str({'MANANA': 1, 'NOCHE': 2}.get(user.id_turno))}
				for item in excepciones if isinstance(item, dict)
			)
		trabajadores = [item for item in datos.get('trabajadores', []) if isinstance(item, dict) and visible(item)]
		resultado['trabajadores'] = trabajadores
		ids = {str(item.get('id')) for item in trabajadores}
		resultado['permisos'] = [item for item in datos.get('permisos', []) if str(item.get('trabajadorId')) in ids]
		resultado['excepciones'] = [item for item in excepciones if str(item.get('trabajadorId')) in ids]
		resultado['asistencias'] = [item for item in datos.get('asistencias', []) if str(item.get('trabajadorId')) in ids]
		return resultado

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
		registro = db.session.get(AgendaPersistencia, 1)
		if request.method == 'GET':
			datos = json.loads(registro.datos_json) if registro and registro.datos_json else None
			if isinstance(datos, dict) and current_user.rol_nombre != 'admin_general':
				datos = _filtrar_agenda_por_alcance(datos, current_user)
			return jsonify({'exists': bool(datos), 'datos': datos})
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		payload = request.get_json(silent=True)
		if not isinstance(payload, dict):
			return jsonify({'error': 'invalid_payload'}), 400
		datos_actuales = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		if not isinstance(datos_actuales, dict):
			datos_actuales = {}
		if 'patch' in payload:
			parche = payload.get('patch')
			if not isinstance(parche, dict) or len(parche) != 1:
				return jsonify({'error': 'invalid_patch'}), 400
			nombre, valor = next(iter(parche.items()))
			if nombre not in {'areas', 'cargos', 'trabajadores', 'permisos', 'excepciones', 'asistencias', 'historial', 'configuracion'}:
				return jsonify({'error': 'invalid_collection'}), 400
			if nombre != 'configuracion' and not isinstance(valor, list):
				return jsonify({'error': 'invalid_collection_shape', 'collection': nombre}), 400
			if current_user.rol_nombre != 'admin_general' and nombre in {'areas', 'cargos', 'sedes', 'turnos', 'configuracion'}:
				return jsonify({'error': 'forbidden_scope'}), 403
			if current_user.rol_nombre != 'admin_general' and nombre == 'trabajadores':
				permitidos = _filtrar_agenda_por_alcance({'trabajadores': datos_actuales.get('trabajadores', [])}, current_user).get('trabajadores', [])
				ids_permitidos = {str(item.get('id')) for item in permitidos}
				ids_enviados = {str(item.get('id')) for item in valor if isinstance(item, dict)}
				if not ids_enviados.issubset(ids_permitidos):
					return jsonify({'error': 'forbidden_scope'}), 403
				existentes = {str(item.get('id')): item for item in datos_actuales.get('trabajadores', [])}
				existentes.update({str(item.get('id')): item for item in valor})
				datos_actuales[nombre] = list(existentes.values())
			else:
				datos_actuales[nombre] = valor
		else:
			if set(payload) - {'areas', 'cargos', 'sedes', 'turnos', 'trabajadores', 'permisos', 'excepciones', 'asistencias', 'historial', 'configuracion'}:
				return jsonify({'error': 'invalid_collection'}), 400
			for nombre, valor in payload.items():
				if nombre != 'configuracion' and not isinstance(valor, list):
					return jsonify({'error': 'invalid_collection_shape', 'collection': nombre}), 400
			if current_user.rol_nombre != 'admin_general':
				payload = _filtrar_agenda_por_alcance(payload, current_user)
				if 'trabajadores' in payload:
					permitidos = {str(item.get('id')): item for item in payload['trabajadores']}
					trabajadores_actuales = {str(item.get('id')): item for item in datos_actuales.get('trabajadores', [])}
					trabajadores_actuales.update(permitidos)
					payload['trabajadores'] = list(trabajadores_actuales.values())
				payload.pop('sedes', None)
				payload.pop('turnos', None)
				datos_actuales.update(payload)
			else:
				datos_actuales.update(payload)
		payload = datos_actuales
		if not _validar_datos_agenda(payload):
			return jsonify({'error': 'invalid_agenda_data'}), 400
		if registro is None:
			registro = AgendaPersistencia(id_agenda=1)
			db.session.add(registro)
		registro.datos_json = json.dumps(payload, ensure_ascii=False, default=str)
		registro.actualizado_por = current_user.id_usuario
		db.session.add(AgendaAuditoria(id_usuario=current_user.id_usuario, accion='sincronizar_datos', entidad='agenda', detalle_json=json.dumps({'colecciones': list(payload.keys())}, ensure_ascii=True)))
		db.session.commit()
		return jsonify({'ok': True})

	@app.route('/api/horarios/exportar-trabajadores')
	@login_required
	def horarios_exportar_trabajadores():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		registro = db.session.get(AgendaPersistencia, 1)
		datos = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		trabajadores = datos.get('trabajadores', []) if isinstance(datos, dict) else []
		if current_user.rol_nombre != 'admin_general':
			turno_local = {'MANANA': 1, 'NOCHE': 2}.get(current_user.id_turno, current_user.id_turno)
			trabajadores = [item for item in trabajadores if str(item.get('sedeId')) == str(current_user.id_sede) and str(item.get('turnoId')) in {str(turno_local), str(current_user.id_turno)}]
		workbook = Workbook()
		worksheet = workbook.active
		worksheet.title = 'Trabajadores'
		columns = ['Nombre', 'Apellido', 'DNI', 'Telefono', 'Fecha nacimiento', 'Fecha ingreso', 'Direccion', 'Emergencia', 'Grado profesional', 'Profesion', 'Institucion de estudios', 'Area', 'Cargo principal', 'Otros cargos', 'Sede', 'Turno', 'Dia descanso', 'Estado']
		worksheet.append(columns)
		for trabajador in trabajadores:
			areas = {str(item.get('id')): item.get('nombre', '') for item in datos.get('areas', [])}
			cargos = {str(item.get('id')): item.get('nombre', '') for item in datos.get('cargos', [])}
			sedes = {str(item.get('id')): item.get('nombre', '') for item in datos.get('sedes', [])}
			turnos = {str(item.get('id')): item.get('nombre', '') for item in datos.get('turnos', [])}
			fila = [trabajador.get(key, '') for key in ('nombre', 'apellido', 'dni', 'telefono', 'fechaNacimiento', 'fechaIngreso', 'direccion', 'emergenciaNumero', 'gradoProfesional', 'profesion', 'institucionEstudios')]
			fila += [areas.get(str(trabajador.get('areaId')), ''), cargos.get(str((trabajador.get('cargos') or [None])[0]), ''), ';'.join(cargos.get(str(value), '') for value in trabajador.get('otrosCargos', []) if cargos.get(str(value))), sedes.get(str(trabajador.get('sedeId')), ''), turnos.get(str(trabajador.get('turnoId')), ''), NOMBRES_DIAS_AGENDA.get(int(trabajador.get('diaDescanso'))) if str(trabajador.get('diaDescanso', '')).isdigit() else '', trabajador.get('estado', 'activo')]
			worksheet.append(fila)
		buffer = BytesIO()
		workbook.save(buffer)
		buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name=f'trabajadores_{datetime.utcnow().strftime("%Y%m%d")}.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/api/horarios/molde-trabajadores')
	@login_required
	def horarios_molde_trabajadores():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		workbook = Workbook()
		worksheet = workbook.active
		worksheet.title = 'Trabajadores'
		columns = ['Nombre', 'Apellido', 'DNI', 'Telefono', 'Fecha nacimiento', 'Fecha ingreso', 'Direccion', 'Emergencia', 'Grado profesional', 'Profesion', 'Institucion de estudios', 'Area', 'Cargo principal', 'Otros cargos', 'Sede', 'Turno', 'Dia descanso', 'Estado']
		worksheet.append(columns)
		for cell in worksheet[1]:
			cell.font = Font(bold=True)
		worksheet.freeze_panes = 'A2'
		catalog_sheet = workbook.create_sheet('Catalogos')
		catalog_sheet.append(['Campo', 'Valores validos'])
		catalog_sheet.append(['Sede', ' | '.join(sede.nombre_sede for sede in Sede.query.order_by(Sede.nombre_sede).all())])
		catalog_sheet.append(['Turno', ' | '.join(turno.nombre_turno for turno in canonical_shifts() if turno.id_turno != 'NA')])
		catalog_sheet.append(['Area', 'Usa los nombres configurados en la Agenda'])
		catalog_sheet.append(['Cargo principal / Otros cargos', 'Usa los cargos configurados en la Agenda'])
		for cell in catalog_sheet[1]:
			cell.font = Font(bold=True)
		buffer = BytesIO()
		workbook.save(buffer)
		buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name='molde_trabajadores.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/api/horarios/importar-trabajadores', methods=['POST'])
	@login_required
	def horarios_importar_trabajadores():
		if not current_user.can_write('horarios', 'update'):
			return jsonify({'error': 'forbidden'}), 403
		if current_user.rol_nombre != 'admin_general':
			return jsonify({'error': 'Solo Administración General puede importar trabajadores.'}), 403
		archivo = request.files.get('archivo')
		if not archivo:
			return jsonify({'error': 'missing_file'}), 400
		try:
			worksheet = __import__('openpyxl').load_workbook(archivo, read_only=True, data_only=True).active
			rows = list(worksheet.iter_rows(values_only=True))
			if not rows:
				return jsonify({'error': 'empty_file'}), 400
			headers = [str(value or '').strip().lower() for value in rows[0]]
			aliases = {'nombre': 'nombre', 'apellido': 'apellido', 'dni': 'dni', 'telefono': 'telefono', 'fecha nacimiento': 'fechaNacimiento', 'fecha ingreso': 'fechaIngreso', 'direccion': 'direccion', 'emergencia': 'emergenciaNumero', 'grado profesional': 'gradoProfesional', 'profesion': 'profesion', 'institucion de estudios': 'institucionEstudios', 'area': 'area', 'cargo principal': 'cargoPrincipal', 'otros cargos': 'otrosCargos', 'sede': 'sede', 'turno': 'turno', 'dia descanso': 'diaDescanso', 'estado': 'estado'}
			data = []
			seen_dni = set()
			def texto_fecha(value):
				if value in (None, ''):
					return ''
				if hasattr(value, 'strftime'):
					return value.strftime('%Y-%m-%d')
				return str(value).strip()
			for row in rows[1:]:
				values = {aliases[header]: row[index] for index, header in enumerate(headers) if header in aliases and index < len(row)}
				if not str(values.get('nombre') or '').strip() or not str(values.get('apellido') or '').strip():
					continue
				dni = str(values.get('dni') or '').strip()
				if not dni or dni in seen_dni:
					continue
				seen_dni.add(dni)
				values['dni'] = dni
				values['fechaNacimiento'] = texto_fecha(values.get('fechaNacimiento'))
				values['fechaIngreso'] = texto_fecha(values.get('fechaIngreso'))
				data.append(values)
			registro = db.session.get(AgendaPersistencia, 1)
			payload = json.loads(registro.datos_json) if registro and registro.datos_json else {}
			workers = payload.get('trabajadores', [])
			existing_by_dni = {str(item.get('dni')): item for item in workers if item.get('dni')}
			for item in data:
				dni = str(item.get('dni') or '').strip()
				worker = existing_by_dni.get(dni) if dni else None
				if worker is None:
					worker = {'id': max([int(existing.get('id', 0)) for existing in workers if str(existing.get('id', '')).isdigit()] or [0]) + 1}
					workers.append(worker)
				for key, value in item.items():
					if value is not None and key not in {'sede', 'turno', 'area', 'cargoPrincipal', 'otrosCargos', 'diaDescanso'}:
						worker[key] = str(value)
				worker['estado'] = str(item.get('estado') or worker.get('estado') or 'activo').lower()
				sede_nombre = str(item.get('sede', '')).strip().lower().replace('_', ' ')
				turno_nombre = str(item.get('turno', '')).strip().lower()
				worker['sedeId'] = next((s.id_sede for s in Sede.query.all() if s.nombre_sede.lower().replace('_', ' ') == sede_nombre), worker.get('sedeId'))
				turnos_validos = [turno for turno in canonical_shifts() if turno.id_turno != 'NA']
				worker['turnoId'] = next((1 if turno.id_turno == 'MANANA' else 2 if turno.id_turno == 'NOCHE' else 1000 + sum((index + 1) * ord(char) for index, char in enumerate(turno.id_turno)) % 8000 for turno in turnos_validos if turno.nombre_turno.lower() == turno_nombre), worker.get('turnoId'))
				areas = payload.get('areas', [])
				cargos = payload.get('cargos', [])
				area_nombre = str(item.get('area') or '').strip().lower()
				cargo_principal = str(item.get('cargoPrincipal') or '').strip().lower()
				otros_nombres = [nombre.strip().lower() for nombre in str(item.get('otrosCargos') or '').split(';') if nombre.strip()]
				worker['areaId'] = next((area.get('id') for area in areas if str(area.get('nombre', '')).lower() == area_nombre), worker.get('areaId'))
				cargo_principal_id = next((cargo.get('id') for cargo in cargos if str(cargo.get('nombre', '')).lower() == cargo_principal), None)
				if cargo_principal_id is None:
					return jsonify({'error': f"Cargo principal no reconocido: {item.get('cargoPrincipal', '')}"}), 400
				worker['cargos'] = [cargo_principal_id]
				worker['otrosCargos'] = [cargo.get('id') for cargo in cargos if str(cargo.get('nombre', '')).lower() in otros_nombres]
				worker['diaDescanso'] = next((day for day, nombre in NOMBRES_DIAS_AGENDA.items() if nombre.lower() == str(item.get('diaDescanso', '')).strip().lower()), worker.get('diaDescanso'))
			payload['trabajadores'] = workers
			if registro is None:
				registro = AgendaPersistencia(id_agenda=1)
				db.session.add(registro)
			registro.datos_json = json.dumps(payload, ensure_ascii=False, default=str)
			registro.actualizado_por = current_user.id_usuario
			db.session.commit()
			return jsonify({'ok': True, 'importados': len(data)})
		except Exception as error:
			return jsonify({'error': str(error)}), 400

	@app.route('/api/horarios/trabajadores')
	@login_required
	def horarios_trabajadores():
		if not current_user.can_view('horarios'):
			return jsonify({'error': 'forbidden'}), 403
		registro = db.session.get(AgendaPersistencia, 1)
		payload = json.loads(registro.datos_json) if registro and registro.datos_json else {}
		workers = payload.get('trabajadores', [])
		if current_user.rol_nombre != 'admin_general':
			workers = [item for item in workers if str(item.get('sedeId')) == str(current_user.id_sede) and str(item.get('turnoId')) in {str(current_user.id_turno), str({'MANANA': 1, 'NOCHE': 2}.get(current_user.id_turno))}]
		return jsonify([{'id': item.get('id'), 'nombre': f"{item.get('nombre', '')} {item.get('apellido', '')}".strip(), 'dni': item.get('dni', '')} for item in workers])

	@app.route('/checklist/template/export')
	@login_required
	def checklist_template_export():
		if not current_user.can_view('checklist'):
			return _forbidden_redirect()

		selected_user_id = request.args.get('f_user', '').strip() or current_user.id_usuario
		if current_user.rol_nombre != 'admin_general' and selected_user_id != current_user.id_usuario:
			selected_user_id = current_user.id_usuario

		selected_user = db.session.get(Usuario, selected_user_id)
		if not selected_user:
			flash('Usuario no encontrado para exportar.', 'error')
			return redirect(url_for('checklist', tab='edit'))

		payload = _build_template_export_payload(selected_user, selected_user_id)
		buffer = BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8'))
		buffer.seek(0)
		safe_name = (selected_user.username or 'plantilla').replace(' ', '_')
		stamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
		return send_file(
			buffer,
			as_attachment=True,
			download_name=f'{safe_name}_plantilla_{stamp}.json',
			mimetype='application/json',
		)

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
			if request.form.get('action') == 'catalogo':
				if not is_admin_general:
					return _forbidden_redirect()
				category = request.form.get('categoria', '').strip()
				name = request.form.get('nombre', '').strip()
				if category in {'area', 'turno', 'tipo_merma', 'responsable'} and name:
					if not CatalogoMerma.query.filter_by(categoria=category, nombre=name).first():
						db.session.add(CatalogoMerma(categoria=category, nombre=name))
						db.session.commit()
						flash('Catalogo actualizado.', 'ok')
				return redirect(url_for('mermas'))
			if not current_user.can_write('mermas', 'insert'):
				return _forbidden_redirect()
			try:
				fecha = datetime.strptime(request.form.get('fecha', ''), '%Y-%m-%d').date()
				cantidad = _safe_float(request.form.get('cantidad'), 0)
				producto_id = request.form.get('id_producto', '').strip()
				es_producto_nuevo = producto_id == '__nuevo__'
				if cantidad <= 0:
					raise ValueError('La cantidad debe ser mayor que cero.')
				if es_producto_nuevo:
					nombre_producto = request.form.get('nombre_producto_nuevo', '').strip()
					unidad_nueva = request.form.get('unidad', '').strip() or 'unidad'
					costo = _safe_float(request.form.get('costo_unitario'), 0)
					if not nombre_producto:
						raise ValueError('Escribe el nombre del producto nuevo.')
					producto = Producto(id_producto=_generate_product_id(), nombre_producto=nombre_producto, id_area='', area=_normalize_area(request.form.get('area', '')) or 'cocina', subarea='', unidad=unidad_nueva, costo_unitario=costo, estado='Activo')
					db.session.add(producto)
					db.session.flush()
					inventario = None
					stock = 0.0
				else:
					producto = db.session.get(Producto, producto_id)
					if not producto:
						raise ValueError('Producto invalido.')
					inventario = InventarioSede.query.filter_by(id_sede=target_sede, id_producto=producto.id_producto).with_for_update().first()
					stock = _safe_float(inventario.stock_actual if inventario else 0, 0)
					if not inventario or cantidad > stock:
						raise ValueError(f'Stock insuficiente. Disponible: {stock:.2f}')
					costo = _safe_float(producto.costo_unitario, 0)
				merma = Merma(
					fecha=fecha, mes=fecha.strftime('%Y-%m'), turno=request.form.get('turno', target_turno),
					area=request.form.get('area', '').strip(), id_producto=producto.id_producto,
					tipo_merma=request.form.get('tipo_merma', '').strip(), cantidad=cantidad,
					unidad=producto.unidad or request.form.get('unidad', 'unidad'), costo_unitario=costo,
					costo_total=round(cantidad * costo, 2), responsable=request.form.get('responsable', '').strip(),
					observaciones=request.form.get('observaciones', '').strip(), id_sede=target_sede,
					id_usuario=current_user.id_usuario, bloqueada=True,
				)
				if not merma.area or not merma.tipo_merma or not merma.responsable:
					raise ValueError('Area, tipo de merma y responsable son obligatorios.')
				if inventario:
					inventario.stock_actual = stock - cantidad
				db.session.add(merma)
				if inventario:
					db.session.add(MovimientoInventario(id_sede=target_sede, id_producto=producto.id_producto, cantidad=cantidad, tipo='SALIDA', motivo='Merma', id_usuario=current_user.id_usuario))
				db.session.commit()
				flash('Merma registrada y stock actualizado.', 'ok')
			except (ValueError, IntegrityError) as error:
				db.session.rollback()
				flash(str(error), 'error')
			return redirect(url_for('mermas'))

		catalogs = {key: [row.nombre for row in CatalogoMerma.query.filter_by(categoria=key, activo=True).order_by(CatalogoMerma.nombre).all()] for key in ('area', 'tipo_merma')}
		if not catalogs['area']:
			catalogs['area'] = ['Cocina Fria', 'Emplatado', 'Cocina Caliente', 'Almacen']
		if not catalogs['tipo_merma']:
			catalogs['tipo_merma'] = ['Vencido', 'Malogrado', 'Error preparacion', 'Devolucion', 'Quemado']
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
		return render_template('dashboard/mermas.html', history=history, products_url=url_for('mermas_productos', sede=target_sede), catalogs=catalogs, sedes=Sede.query.order_by(Sede.nombre_sede).all(), turnos=canonical_shifts(), target_sede=target_sede, target_turno=target_turno, month=month, is_admin_general=is_admin_general, can_insert=current_user.can_write('mermas', 'insert'), allowed_views=_allowed_views(current_user))

	@app.route('/incidencias', methods=['GET', 'POST'])
	@login_required
	def incidencias():
		if not current_user.can_view('incidencias'):
			return _forbidden_redirect()
		is_admin_general = current_user.rol_nombre == 'admin_general'
		selected_date = _get_selected_app_date()
		month = selected_date.strftime('%Y-%m')
		target_sede = current_user.id_sede
		if is_admin_general and request.args.get('sede', '').isdigit():
			target_sede = int(request.args['sede'])
		if request.method == 'POST':
			if not current_user.can_write('incidencias', 'insert'):
				return _forbidden_redirect()
			try:
				fecha = datetime.strptime(request.form.get('fecha', ''), '%Y-%m-%d').date()
				monto = _safe_float(request.form.get('monto'), 0)
				descuento = request.form.get('descuento') == 'si'
				if fecha.strftime('%Y-%m') != month:
					raise ValueError('Solo puedes registrar datos del mes seleccionado.')
				if not request.form.get('incidencia', '').strip() or not request.form.get('responsable', '').strip() or not request.form.get('encargado', '').strip() or (descuento and monto <= 0):
					raise ValueError('Completa los campos obligatorios y el monto del descuento.')
				if is_admin_general and request.form.get('sede', '').isdigit():
					target_sede = int(request.form['sede'])
				proceso = 'evaluacion' if not is_admin_general else request.form.get('proceso', 'evaluacion').strip().lower()
				if proceso not in {'evaluacion', 'visto', 'aprobado', 'desaprobada'}:
					proceso = 'evaluacion'
				db.session.add(Incidencia(fecha=fecha, mes=fecha.strftime('%Y-%m'), incidencia=request.form['incidencia'].strip(), descripcion=request.form.get('descripcion', '').strip(), responsable=request.form['responsable'].strip(), encargado=request.form['encargado'].strip(), descuento=descuento, monto=monto if descuento else 0, proceso=proceso, id_sede=target_sede, id_usuario=current_user.id_usuario, bloqueada=True))
				db.session.commit()
				flash('Incidencia registrada.', 'ok')
			except (ValueError, IntegrityError) as error:
				db.session.rollback()
				flash(str(error), 'error')
			return redirect(url_for('incidencias'))
		query = Incidencia.query.filter_by(mes=month)
		if not is_admin_general:
			query = query.filter_by(id_sede=current_user.id_sede)
		elif request.args.get('sede', '').isdigit():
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
		responsables = Usuario.query.filter_by(id_sede=target_sede).order_by(Usuario.username).all() if not is_admin_general else Usuario.query.order_by(Usuario.username).all()
		return render_template('dashboard/incidencias.html', history=history, month=month, responsables=responsables, sedes=Sede.query.order_by(Sede.nombre_sede).all(), target_sede=target_sede, is_admin_general=is_admin_general, can_insert=current_user.can_write('incidencias', 'insert'), allowed_views=_allowed_views(current_user))

	@app.route('/mermas/<int:id_merma>/editar', methods=['POST'])
	@login_required
	def editar_merma(id_merma):
		if current_user.rol_nombre != 'admin_general':
			return _forbidden_redirect()
		merma = db.session.get(Merma, id_merma)
		if not merma:
			return jsonify({'error': 'not_found'}), 404
		try:
			new_quantity = _safe_float(request.form.get('cantidad'), merma.cantidad)
			if new_quantity <= 0:
				raise ValueError('La cantidad debe ser mayor que cero.')
			inventory = InventarioSede.query.filter_by(id_sede=merma.id_sede, id_producto=merma.id_producto).with_for_update().first()
			available_after_reversal = _safe_float(inventory.stock_actual if inventory else 0) + merma.cantidad
			if not inventory or new_quantity > available_after_reversal:
				raise ValueError('Stock insuficiente para este ajuste.')
			inventory.stock_actual = available_after_reversal - new_quantity
			merma.cantidad = new_quantity
			merma.costo_total = round(new_quantity * merma.costo_unitario, 2)
			for field in ('fecha', 'turno', 'area', 'tipo_merma', 'responsable', 'observaciones'):
				if field in request.form and request.form[field].strip(): setattr(merma, field, request.form[field].strip())
			merma.mes = merma.fecha.strftime('%Y-%m')
			db.session.commit()
			flash('Merma actualizada por Administración General.', 'ok')
		except (ValueError, IntegrityError) as error:
			db.session.rollback()
			flash(str(error), 'error')
		return redirect(url_for('mermas'))

	@app.route('/incidencias/<int:id_incidencia>/editar', methods=['POST'])
	@login_required
	def editar_incidencia(id_incidencia):
		if current_user.rol_nombre != 'admin_general':
			return _forbidden_redirect()
		incidencia = db.session.get(Incidencia, id_incidencia)
		if not incidencia:
			return jsonify({'error': 'not_found'}), 404
		for field in ('fecha', 'incidencia', 'descripcion', 'responsable', 'encargado', 'proceso'):
			if field in request.form and request.form[field].strip():
				value = request.form[field].strip()
				if field == 'fecha': value = datetime.strptime(value, '%Y-%m-%d').date()
				setattr(incidencia, field, value)
		incidencia.descuento = request.form.get('descuento', 'no') == 'si'
		incidencia.monto = _safe_float(request.form.get('monto'), incidencia.monto) if incidencia.descuento else 0
		incidencia.mes = incidencia.fecha.strftime('%Y-%m')
		db.session.commit()
		flash('Incidencia actualizada por Administración General.', 'ok')
		return redirect(url_for('incidencias'))

	@app.get('/arqueo/camara')
	def arqueo_camara():
		return render_template('dashboard/arqueo_camara.html')

	def camera_device_name(mobile=False):
		ua = request.headers.get('User-Agent', '')
		device = 'Android' if 'Android' in ua else 'iPhone/iPad' if any(v in ua for v in ('iPhone', 'iPad')) else 'Celular' if mobile else 'PC'
		browser = next((name for marker, name in [('Edg', 'Edge'), ('Firefox', 'Firefox'), ('Chrome', 'Chrome'), ('Safari', 'Safari')] if marker in ua), 'Navegador')
		return f'{device} · {browser}'

	def camera_presence(link, mobile=False):
		now = datetime.utcnow()
		if mobile:
			link.movil_visto_en = now
			link.movil_nombre = camera_device_name(True)
		else:
			link.pc_visto_en = now
			link.pc_nombre = camera_device_name()
		db.session.commit()
		operator = db.session.get(Usuario, link.id_usuario)
		site = db.session.get(Sede, link.id_sede)
		connected = all(value and (now - value).total_seconds() < 20 for value in (link.pc_visto_en, link.movil_visto_en))
		return dict(conectado=bool(connected), usuario=operator.nombre_completo or operator.username,
			sede=site.nombre_sede if site else 'Sin sede',
			pc=link.pc_nombre or 'PC', movil=link.movil_nombre or 'Celular')

	def camera_link(*, mobile=False, lock=False):
		token = request.headers.get('X-Camera-Token', '')
		if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
			abort(410, description='Vincula la cámara nuevamente desde la PC.')
		digest = hashlib.sha256(token.encode()).hexdigest()
		if mobile:
			query = ArqueoCamaraVinculo.query.filter_by(token_movil_hash=digest)
		else:
			query = ArqueoCamaraVinculo.query.filter_by(
				token_hash=digest, id_usuario=current_user.id_usuario, sesion_pc=_camera_session_key(),
			)
		link = (query.with_for_update() if lock else query).first()
		if not link or link.expira_en <= datetime.utcnow():
			abort(410, description='El vínculo de cámara expiró.')
		operator = db.session.get(Usuario, link.id_usuario)
		if not operator or not operator.activo or not operator.can_view('arqueo') or not (
			operator.can_write('arqueo', 'insert') or operator.can_write('arqueo', 'update')
		):
			abort(403)
		_arqueo_scope(operator, {'sede': link.id_sede, 'turno': link.id_turno})
		closure = ArqueoCaja.query.filter_by(
			id_sede=link.id_sede, id_turno=link.id_turno, fecha=link.fecha_operacion,
		).order_by(ArqueoCaja.id_arqueo.desc()).first()
		if not closure or closure.cerrado_en or (
			operator.rol_nombre != 'admin_general' and closure.id_usuario != operator.id_usuario
		):
			abort(410, description='La sesión de cámara del turno terminó.')
		return link

	@app.post('/api/arqueo/camara/vinculo')
	@login_required
	def crear_vinculo_camara_arqueo():
		if not current_user.can_view('arqueo') or not (
			current_user.can_write('arqueo', 'insert') or current_user.can_write('arqueo', 'update')
		):
			abort(403)
		payload = request.get_json(silent=True) or {}
		if not isinstance(payload, dict):
			abort(400)
		site, shift = _arqueo_scope(current_user, payload)
		try:
			day = date.fromisoformat(payload.get('fecha', ''))
		except (TypeError, ValueError):
			abort(400)
		closure = ArqueoCaja.query.filter_by(id_sede=site, id_turno=shift, fecha=day).order_by(
			ArqueoCaja.id_arqueo.desc(),
		).first()
		if not closure or closure.cerrado_en or _arqueo_readonly(current_user, closure, day):
			return jsonify(ok=False, message='Abre una caja editable para vincular la cámara.'), 409
		db.session.query(Usuario.id_usuario).filter_by(id_usuario=current_user.id_usuario).with_for_update().scalar()
		now = datetime.utcnow()
		ArqueoCamaraVinculo.query.filter(
			or_(ArqueoCamaraVinculo.expira_en <= now, ArqueoCamaraVinculo.id_usuario == current_user.id_usuario),
		).delete(synchronize_session=False)
		pc_token = secrets.token_urlsafe(32)
		mobile_token = secrets.token_urlsafe(32)
		link = ArqueoCamaraVinculo(
			id_usuario=current_user.id_usuario, id_sede=site, id_turno=shift, fecha_operacion=day,
			codigo=f'{secrets.randbelow(100000000):08d}', sesion_pc=_camera_session_key(),
			token_hash=hashlib.sha256(pc_token.encode()).hexdigest(),
			invitacion_hash=hashlib.sha256(mobile_token.encode()).hexdigest(),
			expira_en=now + timedelta(hours=24),
		)
		db.session.add(link)
		try:
			db.session.commit()
		except IntegrityError:
			db.session.rollback()
			return jsonify(ok=False, message='Intenta generar el vínculo nuevamente.'), 503
		return jsonify(ok=True, token=pc_token,
			enlace=url_for('arqueo_camara') + '#' + mobile_token)

	@app.post('/api/arqueo/camara/emparejar')
	def emparejar_camara_arqueo():
		invite = request.headers.get('X-Camera-Token', '')
		payload = request.get_json(silent=True) or {}
		device = payload.get('dispositivo') if isinstance(payload, dict) else None
		if not isinstance(device, str) or not all(re.fullmatch(r'[A-Za-z0-9_-]{43}', value) for value in (invite, device)):
			abort(400)
		invite_digest = hashlib.sha256(invite.encode()).hexdigest()
		device_digest = hashlib.sha256(device.encode()).hexdigest()
		link = ArqueoCamaraVinculo.query.filter(or_(
			ArqueoCamaraVinculo.invitacion_hash == invite_digest,
			ArqueoCamaraVinculo.token_movil_hash == device_digest,
		)).with_for_update().first()
		if not link or link.expira_en <= datetime.utcnow():
			abort(410)
		if link.invitacion_hash == invite_digest:
			link.token_movil_hash = device_digest
			link.invitacion_hash = None
			db.session.commit()
		return jsonify(ok=True)

	@app.post('/api/arqueo/camara/solicitar')
	@login_required
	def solicitar_foto_camara_arqueo():
		link = camera_link(lock=True)
		payload = request.get_json(silent=True) or {}
		row = payload.get('fila_id') if isinstance(payload, dict) else None
		capture = payload.get('captura_id') if isinstance(payload, dict) else None
		if not isinstance(row, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', row):
			abort(400)
		if not isinstance(capture, str) or not re.fullmatch(r'[a-f0-9-]{36}', capture):
			abort(400)
		if link.captura_id != capture:
			link.captura_id = capture
			link.fila_id = row
			link.entregada_en = None
			link.foto_data = link.foto_nombre = link.foto_mime = None
			db.session.commit()
		elif link.fila_id != row:
			abort(409)
		return jsonify(ok=True)

	@app.get('/api/arqueo/camara/recibir')
	@login_required
	def recibir_foto_camara_arqueo():
		link = camera_link()
		presence = camera_presence(link)
		if request.args.get('captura_id') != link.captura_id or not link.foto_data:
			return jsonify(ok=True, status='pending', conexion=presence)
		return jsonify(ok=True, status='received', fila_id=link.fila_id,
			conexion=presence,
			name=link.foto_nombre, type=link.foto_mime,
			data=base64.b64encode(link.foto_data).decode('ascii'))

	@app.post('/api/arqueo/camara/confirmar')
	@login_required
	def confirmar_foto_camara_arqueo():
		link = camera_link(lock=True)
		payload = request.get_json(silent=True) or {}
		if isinstance(payload, dict) and payload.get('captura_id') == link.captura_id and link.foto_data:
			link.entregada_en = datetime.utcnow()
			link.foto_data = link.foto_nombre = link.foto_mime = None
			db.session.commit()
		return jsonify(ok=True)

	@app.get('/api/arqueo/camara/pendiente')
	def pendiente_foto_camara_arqueo():
		link = camera_link(mobile=True)
		return jsonify(captura_id=link.captura_id if not link.foto_data and not link.entregada_en else None,
			fila_id=link.fila_id, conexion=camera_presence(link, mobile=True))

	@app.post('/api/arqueo/camara/captura')
	def subir_foto_camara_arqueo():
		# This mobile endpoint authenticates exclusively with the scoped bearer token.
		link = camera_link(mobile=True, lock=True)
		if not link.captura_id or request.form.get('captura_id') != link.captura_id:
			return jsonify(ok=False, message='La PC ya solicitó otra captura.'), 409
		if link.entregada_en or link.foto_data:
			return jsonify(ok=True)
		try:
			upload = _read_receipt_upload(request.files.get('foto'))
		except ValueError as exc:
			return jsonify(ok=False, message=str(exc)), 400
		if not upload or not upload[2].startswith('image/'):
			return jsonify(ok=False, message='Adjunta una foto JPG, PNG o WEBP.'), 400
		link.foto_data, _, link.foto_mime = upload
		link.foto_nombre = os.path.basename(request.files['foto'].filename)[:120]
		db.session.commit()
		return jsonify(ok=True)

	@app.route('/api/arqueo/catalogos', methods=['GET', 'POST'])
	@login_required
	def arqueo_catalogos_api():
		if not current_user.can_view('arqueo'):
			return _forbidden_redirect()

		if request.method == 'POST':
			if not current_user.can_write('arqueo', 'insert'):
				return _forbidden_redirect()
			payload = request.get_json(silent=True) or request.form
			if not hasattr(payload, 'get'):
				return jsonify({'ok': False, 'message': 'El cuerpo de la solicitud no es válido.'}), 400
			kind = str(payload.get('tipo', '')).strip().lower()
			name = str(payload.get('nombre', '')).strip()
			if not name:
				return jsonify({'ok': False, 'message': 'El nombre es obligatorio.'}), 400

			if kind == 'proveedor':
				document = str(payload.get('doc_numero', '')).strip()
				if not _valid_peruvian_document(document):
					return jsonify({'ok': False, 'message': 'El RUC debe tener 11 dígitos o el DNI 8.'}), 400
				item = Proveedor.query.filter_by(doc_numero=document).first()
				if item is None:
					receipt_type = str(payload.get('tipo_comprobante_habitual', '')).strip()
					item = Proveedor(
						nombre_razon_social=name[:160],
						doc_numero=document,
						tipo_comprobante_habitual=receipt_type if receipt_type in EXPENSE_RECEIPT_TYPES else None,
					)
					db.session.add(item)
				elif not item.activo:
					item.activo = True
				receipt_type = str(payload.get('tipo_comprobante_habitual', '')).strip()
				if receipt_type in EXPENSE_RECEIPT_TYPES:
					item.tipo_comprobante_habitual = receipt_type
			elif kind in {'concepto', 'concepto_ingreso', 'destino'}:
				normalized, _ = _catalog_keys(name)
				model, id_field, max_length = (
					(CatalogoConceptoEgreso, 'id_concepto', 160)
					if kind == 'concepto'
					else (
						(CatalogoConceptoIngreso, 'id_concepto_ingreso', 160)
						if kind == 'concepto_ingreso'
						else (CatalogoDestinoEgreso, 'id_destino', 100)
					)
				)
				item = model.query.filter_by(clave_normalizada=normalized).first()
				if item is None:
					item = model(nombre=name[:max_length], clave_normalizada=normalized[:max_length])
					db.session.add(item)
			else:
				return jsonify({'ok': False, 'message': 'Tipo de catálogo no válido.'}), 400

			try:
				db.session.commit()
			except IntegrityError:
				db.session.rollback()
				if kind == 'proveedor':
					item = Proveedor.query.filter_by(doc_numero=document).first()
				else:
					item = model.query.filter_by(clave_normalizada=normalized).first()
				if item is None:
					raise
			return jsonify({
				'ok': True,
				'item': {
					'id': item.id_proveedor if kind == 'proveedor' else getattr(item, id_field),
					'label': item.nombre_razon_social if kind == 'proveedor' else item.nombre,
					'doc_numero': item.doc_numero if kind == 'proveedor' else '',
					'tipo_comprobante_habitual': item.tipo_comprobante_habitual or '' if kind == 'proveedor' else '',
				},
			})

		kind = request.args.get('tipo', '').strip().lower()
		query_text = request.args.get('q', '').strip()
		query_key, query_phonetic = _catalog_keys(query_text)
		if kind == 'proveedor':
			rows = Proveedor.query.filter_by(activo=True).order_by(Proveedor.nombre_razon_social).limit(300).all()
			shortcut_rows = ProveedorAccesoRapido.query.filter(
				ProveedorAccesoRapido.id_proveedor.in_([row.id_proveedor for row in rows])
			).all() if rows else []
			shortcuts_by_provider = defaultdict(list)
			for shortcut in shortcut_rows:
				shortcuts_by_provider[shortcut.id_proveedor].append(shortcut.atajo)
			choices = [
				{
					'id': row.id_proveedor,
					'label': row.nombre_razon_social,
					'doc_numero': row.doc_numero or '',
					'tipo_comprobante_habitual': row.tipo_comprobante_habitual or '',
					'aliases': shortcuts_by_provider.get(row.id_proveedor, []),
				}
				for row in rows
			]
			provider_query = _catalog_keys(query_text)[0]
			choices.extend(
				{
					'id': None,
					'label': name.title(),
					'doc_numero': '',
					'tipo_comprobante_habitual': receipt_type,
					'interno': True,
				}
				for name, receipt_type in INTERNAL_PROVIDER_DEFAULTS.items()
				if not query_text or provider_query in name or name in provider_query
			)
		elif kind == 'concepto':
			rows = CatalogoConceptoEgreso.query.filter_by(activo=True).order_by(CatalogoConceptoEgreso.nombre).limit(300).all()
			choices = [{'id': row.id_concepto, 'label': row.nombre, 'doc_numero': ''} for row in rows]
		elif kind == 'concepto_ingreso':
			rows = CatalogoConceptoIngreso.query.filter_by(activo=True).order_by(CatalogoConceptoIngreso.nombre).limit(300).all()
			choices = [{'id': row.id_concepto_ingreso, 'label': row.nombre, 'doc_numero': ''} for row in rows]
		elif kind == 'destino':
			rows = CatalogoDestinoEgreso.query.filter_by(activo=True).order_by(CatalogoDestinoEgreso.nombre).limit(300).all()
			choices = [{'id': row.id_destino, 'label': row.nombre, 'doc_numero': ''} for row in rows]
		else:
			return jsonify({'ok': False, 'message': 'Tipo de catálogo no válido.'}), 400

		if query_text:
			def _rank(choice):
				label_key, label_phonetic = _catalog_keys(choice['label'])
				score = max(
					SequenceMatcher(None, query_key.replace(' ', ''), label_key.replace(' ', '')).ratio(),
					SequenceMatcher(None, query_phonetic, label_phonetic).ratio(),
				)
				if query_key in label_key or query_key.replace(' ', '') in label_key.replace(' ', ''):
					score = max(score, 0.9)
				alias_matches = [
					_catalog_keys(alias)[0]
					for alias in choice.get('aliases', [])
				]
				if any(query_key in alias or alias in query_key for alias in alias_matches):
					score = 1.0
				if kind == 'proveedor' and query_text in choice['doc_numero']:
					score = 1.0
				return score
			choices = [
				choice for choice in choices
				if _rank(choice) >= 0.45
			]
			choices.sort(key=lambda choice: (-_rank(choice), choice['label'].casefold()))
		return jsonify({'ok': True, 'items': choices[:20]})

	@app.route('/api/arqueo/comprobantes', methods=['GET', 'POST'])
	@login_required
	def arqueo_comprobantes_api():
		if not current_user.can_view('arqueo'):
			return _forbidden_redirect()
		if request.method == 'POST' and not (
			current_user.can_write('arqueo', 'insert') or current_user.can_write('arqueo', 'update')
		):
			return _forbidden_redirect()

		form = request.form
		client_uuid = None
		if request.method == 'POST' and request.is_json:
			payload = request.get_json(silent=True)
			fields = payload.get('fields') if isinstance(payload, dict) else None
			client_uuid = payload.get('client_uuid') if isinstance(payload, dict) else None
			if (not isinstance(client_uuid, str) or not re.fullmatch(r'[a-f0-9-]{36}', client_uuid)
					or not isinstance(fields, dict) or any(not isinstance(value, str) for value in fields.values())
					or fields.get('tipo_movimiento') not in ('egreso', 'ingreso') or fields.get('accion', 'guardar') != 'guardar'):
				return jsonify(ok=False, message='Egreso pendiente inválido.'), 400
			form = MultiDict(fields)
		values = CombinedMultiDict([request.args, form])

		is_admin = current_user.rol_nombre == 'admin_general'
		selected_date = _get_selected_app_date()
		history = _own_arqueo_history(current_user, selected_date)
		target_sede_id, target_turno_id = (history.id_sede, history.id_turno) if history else _arqueo_scope(current_user, values)
		target_sede = db.session.get(Sede, target_sede_id)
		cierre_query = ArqueoCaja.query.filter_by(
			id_sede=target_sede_id,
			id_turno=target_turno_id,
			fecha=selected_date,
		)
		if request.method == 'POST' and form.get('accion') != 'adjuntar_pendiente':
			cierre_query = cierre_query.with_for_update()
		cierre = history or cierre_query.order_by(ArqueoCaja.id_arqueo.desc()).first()
		if request.method == 'POST' and cierre and not is_admin and cierre.id_usuario != current_user.id_usuario:
			abort(403, description='Esta caja pertenece a otro usuario.')
		if request.method == 'GET':
			is_historical = selected_date < _get_operation_date().date()
			detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
			detail_readiness = _arqueo_detail_readiness(cierre, is_historical)
			try:
				locked_fields = json.loads(cierre.campos_bloqueados_json or '[]') if cierre else []
			except (TypeError, ValueError):
				locked_fields = []
			state = {
				'active_stage': _arqueo_active_stage(cierre, is_historical),
				'stage_confirmed': [False] + [
					_arqueo_stage_confirmed(cierre, stage, is_historical)
					for stage in range(1, 5)
				],
				'editing_stage': cierre.etapa_edicion if cierre else None,
				'egresos_detallados_confirmados': detail_confirmations['egresos'],
				'ingresos_detallados_confirmados': detail_confirmations['ingresos'],
				'egresos_detallados_listos': detail_readiness['egresos']['ready'],
				'ingresos_detallados_listos': detail_readiness['ingresos']['ready'],
				'egresos_con_registros': detail_readiness['egresos']['has_active'],
				'ingresos_con_registros': detail_readiness['ingresos']['has_active'],
				'locked_fields': locked_fields,
				'venta_sistema_guardada': bool(cierre and cierre.venta_sistema_guardada),
				'seccion_1_guardada': bool(cierre and cierre.seccion_1_guardada),
				'efectivo_entregado_guardado': bool(cierre and cierre.efectivo_entregado_guardado),
				'efectivo_dejado_guardado': bool(cierre and cierre.efectivo_dejado_guardado),
				'closure_complete': bool(cierre and cierre.cerrado_en),
			}
			if request.args.get('estado') == '1':
				return jsonify({'ok': True, **state})
			items = ArqueoComprobante.query.filter_by(
				id_arqueo=cierre.id_arqueo, fecha_operacion=selected_date,
			).order_by(ArqueoComprobante.id_comprobante.desc()).limit(300).all() if cierre else []
			edit_metadata = _comprobante_edit_metadata(items)
			return jsonify({
				'ok': True,
				'items': [
					_comprobante_payload(item, edit_metadata.get(item.id_comprobante))
					for item in items
				],
				**state,
			})

		if form.get('accion') == 'adjuntar_pendiente':
			if not is_admin and selected_date < _get_operation_date().date():
				return jsonify(ok=False, message='El cierre histórico está disponible solo para consulta.'), 409
			origin = db.session.get(OperacionLocal, form.get('egreso_uuid', '')[:80])
			item = db.session.get(ArqueoComprobante, origin.resultado_id, with_for_update=True) if (
				origin and origin.id_usuario == current_user.id_usuario and origin.resultado_id
			) else None
			if not cierre or not item or item.id_arqueo != cierre.id_arqueo or item.estado != 'activo':
				return jsonify(ok=False, message='El egreso asociado ya no está disponible.'), 409
			attachment_uuid = form.get('client_uuid', '')
			if not re.fullmatch(r'[a-f0-9-]{36}', attachment_uuid):
				abort(400)
			try:
				upload_data = _read_receipt_upload(request.files.get('adjunto'))
				if not upload_data:
					raise ValueError('Adjunta un comprobante válido.')
			except ValueError as exc:
				return jsonify(ok=False, message=str(exc)), 400
			content, extension, mime_type = upload_data
			try:
				_, duplicate = reserve_client_operation(attachment_uuid, [
					'arqueo-adjunto', origin.id, hashlib.sha256(content).hexdigest(),
				])
			except HTTPException as exc:
				return jsonify(ok=False, message=exc.description), exc.code
			if not duplicate:
				try:
					from storage_drive import DriveConfigurationError, DriveStorageError, upload_private_file
				except ImportError as exc:
					db.session.rollback()
					app.logger.warning('No está disponible el almacenamiento de adjuntos: %s', exc)
					return jsonify(ok=False, message='Drive no está disponible. El adjunto sigue pendiente.'), 503
				try:
					drive_id = upload_private_file(content, f'punto29-egreso-{attachment_uuid}{extension}', mime_type)
				except (DriveConfigurationError, DriveStorageError) as exc:
					db.session.rollback()
					app.logger.warning('No se pudo sincronizar un adjunto de egreso: %s', exc)
					return jsonify(ok=False, message='Drive no está disponible. El adjunto sigue pendiente.'), 503
				previous = item.comprobante_url
				item.comprobante_url = url_for('drive_file_view', file_id=drive_id)
				db.session.add(ArqueoComprobanteHistorial(
					id_comprobante=item.id_comprobante, id_usuario=current_user.id_usuario,
					accion='ACTUALIZADO', cambios_json=json.dumps({'adjunto': [previous, item.comprobante_url]}),
				))
				db.session.commit()
			return jsonify(ok=True, item=_comprobante_payload(item))

		operation = None
		if client_uuid and cierre:
			try:
				operation, duplicate = reserve_client_operation(client_uuid, [
					'arqueo-egreso', cierre.id_arqueo, selected_date.isoformat(), dict(form),
				])
			except HTTPException as exc:
				return jsonify(ok=False, message=exc.description), exc.code
			if duplicate:
				return jsonify(ok=True, item=_comprobante_payload(db.session.get(ArqueoComprobante, operation.resultado_id)))

		if _arqueo_readonly(current_user, cierre, selected_date):
			return jsonify(ok=False, message='Este cierre está disponible solo para consulta.'), 409

		if not (
			(cierre and (cierre.apertura_confirmada_en or _arqueo_has_legacy_progress(cierre)))
			or selected_date < _get_operation_date().date()
		):
			return jsonify({
				'ok': False,
				'message': 'Confirma la apertura de caja antes de registrar comprobantes.',
			}), 409
		if not cierre:
			return jsonify({'ok': False, 'message': 'Inicia la apertura antes de registrar comprobantes.'}), 409
		is_historical = selected_date < _get_operation_date().date()
		if cierre.etapa_edicion is not None:
			receipts_editable = (
				cierre.etapa_edicion == 2
				and _can_edit_arqueo_stage(current_user)
			)
		else:
			receipts_editable = _arqueo_active_stage(cierre, is_historical) == 2
		if not receipts_editable:
			return jsonify({
				'ok': False,
				'message': 'Los comprobantes de una etapa confirmada están en solo lectura.',
			}), 409

		action = form.get('accion', 'guardar').strip().lower()
		existing_id = form.get('id_comprobante', '').strip()
		item = None
		if existing_id:
			if not current_user.can_write('arqueo', 'update'):
				return jsonify({'ok': False, 'message': 'No tienes permiso para editar comprobantes.'}), 403
			if not existing_id.isdigit() or not cierre:
				return jsonify({'ok': False, 'message': 'El comprobante no pertenece a este cierre.'}), 404
			item = ArqueoComprobante.query.filter_by(
				id_comprobante=int(existing_id), id_arqueo=cierre.id_arqueo, fecha_operacion=selected_date,
			).first()
			if not item:
				return jsonify({'ok': False, 'message': 'No se encontró el comprobante en este cierre.'}), 404
			detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
			kind_is_closed = detail_confirmations[
				'egresos' if item.tipo_movimiento == 'egreso' else 'ingresos'
			]
			if kind_is_closed and not (
				cierre.etapa_edicion == 2 and _can_edit_arqueo_stage(current_user)
			):
				return jsonify({
					'ok': False,
					'message': 'El cierre de este tipo de movimiento ya fue confirmado.',
				}), 409
			if action == 'anular':
				if item.estado != 'activo':
					return jsonify({'ok': False, 'message': 'El comprobante ya está anulado.'}), 409
				item.estado = 'anulado'
				db.session.add(ArqueoComprobanteHistorial(
					id_comprobante=item.id_comprobante,
					id_usuario=current_user.id_usuario,
					accion='ANULADO',
					cambios_json='{}',
				))
				gastos = _safe_json_list(cierre.gastos_json)
				resumen = _calc_cierre_operativo(
					_safe_float(cierre.monto_inicial),
					_safe_float(cierre.pos_tarjetas),
					_safe_float(cierre.yape),
					_safe_float(cierre.plin),
					_safe_float(cierre.efectivo),
					_safe_float(cierre.venta_sistema),
					gastos,
					gastos_detallados=_detailed_expenses_total(cierre.id_arqueo),
					propinas_pendientes=resumen_propinas(cierre.id_arqueo)['pendiente'],
				)
				cierre.monto_final = resumen['subtotal']
				db.session.commit()
				return jsonify({
					'ok': True,
					'item': _comprobante_payload(
						item, _comprobante_edit_metadata([item]).get(item.id_comprobante),
					),
					'resumen': resumen,
					'comparison': {
						'total_comprobantes_ingreso': _detailed_income_total(cierre.id_arqueo) - resumen_propinas(cierre.id_arqueo)['total'],
						'venta_pos': _safe_float(cierre.venta_sistema),
					},
				})
			if action != 'guardar' or item.estado != 'activo':
				return jsonify({'ok': False, 'message': 'No se puede editar un comprobante anulado.'}), 409
		elif action != 'guardar':
			return jsonify({'ok': False, 'message': 'Acción de comprobante no válida.'}), 400

		kind = form.get('tipo_movimiento', '').strip().lower()
		concept = form.get('concepto', '').strip()
		payment = form.get('medio_pago', '').strip().lower()
		amount_raw = form.get('importe', '').strip()
		allowed_payments = {
			'egreso': {'efectivo', 'yape', 'plin', 'transferencia'},
			'ingreso': {'efectivo', 'pos', 'yape', 'plin', 'transferencia'},
		}
		if kind not in allowed_payments:
			return jsonify({'ok': False, 'message': 'Tipo de movimiento inválido.'}), 400
		detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
		kind_is_closed = detail_confirmations['egresos' if kind == 'egreso' else 'ingresos']
		if kind_is_closed and not (
			cierre.etapa_edicion == 2 and _can_edit_arqueo_stage(current_user)
		):
			return jsonify({
				'ok': False,
				'message': 'El cierre de este tipo de movimiento ya fue confirmado.',
			}), 409
		if item and item.tipo_movimiento != kind:
			return jsonify({'ok': False, 'message': 'No se puede cambiar el tipo de un comprobante existente.'}), 400
		if payment not in allowed_payments[kind]:
			return jsonify({'ok': False, 'message': 'Selecciona un medio de pago válido.'}), 400
		line_items = []
		if kind == 'egreso' and form.get('line_items_json'):
			try:
				raw_line_items = json.loads(form['line_items_json'])
			except (TypeError, ValueError):
				return jsonify({'ok': False, 'message': 'La grilla de productos no tiene un formato válido.'}), 400
			if not isinstance(raw_line_items, list) or not raw_line_items or len(raw_line_items) > 100:
				return jsonify({'ok': False, 'message': 'Agrega entre 1 y 100 productos al egreso.'}), 400
			try:
				for line in raw_line_items:
					if not isinstance(line, dict):
						raise ValueError
					line_concept = str(line.get('concepto', '')).strip()
					line_amount = Decimal(str(line.get('importe', '')).strip())
					quantity = str(line.get('cantidad_medida', '')).strip()
					line_destination = str(line.get('destino_nombre', form.get('destino_nombre', ''))).strip()
					if len(line_destination) > 60:
						raise ValueError
					if not line_concept or len(line_concept) > 160 or len(quantity) > 60:
						raise ValueError
					if (
						not line_amount.is_finite()
						or line_amount <= 0
						or line_amount > Decimal('999999.99')
						or line_amount.as_tuple().exponent < -2
					):
						raise ValueError
					line_items.append({
						'concepto': line_concept,
						'cantidad_medida': quantity,
						'destino_nombre': line_destination,
						'importe': line_amount,
					})
			except (InvalidOperation, TypeError, ValueError):
				return jsonify({'ok': False, 'message': 'Revisa concepto, cantidad y monto de cada producto.'}), 400
			concept = line_items[0]['concepto']
			amount = sum((line['importe'] for line in line_items), Decimal('0.00'))
			if amount > Decimal('999999.99'):
				return jsonify({'ok': False, 'message': 'El total del egreso supera S/ 999999.99.'}), 400
		else:
			if not concept or len(concept) > 160:
				return jsonify({'ok': False, 'message': 'El concepto es obligatorio y admite hasta 160 caracteres.'}), 400
			try:
				amount = Decimal(amount_raw)
			except (InvalidOperation, ValueError):
				return jsonify({'ok': False, 'message': 'Ingresa un importe válido mayor que cero.'}), 400
			if (
				not amount.is_finite()
				or amount <= 0
				or amount > Decimal('999999.99')
				or amount.as_tuple().exponent < -2
			):
				return jsonify({'ok': False, 'message': 'El importe debe ser mayor que cero y tener hasta dos decimales.'}), 400
			if kind == 'egreso':
				line_items = [{'concepto': concept, 'cantidad_medida': '', 'importe': amount}]

		comprobante_type = form.get('tipo_comprobante', '').strip()
		if kind == 'egreso' and any(es_concepto_propina(value) for value in
			[concept, form.get('proveedor_nombre'), *[line['concepto'] for line in line_items]]):
			return jsonify(ok=False, message='Las propinas no son egresos operativos. Regístralas con + Propina.'), 400
		internal_default = None
		if kind == 'egreso':
			provider_name = form.get('proveedor_nombre', '').strip()
			provider_document = form.get('proveedor_doc', '').strip()
			internal_default = INTERNAL_PROVIDER_DEFAULTS.get(_catalog_keys(provider_name)[0])
			provider_by_document = Proveedor.query.filter_by(doc_numero=provider_document).first() if provider_document else None
			if not comprobante_type:
				comprobante_type = (
					provider_by_document.tipo_comprobante_habitual
					if provider_by_document and provider_by_document.tipo_comprobante_habitual
					else internal_default or 'Sin Comprobante'
				)
		normalized_concept, _ = _catalog_keys(concept)
		if kind == 'egreso':
			expense_types = EXPENSE_RECEIPT_TYPES
			if not comprobante_type and item:
				comprobante_type = (
					item.tipo_comprobante
					if item.tipo_comprobante in expense_types
					else 'Sin Comprobante'
				)
			if comprobante_type not in expense_types:
				return jsonify({'ok': False, 'message': 'Selecciona un tipo de comprobante válido para el egreso.'}), 400
			concept_entry = CatalogoConceptoEgreso.query.filter_by(clave_normalizada=normalized_concept).first()
			if not concept_entry:
				concept_entry = CatalogoConceptoEgreso(nombre=concept, clave_normalizada=normalized_concept)
				db.session.add(concept_entry)
				db.session.flush()
			for line in line_items:
				line_key, _ = _catalog_keys(line['concepto'])
				line_entry = CatalogoConceptoEgreso.query.filter_by(clave_normalizada=line_key).first()
				if not line_entry:
					db.session.add(CatalogoConceptoEgreso(
						nombre=line['concepto'],
						clave_normalizada=line_key,
					))
			income_concept_entry = None
		else:
			income_concept_entry = CatalogoConceptoIngreso.query.filter_by(clave_normalizada=normalized_concept).first()
			if not income_concept_entry:
				income_concept_entry = CatalogoConceptoIngreso(nombre=concept, clave_normalizada=normalized_concept)
				db.session.add(income_concept_entry)
				db.session.flush()
			concept_entry = None

		serie = form.get('serie_correlativo', '').strip()[:80] or None
		proveedor = None
		proveedor_doc = None
		destino = None
		if kind == 'egreso':
			proveedor_name = form.get('proveedor_nombre', '').strip()
			proveedor_doc = form.get('proveedor_doc', '').strip()
			if item and not proveedor_name and not proveedor_doc:
				proveedor_name = item.proveedor_nombre or ''
				proveedor_doc = item.proveedor_doc or ''
			proveedor_doc = proveedor_doc or None
			if not item and (
				not proveedor_name
				or (not _valid_peruvian_document(proveedor_doc) and not (internal_default and not proveedor_doc))
			):
				return jsonify({'ok': False, 'message': 'El proveedor y su RUC/DNI válido son obligatorios.'}), 400
			if proveedor_doc and not _valid_peruvian_document(proveedor_doc):
				return jsonify({'ok': False, 'message': 'El RUC/DNI debe tener 8 u 11 dígitos.'}), 400
			proveedor = Proveedor.query.filter_by(doc_numero=proveedor_doc).first() if proveedor_doc else None
			if proveedor_doc and not proveedor:
				proveedor = Proveedor(
					nombre_razon_social=proveedor_name[:160],
					doc_numero=proveedor_doc,
					tipo_comprobante_habitual=comprobante_type,
				)
				db.session.add(proveedor)
				db.session.flush()
			proveedor_name = proveedor.nombre_razon_social if proveedor else (proveedor_name or None)
			if proveedor and comprobante_type in EXPENSE_RECEIPT_TYPES:
				proveedor.tipo_comprobante_habitual = comprobante_type
			destination_name = form.get('destino_nombre', '').strip()
			if line_items and line_items[0].get('destino_nombre'):
				destination_name = line_items[0]['destino_nombre']
			if item and not destination_name:
				destination_name = item.destino_nombre or ''
			if not item and not destination_name:
				return jsonify({'ok': False, 'message': 'El destino del egreso es obligatorio.'}), 400
			for line in line_items:
				line['destino_nombre'] = line.get('destino_nombre') or destination_name
				key, _ = _catalog_keys(line['destino_nombre'])
				if key and not CatalogoDestinoEgreso.query.filter_by(clave_normalizada=key).first():
					db.session.add(CatalogoDestinoEgreso(nombre=line['destino_nombre'], clave_normalizada=key))
					db.session.flush()
			if destination_name:
				normalized_destination, _ = _catalog_keys(destination_name)
				destino = CatalogoDestinoEgreso.query.filter_by(clave_normalizada=normalized_destination).first()
				if not destino:
					destino = CatalogoDestinoEgreso(
						nombre=destination_name[:100],
						clave_normalizada=normalized_destination[:100],
					)
					db.session.add(destino)
					db.session.flush()
		else:
			if comprobante_type not in {'Nota de Venta', 'Boleta', 'Factura', 'Documento interno'}:
				return jsonify({'ok': False, 'message': 'Selecciona Nota de Venta, Boleta, Factura o Documento interno.'}), 400
			client_doc = form.get('cliente_doc', '').strip()
			if client_doc and not _valid_peruvian_document(client_doc):
				return jsonify({'ok': False, 'message': 'El DNI/RUC del cliente debe tener 8 u 11 dígitos.'}), 400
			proveedor_name = 'Punto 29'
			proveedor_doc = None

		try:
			upload_data = _read_receipt_upload(request.files.get('adjunto'))
		except ValueError as exc:
			return jsonify({'ok': False, 'message': str(exc)}), 400

		drive_id = None
		warning = ''
		if upload_data:
			try:
				from storage_drive import DriveConfigurationError, DriveStorageError, upload_private_file
			except ImportError as exc:
				app.logger.warning('No está disponible el almacenamiento de adjuntos para el comprobante: %s', exc)
				warning = 'El almacenamiento de adjuntos no está disponible.'
			else:
				try:
					content, extension, mime_type = upload_data
					drive_id = upload_private_file(
						content, f'punto29-{kind}-{uuid.uuid4().hex}{extension}', mime_type,
					)
				except (DriveConfigurationError, DriveStorageError) as exc:
					app.logger.warning('No se pudo subir el adjunto del comprobante a Google Drive: %s', exc)
					warning = 'El almacenamiento de adjuntos no está disponible.'
			if not drive_id and is_production:
				db.session.rollback()
				return jsonify({
					'ok': False,
					'message': f'{warning} No se guardó el movimiento; vuelve a intentarlo.',
				}), 503

		previous_amount = Decimal(item.importe) if item else Decimal('0')
		old_values = {
			'tipo_comprobante': item.tipo_comprobante or '' if item else '',
			'serie_correlativo': item.serie_correlativo or '' if item else '',
			'concepto': item.concepto if item else '',
			'importe': str(previous_amount) if item else '',
			'medio_pago': item.medio_pago if item else '',
			'numero_operacion': item.numero_operacion or '' if item else '',
			'proveedor': item.proveedor_nombre or '' if item else '',
			'proveedor_doc': item.proveedor_doc or '' if item else '',
			'cliente_doc': item.cliente_doc or '' if item else '',
			'destino': item.destino_nombre or '' if item else '',
			'adjunto': item.comprobante_url or '' if item else '',
			'line_items': [
				{
					'concepto': line.concepto,
					'cantidad_medida': line.cantidad_medida or '',
			'destino_nombre': line.destino_nombre or '',
					'importe': str(line.importe),
				}
				for line in item.lineas
			] if item else [],
		}
		previous_payment = item.medio_pago if item else None
		if not cierre:
			cierre = ArqueoCaja(
				id_sede=target_sede_id,
				id_turno=target_turno_id,
				id_usuario=current_user.id_usuario,
				fecha=selected_date,
			)
			db.session.add(cierre)
			try:
				db.session.flush()
			except IntegrityError:
				db.session.rollback()
				cierre = cierre_query.first()
				if not cierre:
					raise
		if item is None:
			item = ArqueoComprobante(
				id_arqueo=cierre.id_arqueo,
				tipo_movimiento=kind,
				fecha_operacion=selected_date,
				id_usuario=current_user.id_usuario,
				sumado_a_cierre=False,
				estado='activo',
			)
			db.session.add(item)
		item.fecha_operacion = selected_date
		item.tipo_comprobante = comprobante_type
		item.serie_correlativo = serie
		item.concepto = concept
		item.id_concepto = concept_entry.id_concepto if concept_entry else None
		item.id_concepto_ingreso = income_concept_entry.id_concepto_ingreso if income_concept_entry else None
		if proveedor is not None or not existing_id:
			item.proveedor = proveedor
		item.proveedor_nombre = proveedor_name
		item.proveedor_doc = proveedor_doc
		item.cliente_doc = (form.get('cliente_doc', '').strip() or None) if kind == 'ingreso' else None
		item.destino = destino
		item.destino_nombre = destino.nombre if destino else (destination_name or None) if kind == 'egreso' else None
		item.medio_pago = payment
		item.numero_operacion = form.get('numero_operacion', '').strip()[:80] or None
		item.importe = amount
		item.lineas.clear()
		if kind == 'egreso':
			item.lineas.extend(
				ArqueoComprobanteLinea(
					concepto=line['concepto'],
					cantidad_medida=line['cantidad_medida'] or None,
					destino_nombre=line.get('destino_nombre') or destination_name,
					importe=line['importe'],
				)
				for line in line_items
			)
		if drive_id:
			item.comprobante_url = url_for('drive_file_view', file_id=drive_id)
		elif kind == 'ingreso' and form.get('quitar_adjunto') == '1':
			item.comprobante_url = None

		channel_by_payment = {
			'efectivo': 'efectivo',
			'pos': 'pos_tarjetas',
			'yape': 'yape',
			'plin': 'plin',
		}
		if existing_id and item.sumado_a_cierre and kind == 'ingreso':
			old_channel = channel_by_payment.get(previous_payment)
			new_channel = channel_by_payment.get(payment)
			try:
				locked_fields = set(json.loads(cierre.campos_bloqueados_json or '[]'))
			except (TypeError, ValueError):
				locked_fields = set()
			if not is_admin and any(
				channel in locked_fields
				for channel in (old_channel, new_channel)
				if channel
			):
				db.session.rollback()
				return jsonify({'ok': False, 'message': 'El canal asociado está bloqueado para este cierre.'}), 409
			changed_channels = []
			if old_channel == new_channel and new_channel:
				channel_delta = float(amount - previous_amount)
				if channel_delta:
					setattr(
						cierre, new_channel,
						_safe_float(getattr(cierre, new_channel), 0.0) + channel_delta,
					)
					changed_channels.append(new_channel)
			elif old_channel != new_channel:
				if old_channel:
					setattr(cierre, old_channel, max(
						0.0, _safe_float(getattr(cierre, old_channel), 0.0) - float(previous_amount),
					))
					changed_channels.append(old_channel)
				if new_channel:
					setattr(cierre, new_channel, _safe_float(getattr(cierre, new_channel), 0.0) + float(amount))
					changed_channels.append(new_channel)
			for channel in changed_channels:
				_audit_arqueo_event_with_user(
					cierre, 'EDICION_COMPROBANTE', channel,
					None, str(getattr(cierre, channel)), current_user.id_usuario,
				)

		db.session.flush()
		change_values = {
			'tipo_comprobante': [old_values['tipo_comprobante'], item.tipo_comprobante or ''],
			'serie_correlativo': [old_values['serie_correlativo'], item.serie_correlativo or ''],
			'concepto': [old_values['concepto'], item.concepto],
			'importe': [old_values['importe'], str(amount)],
			'medio_pago': [old_values['medio_pago'], item.medio_pago],
			'numero_operacion': [old_values['numero_operacion'], item.numero_operacion or ''],
			'proveedor': [old_values['proveedor'], item.proveedor_nombre or ''],
			'proveedor_doc': [old_values['proveedor_doc'], item.proveedor_doc or ''],
			'cliente_doc': [old_values['cliente_doc'], item.cliente_doc or ''],
			'destino': [old_values['destino'], item.destino_nombre or ''],
			'line_items': [
				old_values['line_items'],
				[
					{
						'concepto': line['concepto'],
						'cantidad_medida': line['cantidad_medida'],
					'destino_nombre': line.get('destino_nombre', ''),
						'importe': str(line['importe']),
					}
					for line in line_items
				] if kind == 'egreso' else [],
			],
		}
		changed_fields = {
			field: values for field, values in change_values.items()
			if values[0] != values[1]
		}
		if old_values['adjunto'] != (item.comprobante_url or ''):
			changed_fields['adjunto'] = [old_values.get('adjunto', ''), item.comprobante_url or '']
		if not existing_id or changed_fields:
			db.session.add(ArqueoComprobanteHistorial(
				id_comprobante=item.id_comprobante,
				id_usuario=current_user.id_usuario,
				accion='ACTUALIZADO' if existing_id else 'CREADO',
				cambios_json=json.dumps(changed_fields if existing_id else change_values, ensure_ascii=False),
			))
			event_name = 'NUEVO_GASTO' if kind == 'egreso' else 'NUEVO_INGRESO'
			_audit_arqueo_event_with_user(
				cierre, event_name if not existing_id else 'EDICION_COMPROBANTE',
				concept, old_values['importe'] or None, str(amount), current_user.id_usuario,
			)
		gastos = _safe_json_list(cierre.gastos_json)
		resumen = _calc_cierre_operativo(
			_safe_float(cierre.monto_inicial),
			_safe_float(cierre.pos_tarjetas),
			_safe_float(cierre.yape),
			_safe_float(cierre.plin),
			_safe_float(cierre.efectivo),
			_safe_float(cierre.venta_sistema),
			gastos,
			gastos_detallados=_detailed_expenses_total(cierre.id_arqueo),
			propinas_pendientes=resumen_propinas(cierre.id_arqueo)['pendiente'],
		)
		cierre.monto_final = resumen['subtotal']
		if operation is not None:
			operation.resultado_id = item.id_comprobante
			db.session.add(EventoSistema(
				modulo='arqueo', id_sede=target_sede_id, id_usuario=current_user.id_usuario,
				origen=request.headers.get('X-Client-ID', '')[:80],
			))
		db.session.commit()

		return jsonify({
			'ok': True,
			'item': _comprobante_payload(
				item, _comprobante_edit_metadata([item]).get(item.id_comprobante),
			),
			'warning': warning,
			'resumen': resumen,
			'comparison': {
				'total_comprobantes_ingreso': _detailed_income_total(cierre.id_arqueo) - resumen_propinas(cierre.id_arqueo)['total'],
				'venta_pos': _safe_float(cierre.venta_sistema),
			},
			'channels': {
				'pos_tarjetas': _safe_float(cierre.pos_tarjetas),
				'yape': _safe_float(cierre.yape),
				'plin': _safe_float(cierre.plin),
				'efectivo': _safe_float(cierre.efectivo),
			},
		}), 200 if existing_id else 201

	@app.route('/api/arqueo/propinas', methods=['GET', 'POST'])
	@login_required
	def arqueo_propinas_api():
		if not current_user.can_view('arqueo'):
			return jsonify(ok=False, message='No tienes permiso para consultar el arqueo.'), 403
		day = _get_selected_app_date()
		site, shift = _arqueo_scope(current_user, request.args)
		query = ArqueoCaja.query.filter_by(id_sede=site, id_turno=shift, fecha=day)
		if request.method == 'POST':
			query = query.with_for_update()
		cierre = query.order_by(ArqueoCaja.id_arqueo.desc()).first()
		if not cierre:
			return jsonify(ok=False, message='Confirma la apertura antes de registrar propinas.'), 409
		if 'arqueo_id' in request.args and request.args.get('arqueo_id', type=int) != cierre.id_arqueo:
			return jsonify(ok=False, message='La caja activa cambió. Recarga el arqueo antes de guardar la propina.'), 409
		if current_user.rol_nombre != 'admin_general' and cierre.id_usuario != current_user.id_usuario:
			return jsonify(ok=False, message='Esta caja pertenece a otro usuario.'), 403
		if request.method == 'POST' and _arqueo_readonly(current_user, cierre, day):
			return jsonify(ok=False, message='Esta caja está en solo lectura o pertenece a otro usuario.'), 403
		if request.method == 'GET':
			return jsonify(ok=True, **resumen_propinas(cierre.id_arqueo))
		payload = request.get_json(silent=True)
		if not isinstance(payload, dict):
			return jsonify(ok=False, message='La solicitud de propina no es válida.'), 400
		action = payload.get('accion', 'registrar')
		permission = 'update' if action == 'entregar' else 'insert'
		if not current_user.can_write('arqueo', permission):
			return jsonify(ok=False, message='No tienes permiso para registrar o entregar propinas.'), 403
		# La fecha operativa no cambia cuando una caja abierta cruza medianoche.
		if cierre.cerrado_en:
			return jsonify(ok=False, message='No se modifican propinas de cajas cerradas.'), 409
		stage = _arqueo_active_stage(cierre)
		if action == 'registrar':
			if cierre.etapa_edicion is not None and not _can_edit_arqueo_stage(current_user):
				return jsonify(ok=False, message='No tienes permiso para editar esta etapa confirmada.'), 403
			if not (stage == 2 and cierre.etapa_edicion is None or cierre.etapa_edicion == 2):
				return jsonify(ok=False, message='Registra la propina en Operación; habilita Editar etapa si ya la confirmaste.'), 409
			token = payload.get('client_uuid')
			try:
				if not isinstance(token, str) or str(uuid.UUID(token)) != token:
					raise ValueError
			except (ValueError, AttributeError):
				return jsonify(ok=False, message='Falta el identificador único de la propina. Vuelve a abrir el formulario.'), 400
			try:
				amount = Decimal(str(payload.get('monto', '')))
				if not amount.is_finite() or amount <= 0 or amount > Decimal('999999.99') or amount.as_tuple().exponent < -2:
					raise ValueError
			except (InvalidOperation, ValueError):
				return jsonify(ok=False, message='El monto de la propina debe ser mayor que cero y tener hasta dos decimales.'), 400
			payment = payload.get('medio_pago')
			waiter = payload.get('mesero')
			receipt = payload.get('comprobante')
			delivered = payload.get('entregada')
			if payment not in ('tarjeta', 'yape', 'plin'):
				return jsonify(ok=False, message='Selecciona Tarjeta, Yape o Plin.'), 400
			if not isinstance(waiter, str) or not waiter.strip() or len(waiter.strip()) > 120:
				return jsonify(ok=False, message='Indica el mesero (hasta 120 caracteres).'), 400
			if not isinstance(receipt, str) or not receipt.strip() or len(receipt.strip()) > 80:
				return jsonify(ok=False, message='Indica la boleta o comprobante relacionado (hasta 80 caracteres).'), 400
			if type(delivered) is not bool:
				return jsonify(ok=False, message='Indica si la propina fue entregada en efectivo: sí o no.'), 400
			existing = ArqueoPropina.query.filter_by(client_uuid=token).first()
			if existing:
				if (existing.id_arqueo != cierre.id_arqueo or existing.monto != amount
					or existing.medio_pago != payment or existing.mesero != waiter.strip()
					or existing.comprobante != receipt.strip()):
					return jsonify(ok=False, message='Ese identificador ya se usó para otra propina. No se duplicó el registro.'), 409
				return jsonify(ok=True, item=propina_payload(existing), **resumen_propinas(cierre.id_arqueo))
			item = ArqueoPropina(id_arqueo=cierre.id_arqueo, client_uuid=token, monto=amount,
				medio_pago=payment, mesero=waiter.strip(), comprobante=receipt.strip(),
				entregada=delivered, creado_por=current_user.id_usuario)
			if delivered:
				item.entregado_por = current_user.id_usuario
				item.entregado_en = datetime.utcnow()
			db.session.add(item)
			try:
				db.session.flush()
			except IntegrityError:
				db.session.rollback()
				return jsonify(ok=False, retry_same=True, message='Ya existe una propina con ese identificador. Reintenta para consultar el registro; no se duplicó.'), 409
			_audit_arqueo_event(cierre, 'PROPINA_REGISTRADA', 'propinas', None, propina_payload(item))
		elif action == 'entregar':
			if type(payload.get('id')) is not int or payload['id'] <= 0:
				return jsonify(ok=False, message='Selecciona una propina válida para marcar su entrega.'), 400
			if cierre.etapa_edicion is not None and cierre.etapa_edicion != 2:
				return jsonify(ok=False, message='Confirma los cambios de la etapa en edición antes de entregar la propina.'), 409
			item = ArqueoPropina.query.filter_by(id_propina=payload.get('id'), id_arqueo=cierre.id_arqueo).first()
			if not item:
				return jsonify(ok=False, message='La propina no pertenece a este cierre.'), 404
			if not item.entregada:
				item.entregada = True
				item.entregado_por = current_user.id_usuario
				item.entregado_en = datetime.utcnow()
				_audit_arqueo_event(cierre, 'PROPINA_ENTREGADA', 'propinas', None, propina_payload(item))
		else:
			return jsonify(ok=False, message='Acción de propina no válida.'), 400
		# Actualiza únicamente el cierre actual por la acción explícita del usuario.
		db.session.flush()
		tips = resumen_propinas(cierre.id_arqueo)
		metrics = _calc_cierre_operativo(cierre.monto_inicial or 0, cierre.pos_tarjetas or 0,
			cierre.yape or 0, cierre.plin or 0, cierre.efectivo or 0, cierre.venta_sistema or 0,
			_safe_json_list(cierre.gastos_json), _detailed_expenses_total(cierre.id_arqueo), tips['pendiente'])
		cierre.monto_final = metrics['subtotal']
		db.session.commit()
		return jsonify(ok=True, item=propina_payload(item), **tips), 201 if action == 'registrar' else 200

	@app.route('/arqueo', methods=['GET', 'POST'])
	@login_required
	def arqueo():
		if not current_user.can_view('arqueo'):
			return _forbidden_redirect()
		selected_date = _get_selected_app_date()
		is_admin_general = current_user.rol_nombre == 'admin_general'

		history = _own_arqueo_history(current_user, selected_date)
		target_sede_id, target_turno_id = (history.id_sede, history.id_turno) if history else _arqueo_scope(current_user, request.args)
		if request.method == 'POST':
			# Serialize opening across both shifts, even when no cash record exists yet.
			db.session.query(Sede.id_sede).filter_by(id_sede=target_sede_id).with_for_update().scalar()

		cierre_query = ArqueoCaja.query.filter(
			ArqueoCaja.id_sede == target_sede_id,
			ArqueoCaja.id_turno == target_turno_id,
			ArqueoCaja.fecha == selected_date,
		)
		if request.method == 'POST':
			cierre_query = cierre_query.with_for_update()
		cierre = history or cierre_query.order_by(ArqueoCaja.id_arqueo.desc()).first()
		is_historical = selected_date < _get_operation_date().date()
		if request.method == 'GET' and is_historical and not is_admin_general and (
			not cierre or cierre.id_usuario != current_user.id_usuario
		):
			cierre = ArqueoCaja.query.filter_by(fecha=selected_date, id_usuario=current_user.id_usuario).order_by(
				ArqueoCaja.id_arqueo.desc(),
			).first()
			if cierre:
				history = cierre
				target_sede_id, target_turno_id = cierre.id_sede, cierre.id_turno
		readonly = _arqueo_readonly(current_user, cierre, selected_date)
		try:
			locked_fields_for_shared_close = set(json.loads(cierre.campos_bloqueados_json or '[]')) if cierre else set()
		except (TypeError, ValueError):
			locked_fields_for_shared_close = set()
		if cierre and cierre.efectivo_entregado_guardado:
			locked_fields_for_shared_close.add('efectivo_entregado')
		if cierre and cierre.efectivo_dejado_guardado:
			locked_fields_for_shared_close.add('efectivo_dejado_caja_real')
		can_complete_shared_closure = bool(
			cierre and not is_admin_general and cierre.id_usuario != current_user.id_usuario
			and not cierre.cerrado_en and not is_historical
			and _arqueo_active_stage(cierre, is_historical) in (3, 4)
			and (
				current_user.can_write('arqueo', 'insert')
				or current_user.can_write('arqueo', 'update')
			)
		)
		opening_blocker = (
			_unclosed_arqueo_for_scope(target_sede_id, target_turno_id, selected_date, owner_id=current_user.id_usuario)
			if request.method == 'GET' and not is_admin_general else None
		)

		if request.method == 'POST':
			if request.is_json:
				payload = request.get_json(silent=True) or {}
			else:
				payload = {'fields': _extract_fields_from_form(request.form)}
			if not isinstance(payload, dict):
				return jsonify({'ok': False, 'message': 'La solicitud del arqueo no es válida.'}), 400
			if not isinstance(payload.get('fields', {}), dict):
				return jsonify({'ok': False, 'message': 'Los campos del arqueo no tienen un formato válido.'}), 400
			payload.setdefault('fields', {})
			action = payload.get('section', 'partial')
			fields = payload['fields']
			shared_audit_fields = {'efectivo_entregado', 'efectivo_dejado_caja_real'}
			shared_completion_action = bool(
				can_complete_shared_closure and (
					(action == 'partial' and payload.get('stage') == 3 and fields
						and set(fields).issubset(shared_audit_fields)
						and not set(fields).intersection(locked_fields_for_shared_close))
					or (action == 'confirmar_auditoria' and payload.get('stage') == 3)
					or (action == 'confirmar_cierre' and payload.get('stage') == 4
						and _arqueo_stage_confirmed(cierre, 3, is_historical))
				)
			)
			if cierre and not is_admin_general and cierre.id_usuario != current_user.id_usuario and not shared_completion_action:
				abort(403, description='Esta caja pertenece a otro usuario; solo puedes completar la auditoría y el cierre.')
			if readonly and not shared_completion_action:
				return jsonify(ok=False, message='Este cierre está disponible solo para consulta.'), 409
			if not current_user.can_write('arqueo', 'update') and not current_user.can_write('arqueo', 'insert'):
				return jsonify({'ok': False, 'message': 'No tienes permiso para guardar el arqueo.'}), 403
			opening_action = request.is_json and action == 'apertura'
			if opening_action and not is_admin_general:
				morning = _morning_arqueo_blocker(target_sede_id, target_turno_id, selected_date)
				if morning:
					message = 'Debe cerrar el turno de la Mañana antes de iniciar el de la Tarde'
					redirect_url = None
					if morning.id_usuario == current_user.id_usuario:
						redirect_url = url_for('arqueo', sede=morning.id_sede, turno=morning.id_turno, fecha=selected_date.isoformat())
						if can_change_shift(current_user) or morning.id_turno == current_user.id_turno:
							flash(message, 'warning')
						else:
							redirect_url = None
					return jsonify(ok=False, message=message, redirect_url=redirect_url), 409
				opening_blocker = _unclosed_arqueo_for_scope(
					target_sede_id, target_turno_id, selected_date, lock=True, owner_id=current_user.id_usuario,
				)
				if opening_blocker:
					return jsonify({
						'ok': False,
						'message': (
							f"La caja del {opening_blocker.fecha.strftime('%d/%m/%Y')} "
							"aún no está cerrada. Confirma su cierre antes de abrir otra caja."
						),
					}), 409
			legacy_started = _arqueo_has_legacy_progress(cierre)
			if not opening_action and not (
				(cierre and (cierre.apertura_confirmada_en or legacy_started))
			):
				return jsonify({
					'ok': False,
					'message': 'Confirma la apertura de caja antes de registrar movimientos.',
				}), 409

			if cierre is None:
				try:
					cierre = ArqueoCaja(
						id_sede=target_sede_id,
						id_turno=target_turno_id,
						id_usuario=current_user.id_usuario,
						fecha=selected_date,
					)
					db.session.add(cierre)
					db.session.flush()
				except IntegrityError:
					db.session.rollback()
					cierre = ArqueoCaja.query.filter(
						ArqueoCaja.id_sede == target_sede_id,
						ArqueoCaja.id_turno == target_turno_id,
						ArqueoCaja.fecha == selected_date,
					).first()

			if opening_action:
				fields = payload.get('fields') or {}
				if fields.get('monto_inicial') in ('', None):
					return jsonify({'ok': False, 'message': 'Registra el monto real de apertura antes de confirmar.'}), 400
				try:
					opening_amount = float(fields['monto_inicial'])
				except (TypeError, ValueError):
					return jsonify({'ok': False, 'message': 'El monto de apertura no es válido.'}), 400
				if not isfinite(opening_amount) or opening_amount < 0:
					return jsonify({'ok': False, 'message': 'El monto de apertura debe ser un importe válido mayor o igual a cero.'}), 400
				if _arqueo_stage_confirmed(cierre, 1):
					return jsonify({'ok': False, 'message': 'La apertura ya fue confirmada.'}), 409
				saved = _process_arqueo_save(
					cierre, {'fields': {'monto_inicial': opening_amount}},
					is_admin_general, current_user, target_sede_id,
					allow_locked_fields=True, commit_changes=False,
				)
				if not saved.get('ok'):
					db.session.rollback()
					return jsonify(saved), 500
				if not cierre.apertura_confirmada_en:
					cierre.apertura_confirmada_en = datetime.now(timezone.utc).replace(tzinfo=None)
					cierre.apertura_confirmada_por = current_user.id_usuario
					_audit_arqueo_event_with_user(
						cierre, 'APERTURA_CONFIRMADA', 'apertura', None,
						cierre.apertura_confirmada_en.isoformat(), current_user.id_usuario,
					)
				db.session.commit()
				return jsonify({
					'ok': True,
					'apertura_confirmada': True,
					'apertura_confirmada_en': _format_peru_datetime(cierre.apertura_confirmada_en),
					'apertura_confirmada_por': cierre.apertura_confirmada_por,
					'active_stage': _arqueo_active_stage(cierre, is_historical),
				})

			if action == 'editar_etapa':
				stage = payload.get('stage')
				if not _can_edit_arqueo_stage(current_user):
					return jsonify({'ok': False, 'message': 'No tienes permiso para editar etapas confirmadas.'}), 403
				if type(stage) is not int or stage not in (1, 2, 3) or not _arqueo_stage_confirmed(cierre, stage, is_historical):
					return jsonify({'ok': False, 'message': 'La etapa indicada no está confirmada o no se puede editar.'}), 409
				if cierre.etapa_edicion not in (None, stage):
					return jsonify({'ok': False, 'message': 'Finaliza la edición de la etapa actual antes de abrir otra.'}), 409
				if cierre.etapa_edicion != stage:
					cierre.etapa_edicion = stage
					_audit_arqueo_event_with_user(
						cierre, 'EDICION_ETAPA_INICIADA', f'etapa_{stage}', None, stage,
						current_user.id_usuario,
					)
					db.session.commit()
				return jsonify({'ok': True, 'etapa_edicion': stage})

			if action == 'confirmar_edicion_etapa':
				stage = payload.get('stage')
				if not _can_edit_arqueo_stage(current_user):
					return jsonify({'ok': False, 'message': 'No tienes permiso para finalizar la edición de etapas.'}), 403
				if type(stage) is not int or cierre.etapa_edicion != stage:
					return jsonify({'ok': False, 'message': 'La etapa no está abierta para edición.'}), 409
				cierre.etapa_edicion = None
				_audit_arqueo_event_with_user(
					cierre, 'EDICION_ETAPA_FINALIZADA', f'etapa_{stage}', stage, None,
					current_user.id_usuario,
				)
				db.session.commit()
				return jsonify({'ok': True, 'etapa_edicion': None})

			if action == 'confirmar_detallado':
				if type(payload.get('stage')) is not int or payload.get('stage') != 2:
					return jsonify({'ok': False, 'message': 'La confirmación indicada no corresponde a Operación.'}), 400
				movement_type = (payload.get('fields') or {}).get('tipo_movimiento')
				if movement_type not in ('egreso', 'ingreso'):
					return jsonify({'ok': False, 'message': 'Selecciona egresos o ingresos detallados para confirmar.'}), 400
				detail_field = {
					'egreso': ('egresos_detallados_confirmados', 'egresos_detallados'),
					'ingreso': ('ingresos_detallados_confirmados', 'ingresos_detallados'),
				}[movement_type]
				if cierre.etapa_edicion is not None or _arqueo_active_stage(cierre, is_historical) != 2:
					if (
						cierre.etapa_edicion is None
						and _arqueo_active_stage(cierre, is_historical) > 2
						and _arqueo_detail_confirmations(cierre, is_historical)[
							'egresos' if movement_type == 'egreso' else 'ingresos'
						]
					):
						detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
						return jsonify({
							'ok': True,
							'already_confirmed': True,
							'active_stage': _arqueo_active_stage(cierre, is_historical),
							'egresos_detallados_confirmados': detail_confirmations['egresos'],
							'ingresos_detallados_confirmados': detail_confirmations['ingresos'],
						})
					return jsonify({'ok': False, 'message': 'La etapa Operación ya no está habilitada para confirmar.'}), 409
				field_name, audit_name = detail_field
				if getattr(cierre, field_name):
					return jsonify({'ok': False, 'message': 'El cierre de este tipo de movimiento ya fue confirmado.'}), 409
				setattr(cierre, field_name, True)
				_audit_arqueo_event_with_user(
					cierre, 'DETALLADO_CONFIRMADO', audit_name, None,
					datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
					current_user.id_usuario,
				)
				db.session.commit()
				detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
				return jsonify({
					'ok': True,
					'egresos_detallados_confirmados': detail_confirmations['egresos'],
					'ingresos_detallados_confirmados': detail_confirmations['ingresos'],
				})

			if action in {'confirmar_operacion', 'confirmar_auditoria', 'confirmar_cierre'}:
				stage_by_action = {
					'confirmar_operacion': 2,
					'confirmar_auditoria': 3,
					'confirmar_cierre': 4,
				}
				stage = stage_by_action[action]
				current_active_stage = _arqueo_active_stage(cierre, is_historical)
				if (
					cierre.etapa_edicion is None
					and (
						current_active_stage > stage
						or (stage == 4 and bool(cierre.cerrado_en))
					)
					and _arqueo_stage_confirmed(cierre, stage, is_historical)
				):
					detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
					return jsonify({
						'ok': True,
						'already_confirmed': True,
						'active_stage': current_active_stage,
						'seccion_1_guardada': bool(cierre.seccion_1_guardada),
						'efectivo_entregado_guardado': bool(cierre.efectivo_entregado_guardado),
						'efectivo_dejado_guardado': bool(cierre.efectivo_dejado_guardado),
						'closure_complete': bool(cierre.cerrado_en),
						'egresos_detallados_confirmados': detail_confirmations['egresos'],
						'ingresos_detallados_confirmados': detail_confirmations['ingresos'],
					})
				if cierre.etapa_edicion is not None or _arqueo_active_stage(cierre, is_historical) != stage:
					return jsonify({'ok': False, 'message': 'La etapa ya no está habilitada para confirmar.'}), 409
				try:
					saved_fields = set(json.loads(cierre.campos_bloqueados_json or '[]'))
				except (TypeError, ValueError):
					saved_fields = set()
				if stage == 2:
					detail_readiness = _arqueo_detail_readiness(cierre, is_historical)
					if not all(item['confirmed'] for item in detail_readiness.values()):
						return jsonify({
							'ok': False,
							'message': 'Confirma el cierre de egresos y el cierre de ingresos detallados antes de continuar, incluso si no tienen movimientos.',
						}), 409
					has_saved_positive_channel = any(
						field in saved_fields and _safe_float(getattr(cierre, field), 0.0) > 0
						for field in ('pos_tarjetas', 'yape', 'plin', 'efectivo')
					)
					if not (cierre.venta_sistema_guardada and has_saved_positive_channel):
						db.session.rollback()
						return jsonify({
							'ok': False,
							'message': 'Guarda la Venta del Sistema y un canal de ingreso con monto mayor a 0 antes de confirmar Operación.',
						}), 409
					cierre.seccion_1_guardada = True
					audit_field = 'operacion'
				elif stage == 3:
					audit_labels = {'efectivo_entregado': 'Efectivo entregado (real)',
						'efectivo_dejado_caja_real': 'Efectivo en caja (Real)'}
					missing = [name for name in audit_labels if name not in saved_fields]
					if missing:
						return jsonify(ok=False, fields=missing, message='Falta ingresar y guardar: ' +
							', '.join(audit_labels[name] for name in missing) + '. Si no hay efectivo, escribe 0.'), 409
					cierre.efectivo_entregado_guardado = True
					cierre.efectivo_dejado_guardado = True
					audit_field = 'auditoria'
				else:
					if not _arqueo_stage_confirmed(cierre, 3, is_historical):
						return jsonify({'ok': False, 'message': 'Confirma Auditoría antes de cerrar el arqueo.'}), 409
					cierre.cerrado_en = datetime.now(timezone.utc).replace(tzinfo=None)
					cierre.cerrado_por = current_user.id_usuario
					audit_field = 'cierre'
				_audit_arqueo_event_with_user(
					cierre, 'ETAPA_CONFIRMADA', audit_field, None,
					datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
					current_user.id_usuario,
				)
				db.session.commit()
				detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
				return jsonify({
					'ok': True,
					'active_stage': _arqueo_active_stage(cierre, is_historical),
					'seccion_1_guardada': bool(cierre.seccion_1_guardada),
					'efectivo_entregado_guardado': bool(cierre.efectivo_entregado_guardado),
					'efectivo_dejado_guardado': bool(cierre.efectivo_dejado_guardado),
					'closure_complete': bool(cierre.cerrado_en),
					'egresos_detallados_confirmados': detail_confirmations['egresos'],
					'ingresos_detallados_confirmados': detail_confirmations['ingresos'],
				})

			fields = payload.get('fields') or {}
			if 'gastos' in fields:
				gastos = fields['gastos']
				if not isinstance(gastos, list) or any(not isinstance(item, dict) for item in gastos):
					return jsonify({'ok': False, 'message': 'La lista de gastos no es válida.'}), 400
				legacy_gastos = {str(item.get('id')): item for item in _safe_json_list(cierre.gastos_json)}
				for item in gastos:
					previous = legacy_gastos.get(str(item.get('id')))
					if any(es_concepto_propina((entry or {}).get(key)) for entry in (item, previous) for key in ('tipo', 'nombre')):
						if not previous or item.get('deleted') or any(
							str(item.get(key, '')) != str(previous.get(key, '')) for key in ('tipo', 'nombre')
						) or _safe_float(item.get('monto'), -1) != _safe_float(previous.get('monto'), -1):
							return jsonify(ok=False, message='Usa + Propina. Las propinas no son gastos operativos; los registros antiguos se conservan sin cambios.'), 400
					if item.get('monto') in ('', None):
						continue
					try:
						valid = isfinite(float(item['monto'])) and float(item['monto']) >= 0
					except (ValueError, TypeError):
						valid = False
					if not valid:
						return jsonify({'ok': False, 'message': 'El importe del gasto no es válido.'}), 400
				if cierre.etapa_edicion == 2:
					existing_ids = {str(item.get('id')) for item in _safe_json_list(cierre.gastos_json)}
					incoming_ids = [str(item.get('id')) for item in gastos]
					if len(incoming_ids) != len(set(incoming_ids)):
						return jsonify({'ok': False, 'message': 'Conserva los identificadores y registros de gastos históricos.'}), 409
			for name, value in fields.items():
				if name in {'observaciones', 'gastos'} or value in ('', None):
					continue
				try:
					valid = not isinstance(value, bool) and isfinite(float(value)) and float(value) >= 0
				except (ValueError, TypeError):
					valid = False
				if not valid:
					label = {'efectivo_entregado': 'Efectivo entregado (real)',
						'efectivo_dejado_caja_real': 'Efectivo en caja (Real)'}.get(name, name.replace('_', ' '))
					return jsonify(ok=False, fields=[name], message=f'Revisa {label}: ingresa un importe numérico mayor o igual a cero.'), 400
			field_stages = _arqueo_fields_stage(fields)
			if field_stages is None or len(field_stages) > 1:
				return jsonify({'ok': False, 'message': 'Los campos enviados no corresponden a una sola etapa válida.'}), 400
			active_stage = _arqueo_active_stage(cierre, is_historical)
			editing_stage = cierre.etapa_edicion
			if editing_stage is not None and not _can_edit_arqueo_stage(current_user):
				return jsonify({'ok': False, 'message': 'La etapa está en edición administrativa.'}), 403
			allowed_stage = editing_stage if editing_stage is not None else active_stage
			requested_stage = payload.get('stage', allowed_stage)
			if type(requested_stage) is not int or requested_stage != allowed_stage or (field_stages and field_stages != {allowed_stage}):
				return jsonify({'ok': False, 'message': 'La etapa solicitada no está habilitada para los campos enviados.'}), 409
			if allowed_stage not in (1, 2, 3):
				return jsonify({'ok': False, 'message': 'No hay campos editables en esta etapa.'}), 409
			channel_fields = {'pos_tarjetas', 'yape', 'plin', 'efectivo', 'venta_sistema'}
			if allowed_stage == 2 and channel_fields.intersection(fields):
				detail_readiness = _arqueo_detail_readiness(cierre, is_historical)
				if not all(item['ready'] for item in detail_readiness.values()):
					return jsonify({
						'ok': False,
						'message': 'Confirma los egresos e ingresos que tienen comprobantes antes de editar los canales.',
					}), 409
			result = _process_arqueo_save(
				cierre, payload, is_admin_general, current_user, target_sede_id,
				allow_locked_fields=True,
				can_edit_confirmed_stage=(editing_stage == allowed_stage),
			)

			if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
				return jsonify(result)
			flash('Cambios de cierre guardados.', 'ok')
			return redirect(url_for('arqueo', sede=target_sede_id, turno=target_turno_id))

		if cierre and cierre.gastos_json:
			try:
				gastos_actuales = json.loads(cierre.gastos_json)
			except (TypeError, ValueError):
				gastos_actuales = []
		else:
			gastos_actuales = []
		gastos_actuales, gastos_normalizados = _normalizar_gastos_arqueo(gastos_actuales)
		# Consultar un arqueo nunca debe normalizar ni guardar sus gastos históricos.

		monto_inicial = _safe_float(cierre.monto_inicial if cierre else 0.0, 0.0)
		pos_tarjetas = _safe_float(cierre.pos_tarjetas if cierre else 0.0, 0.0)
		yape = _safe_float(cierre.yape if cierre else 0.0, 0.0)
		plin = _safe_float(cierre.plin if cierre else 0.0, 0.0)
		efectivo = _safe_float(cierre.efectivo if cierre else 0.0, 0.0)
		venta_sistema = _safe_float(cierre.venta_sistema if cierre else 0.0, 0.0)
		try:
			locked_fields = json.loads(cierre.campos_bloqueados_json or '[]') if cierre else []
		except (TypeError, ValueError):
			locked_fields = []
		if cierre and cierre.efectivo_entregado_guardado:
			locked_fields = sorted(set(locked_fields).union({'efectivo_entregado'}))
		if cierre and cierre.efectivo_dejado_guardado:
			locked_fields = sorted(set(locked_fields).union({'efectivo_dejado_caja_real'}))
		audit_enabled = bool(
			cierre and cierre.venta_sistema_guardada
			and set(locked_fields).intersection({'pos_tarjetas', 'yape', 'plin', 'efectivo'})
		)
		resumen = _calc_cierre_operativo(
			monto_inicial,
			pos_tarjetas,
			yape,
			plin,
			efectivo,
			venta_sistema,
			gastos_actuales,
			gastos_detallados=_detailed_expenses_total(cierre.id_arqueo) if cierre else 0.0,
			propinas_pendientes=resumen_propinas(cierre.id_arqueo if cierre else None)['pendiente'],
		)
		legacy_started = _arqueo_has_legacy_progress(cierre)
		apertura_confirmada = bool(cierre and (cierre.apertura_confirmada_en or legacy_started))
		active_stage = _arqueo_active_stage(cierre, is_historical)
		requested_stage = request.args.get('etapa', '').strip()
		try:
			requested_stage = int(requested_stage)
		except (TypeError, ValueError):
			requested_stage = active_stage
		selected_stage = requested_stage if (
			1 <= requested_stage <= active_stage
			or (cierre and cierre.etapa_edicion == requested_stage)
		) else active_stage
		can_insert = not readonly and current_user.can_write('arqueo', 'insert')
		can_update = _can_edit_arqueo_stage(current_user)
		can_edit_selected_stage = bool(
			(can_insert or can_update)
			and (
				(
					not (cierre and cierre.cerrado_en)
					and selected_stage < 4
					and (selected_stage == active_stage or _arqueo_stage_confirmed(cierre, selected_stage, is_historical))
				)
				or (cierre and cierre.etapa_edicion == selected_stage and can_update)
			)
		)
		propinas = resumen_propinas(cierre.id_arqueo if cierre else None)
		ingresos_comprobantes = (_detailed_income_total(cierre.id_arqueo) if cierre else 0.0) - propinas['total']
		diferencia_comprobantes_pos = ingresos_comprobantes - venta_sistema

		historial_query = ArqueoCaja.query.filter(
			ArqueoCaja.fecha == selected_date,
			ArqueoCaja.id_sede == target_sede_id,
			ArqueoCaja.id_turno == target_turno_id,
		)
		if not is_admin_general:
			historial_query = ArqueoCaja.query.filter(
				ArqueoCaja.fecha == selected_date,
				ArqueoCaja.id_usuario == current_user.id_usuario,
			)
		historial_cierres = historial_query.order_by(ArqueoCaja.id_arqueo.desc()).limit(20).all()
		historial_auditoria = []
		if cierre:
			historial_auditoria = _historial_arqueo_por_alcance(cierre)
		audit_actors = _audit_actor_map(historial_auditoria)
		historial_auditoria_view = [
			_audit_log_payload(log, audit_actors) for log in historial_auditoria
		]
		latest_admin_edit = None
		if cierre:
			latest_admin_edit = db.session.query(
				ArqueoCajaHistorial, Usuario,
			).join(
				Usuario, Usuario.id_usuario == ArqueoCajaHistorial.usuario_id,
			).join(
				Rol, Rol.id_rol == Usuario.id_rol,
			).filter(
				ArqueoCajaHistorial.id_arqueo == cierre.id_arqueo,
				or_(
					ArqueoCajaHistorial.tipo_evento == 'GUARDADO_MANUAL',
					and_(
						ArqueoCajaHistorial.tipo_evento == 'EDICION_COMPROBANTE',
						ArqueoCajaHistorial.campo_o_seccion_afectada.in_({
							'pos_tarjetas', 'yape', 'plin', 'efectivo',
						}),
					),
				),
				Rol.nombre_rol == 'admin_general',
			).order_by(ArqueoCajaHistorial.fecha_hora.desc()).first()
		if latest_admin_edit:
			edit_log, edit_user = latest_admin_edit
			latest_admin_edit = {
				'usuario': edit_user.nombre_completo or edit_user.username or edit_user.id_usuario,
				'fecha_hora': _format_peru_datetime(edit_log.fecha_hora, include_seconds=True),
			}
		closing_log = None
		if cierre:
			closing_log = ArqueoCajaHistorial.query.filter_by(
				id_arqueo=cierre.id_arqueo,
				campo_o_seccion_afectada='cierre',
				tipo_evento='ETAPA_CONFIRMADA',
			).order_by(ArqueoCajaHistorial.fecha_hora.desc()).first()
		closer_id = (cierre.cerrado_por if cierre else None) or (closing_log.usuario_id if closing_log else None)
		closer = db.session.get(Usuario, closer_id) if closer_id else None
		close_at = (cierre.cerrado_en if cierre else None) or (closing_log.fecha_hora if closing_log else None)
		close_at = _format_peru_datetime(close_at, include_seconds=True) or 'No registrado'
		draft_fields = []
		if cierre:
			draft_fields = [row[0] for row in db.session.query(ArqueoCajaHistorial.campo_o_seccion_afectada).filter(
				ArqueoCajaHistorial.id_arqueo == cierre.id_arqueo,
				ArqueoCajaHistorial.tipo_evento == 'AUTOGUARDADO_5MIN',
			).distinct().all() if row[0] not in locked_fields]
		detail_confirmations = _arqueo_detail_confirmations(cierre, is_historical)
		detail_readiness = _arqueo_detail_readiness(cierre, is_historical)
		initial_receipt_items = ArqueoComprobante.query.filter_by(
			id_arqueo=cierre.id_arqueo, fecha_operacion=selected_date,
		).order_by(ArqueoComprobante.id_comprobante.desc()).all() if cierre else []
		receipt_edit_metadata = _comprobante_edit_metadata(initial_receipt_items)

		sedes_disponibles = []
		turnos_disponibles = []
		target_sede = Sede.query.get(target_sede_id)
		target_turno = Turno.query.get(target_turno_id)
		can_switch_site = is_admin_general or can_change_site(current_user)
		can_switch_shift = is_admin_general or can_change_shift(current_user)
		if can_switch_site:
			sedes_disponibles = [site for site in Sede.query.order_by(Sede.nombre_sede).all()
				if is_admin_general or not is_warehouse(site)]
		if can_switch_shift:
			turnos_disponibles = canonical_shifts()

		return render_template(
			'dashboard/arqueo_caja.html',
			allowed_views=_allowed_views(current_user),
			cierre=cierre,
			gastos_actuales=gastos_actuales,
			efectivo=efectivo,
			resumen=resumen,
			historial_cierres=historial_cierres,
			historial_auditoria=historial_auditoria_view,
			target_sede_id=target_sede_id,
			target_turno_id=target_turno_id,
			selected_date=selected_date,
			target_sede_nombre=target_sede.nombre_sede if target_sede else f'Sede {target_sede_id}',
			target_turno_nombre=target_turno.nombre_turno if target_turno else target_turno_id,
			cash_closer_name=(closer.nombre_completo or closer.username) if closer else 'No registrado',
			cash_close_timestamp=close_at,
			opening_confirmed_at=_format_peru_datetime(
				cierre.apertura_confirmada_en, include_seconds=True,
			) if cierre else '',
			opening_blocker=opening_blocker,
			latest_admin_edit=latest_admin_edit,
			sedes_disponibles=sedes_disponibles,
			turnos_disponibles=turnos_disponibles,
			is_admin_general=is_admin_general,
			is_historical=is_historical,
			readonly=readonly, history_record_id=history.id_arqueo if history else None,
			can_switch_site=can_switch_site, can_switch_shift=can_switch_shift,
			can_complete_shared_closure=can_complete_shared_closure,
			active_stage=active_stage,
			selected_stage=selected_stage,
			etapa_edicion=cierre.etapa_edicion if cierre else None,
			can_edit_selected_stage=can_edit_selected_stage,
			stage_confirmed=[False] + [_arqueo_stage_confirmed(cierre, stage, is_historical) for stage in range(1, 5)],
			locked_fields=locked_fields,
			draft_fields=draft_fields,
			audit_enabled=audit_enabled,
			apertura_confirmada=apertura_confirmada,
			egresos_detallados_confirmados=detail_confirmations['egresos'],
			ingresos_detallados_confirmados=detail_confirmations['ingresos'],
			egresos_detallados_listos=detail_readiness['egresos']['ready'],
			ingresos_detallados_listos=detail_readiness['ingresos']['ready'],
			ingresos_comprobantes=ingresos_comprobantes,
			propinas=propinas,
			initial_receipts=[
				_comprobante_payload(item, receipt_edit_metadata.get(item.id_comprobante))
				for item in initial_receipt_items
			] if cierre else [],
			diferencia_comprobantes_pos=diferencia_comprobantes_pos,
			receipt_comparison_json={
				'total_comprobantes_ingreso': ingresos_comprobantes,
				'venta_pos': venta_sistema,
				'diferencia': diferencia_comprobantes_pos,
			},
				can_insert=can_insert,
				can_update=can_update,
				# Monto base esperado en caja por sede (solo admin_general lo configura)
			expected_base=(target_sede.monto_inicial_base_esperado if target_sede else 0.0),
			loop_month=selected_date.strftime('%Y-%m') if is_admin_general else '',
		)

	@app.route('/arqueo/dashboard', methods=['GET'])
	@login_required
	def arqueo_dashboard():
		if not current_user.can_view('arqueo'):
			return _forbidden_redirect()

		selected_date = _get_selected_app_date()
		is_admin_general = current_user.rol_nombre == 'admin_general'

		rows_query = db.session.query(ArqueoCaja, Sede, Turno).outerjoin(
			Sede, Sede.id_sede == ArqueoCaja.id_sede
		).outerjoin(
			Turno, Turno.id_turno == ArqueoCaja.id_turno
		).filter(
			ArqueoCaja.fecha == selected_date
		)
		if not is_admin_general:
			rows_query = rows_query.filter(
				ArqueoCaja.id_usuario == current_user.id_usuario,
			)
		rows = rows_query.order_by(ArqueoCaja.id_arqueo.desc()).all()

		rows_stats = []
		for arqueo, sede, turno in rows:
			monto_inicial = _safe_float(arqueo.monto_inicial, 0.0)
			venta_sistema = _safe_float(arqueo.venta_sistema, 0.0)
			subtotal = _safe_float(arqueo.monto_final, 0.0)
			total_ingresos = (
				_safe_float(arqueo.pos_tarjetas, 0.0)
				+ _safe_float(arqueo.yape, 0.0)
				+ _safe_float(arqueo.plin, 0.0)
				+ _safe_float(arqueo.efectivo, 0.0)
			)
			try:
				gastos_totales = sum(_safe_float(item.get('monto'), 0.0) for item in json.loads(arqueo.gastos_json or '[]'))
			except (TypeError, ValueError):
				gastos_totales = 0.0
			gastos_totales += _detailed_expenses_total(arqueo.id_arqueo)
			diferencia = (subtotal - monto_inicial) - venta_sistema
			estado = 'Cuadre exacto'
			if diferencia > 0:
				estado = 'Sobrante'
			elif diferencia < 0:
				estado = 'Faltante'
			rows_stats.append({
				'arqueo': arqueo,
				'sede': sede,
				'turno': turno,
				'total_ingresos': total_ingresos,
				'gastos_totales': gastos_totales,
				'subtotal': subtotal,
				'diferencia': diferencia,
				'estado': estado,
			})

		summary = {
			'cierres': len(rows_stats),
			'total_venta_sistema': sum(_safe_float(item['arqueo'].venta_sistema, 0.0) for item in rows_stats),
			'total_ingresos': sum(item['total_ingresos'] for item in rows_stats),
			'total_diferencia': sum(item['diferencia'] for item in rows_stats),
			'sobrantes': sum(1 for item in rows_stats if item['diferencia'] > 0),
			'faltantes': sum(1 for item in rows_stats if item['diferencia'] < 0),
			'cuadrados': sum(1 for item in rows_stats if item['diferencia'] == 0),
		}

		comparacion = None
		if is_admin_general:
			if len(rows_stats) >= 2:
				reference = rows_stats[0]
				target = rows_stats[1]
				comparacion = {
					'reference': reference,
					'target': target,
					'gap_diferencia': reference['diferencia'] - target['diferencia'],
					'gap_venta_sistema': _safe_float(reference['arqueo'].venta_sistema, 0.0) - _safe_float(target['arqueo'].venta_sistema, 0.0),
				}

		sede_rollup = {}
		sede_turno_rollup = {}
		for item in rows_stats:
			sede_label = item['sede'].nombre_sede if item['sede'] else f"Sede {item['arqueo'].id_sede}"
			turno_label = item['turno'].nombre_turno if item['turno'] else str(item['arqueo'].id_turno)
			key_sede_turno = f"{sede_label} - {turno_label}"
			if sede_label not in sede_rollup:
				sede_rollup[sede_label] = {
					'venta': 0.0,
					'ingresos': 0.0,
					'pos': 0.0,
					'digital': 0.0,
					'efectivo': 0.0,
					'diferencia': 0.0,
				}
			if key_sede_turno not in sede_turno_rollup:
				sede_turno_rollup[key_sede_turno] = {
					'venta': 0.0,
					'ingresos': 0.0,
					'pos': 0.0,
					'digital': 0.0,
					'efectivo': 0.0,
					'diferencia': 0.0,
				}
			sede_rollup[sede_label]['venta'] += _safe_float(item['arqueo'].venta_sistema, 0.0)
			sede_rollup[sede_label]['ingresos'] += _safe_float(item['total_ingresos'], 0.0)
			sede_rollup[sede_label]['pos'] += _safe_float(item['arqueo'].pos_tarjetas, 0.0)
			sede_rollup[sede_label]['digital'] += _safe_float(item['arqueo'].yape, 0.0) + _safe_float(item['arqueo'].plin, 0.0)
			sede_rollup[sede_label]['efectivo'] += _safe_float(item['arqueo'].efectivo, 0.0)
			sede_rollup[sede_label]['diferencia'] += _safe_float(item['diferencia'], 0.0)

			sede_turno_rollup[key_sede_turno]['venta'] += _safe_float(item['arqueo'].venta_sistema, 0.0)
			sede_turno_rollup[key_sede_turno]['ingresos'] += _safe_float(item['total_ingresos'], 0.0)
			sede_turno_rollup[key_sede_turno]['pos'] += _safe_float(item['arqueo'].pos_tarjetas, 0.0)
			sede_turno_rollup[key_sede_turno]['digital'] += _safe_float(item['arqueo'].yape, 0.0) + _safe_float(item['arqueo'].plin, 0.0)
			sede_turno_rollup[key_sede_turno]['efectivo'] += _safe_float(item['arqueo'].efectivo, 0.0)
			sede_turno_rollup[key_sede_turno]['diferencia'] += _safe_float(item['diferencia'], 0.0)

		bar_labels = sorted(sede_turno_rollup.keys())
		chart_bar = {
			'labels': bar_labels,
			'venta_sistema': [round(sede_turno_rollup[label]['venta'], 2) for label in bar_labels],
			'recaudacion_real': [round(sede_turno_rollup[label]['ingresos'], 2) for label in bar_labels],
		}

		total_pos = sum(item['pos'] for item in sede_rollup.values())
		total_digital = sum(item['digital'] for item in sede_rollup.values())
		total_efectivo = sum(item['efectivo'] for item in sede_rollup.values())
		chart_pie = {
			'labels': ['Tarjeta', 'Yape/Plin', 'Efectivo'],
			'values': [round(total_pos, 2), round(total_digital, 2), round(total_efectivo, 2)],
		}

		trend_start = selected_date - timedelta(days=6)
		trend_labels = [
			(trend_start + timedelta(days=i)).strftime('%d/%m')
			for i in range(7)
		]
		trend_lookup = [
			(trend_start + timedelta(days=i)).strftime('%Y-%m-%d')
			for i in range(7)
		]

		trend_query = db.session.query(ArqueoCaja, Sede).outerjoin(
			Sede, Sede.id_sede == ArqueoCaja.id_sede
		).filter(
			ArqueoCaja.fecha >= trend_start,
			ArqueoCaja.fecha <= selected_date,
		)
		if not is_admin_general:
			trend_query = trend_query.filter(
				ArqueoCaja.id_usuario == current_user.id_usuario,
			)
		trend_rows = trend_query.all()

		trend_sede_data = defaultdict(lambda: defaultdict(float))
		for arqueo, sede in trend_rows:
			fecha_key = arqueo.fecha.strftime('%Y-%m-%d') if arqueo.fecha else ''
			sede_label = sede.nombre_sede if sede else f"Sede {arqueo.id_sede}"
			total_ing = (
				_safe_float(arqueo.pos_tarjetas, 0.0)
				+ _safe_float(arqueo.yape, 0.0)
				+ _safe_float(arqueo.plin, 0.0)
				+ _safe_float(arqueo.efectivo, 0.0)
			)
			try:
				gastos = sum(_safe_float(item.get('monto'), 0.0) for item in json.loads(arqueo.gastos_json or '[]'))
			except (TypeError, ValueError):
				gastos = 0.0
			trend_sede_data[sede_label][fecha_key] += gastos

		palette = ['#E6C682', '#4A4A4A', '#2D2D2D', '#B98E38', '#7A7A7A']
		chart_trend = {
			'labels': trend_labels,
			'datasets': [],
		}
		for idx, sede_label in enumerate(sorted(trend_sede_data.keys())):
			chart_trend['datasets'].append({
				'label': sede_label,
				'data': [round(trend_sede_data[sede_label].get(day_key, 0.0), 2) for day_key in trend_lookup],
				'borderColor': palette[idx % len(palette)],
				'backgroundColor': palette[idx % len(palette)],
				'tension': 0.25,
				'fill': False,
			})

		benchmark_labels = bar_labels
		benchmark_values = []
		for label in benchmark_labels:
			venta = sede_turno_rollup[label]['venta']
			diferencia = sede_turno_rollup[label]['diferencia']
			operativo = venta + diferencia
			indice = (operativo / venta * 100.0) if venta > 0 else 0.0
			benchmark_values.append(round(indice, 2))
		chart_benchmark = {
			'labels': benchmark_labels,
			'values': benchmark_values,
		}

		comparacion_turnos = []
		sede_items = defaultdict(list)
		for item in rows_stats:
			sede_label = item['sede'].nombre_sede if item['sede'] else f"Sede {item['arqueo'].id_sede}"
			sede_items[sede_label].append(item)

		for sede_label, items in sorted(sede_items.items(), key=lambda entry: entry[0]):
			if len(items) < 2:
				continue
			ordered = sorted(items, key=lambda row: ((row['turno'].nombre_turno if row['turno'] else ''), row['arqueo'].id_turno or ''))
			reference = ordered[0]
			target = ordered[1]
			comparacion_turnos.append({
				'sede': sede_label,
				'reference_turno': reference['turno'].nombre_turno if reference['turno'] else str(reference['arqueo'].id_turno),
				'target_turno': target['turno'].nombre_turno if target['turno'] else str(target['arqueo'].id_turno),
				'reference_diferencia': reference['diferencia'],
				'target_diferencia': target['diferencia'],
				'gap_diferencia': reference['diferencia'] - target['diferencia'],
				'reference_venta': _safe_float(reference['arqueo'].venta_sistema, 0.0),
				'target_venta': _safe_float(target['arqueo'].venta_sistema, 0.0),
				'gap_venta': _safe_float(reference['arqueo'].venta_sistema, 0.0) - _safe_float(target['arqueo'].venta_sistema, 0.0),
			})

		week_start = selected_date - timedelta(days=selected_date.weekday())
		month_start = selected_date.replace(day=1)

		period_query = ArqueoCaja.query.filter(ArqueoCaja.fecha >= month_start, ArqueoCaja.fecha <= selected_date)
		if not is_admin_general:
			period_query = period_query.filter(
				ArqueoCaja.id_usuario == current_user.id_usuario,
			)
		period_rows = period_query.all()

		week_ganancia = 0.0
		week_gastos = 0.0
		month_ganancia = 0.0
		month_gastos = 0.0

		for arqueo in period_rows:
			total_ingresos_item = (
				_safe_float(arqueo.pos_tarjetas, 0.0)
				+ _safe_float(arqueo.yape, 0.0)
				+ _safe_float(arqueo.plin, 0.0)
				+ _safe_float(arqueo.efectivo, 0.0)
			)
			try:
				gastos_item = sum(_safe_float(item.get('monto'), 0.0) for item in json.loads(arqueo.gastos_json or '[]'))
			except (TypeError, ValueError):
				gastos_item = 0.0
			ganancia_item = _safe_float(arqueo.monto_final, 0.0) - _safe_float(arqueo.monto_inicial, 0.0)

			if arqueo.fecha and arqueo.fecha >= week_start:
				week_ganancia += ganancia_item
				week_gastos += gastos_item

			month_ganancia += ganancia_item
			month_gastos += gastos_item

		chart_ganancia_gastos = {
			'labels': ['Semana actual', 'Mes actual'],
			'ganancia': [round(week_ganancia, 2), round(month_ganancia, 2)],
			'gastos': [round(week_gastos, 2), round(month_gastos, 2)],
		}

		return render_template(
			'dashboard/arqueo_dashboard.html',
			allowed_views=_allowed_views(current_user),
			selected_date=selected_date,
			is_admin_general=is_admin_general,
			rows_stats=rows_stats,
			summary=summary,
			comparacion=comparacion,
			chart_bar=chart_bar,
			chart_pie=chart_pie,
			chart_trend=chart_trend,
			chart_benchmark=chart_benchmark,
			chart_ganancia_gastos=chart_ganancia_gastos,
			comparacion_turnos=comparacion_turnos,
			sedes_disponibles=Sede.query.order_by(Sede.nombre_sede.asc()).all() if is_admin_general else [],
			turnos_disponibles=canonical_shifts() if is_admin_general else [],
		)

	@app.route('/arqueo/dashboard/data', methods=['GET'])
	@login_required
	def arqueo_dashboard_data():
		if not current_user.can_view('arqueo'):
			return jsonify({'error': 'forbidden'}), 403
		date_start, date_end = _arqueo_period_params(request.args, current_user)
		sede_ids = [int(value) for value in request.args.getlist('sede') if value.isdigit()] if current_user.rol_nombre == 'admin_general' else None
		turno_ids = (
			[value.strip() for value in request.args.getlist('turno') if value.strip()]
			if current_user.rol_nombre == 'admin_general'
			else None
		)
		rows = _arqueo_report_rows(date_start, date_end, current_user, sede_ids, turno_ids)
		items = []
		for arqueo, sede, turno, usuario in rows:
			try: gastos = json.loads(arqueo.gastos_json or '[]')
			except (TypeError, ValueError): gastos = []
			total_ingresos, gastos_total, subtotal, operativo, diferencia = _report_metrics(arqueo, gastos)
			items.append({'fecha': arqueo.fecha.isoformat(), 'sede': sede.nombre_sede if sede else str(arqueo.id_sede), 'turno': turno.nombre_turno if turno else arqueo.id_turno, 'ingresos': total_ingresos, 'gastos': gastos_total, 'subtotal': subtotal, 'venta_sistema': _safe_float(arqueo.venta_sistema), 'diferencia': diferencia, 'efectivo_entregado': _safe_float(arqueo.efectivo_entregado), 'efectivo_dejado': _safe_float(arqueo.efectivo_dejado_caja_real)})
		return jsonify({'date_start': date_start.isoformat(), 'date_end': date_end.isoformat(), 'items': items, 'role': current_user.rol_nombre})

	def _arqueo_period_params(args, user):
		today = _get_selected_app_date()
		period = (args.get('period') or 'month').strip()
		start_raw = (args.get('date_start') or '').strip()
		end_raw = (args.get('date_end') or '').strip()
		try:
			date_start = datetime.strptime(start_raw, '%Y-%m-%d').date() if start_raw else None
			date_end = datetime.strptime(end_raw, '%Y-%m-%d').date() if end_raw else None
		except ValueError:
			date_start = date_end = None
		if period == 'day':
			selected_day = date_start or today
			return selected_day, selected_day
		if period == 'custom':
			if not date_start or not date_end or date_end < date_start:
				abort(400, description='Selecciona un rango de fechas válido.')
			return date_start, date_end
		if period == 'week':
			date_start = today - timedelta(days=today.weekday())
			return date_start, date_start + timedelta(days=6)
		if period == 'last_month':
			first = today.replace(day=1)
			date_end = first - timedelta(days=1)
			return date_end.replace(day=1), date_end
		date_start = today.replace(day=1)
		return date_start, today


	def _arqueo_report_rows(date_start, date_end, user, sede_ids=None, turno_ids=None):
		query = db.session.query(ArqueoCaja, Sede, Turno, Usuario).outerjoin(
			Sede, Sede.id_sede == ArqueoCaja.id_sede
		).outerjoin(Turno, Turno.id_turno == ArqueoCaja.id_turno).outerjoin(
			Usuario, Usuario.id_usuario == ArqueoCaja.id_usuario
		).filter(ArqueoCaja.fecha >= date_start, ArqueoCaja.fecha <= date_end)
		if user.rol_nombre != 'admin_general':
			query = query.filter(ArqueoCaja.id_sede == user.id_sede, ArqueoCaja.id_turno == user.id_turno)
		else:
			if sede_ids:
				query = query.filter(ArqueoCaja.id_sede.in_(sede_ids))
			if turno_ids:
				query = query.filter(ArqueoCaja.id_turno.in_(turno_ids))
		return query.order_by(ArqueoCaja.fecha.asc(), ArqueoCaja.id_arqueo.asc()).all()


	def _report_metrics(arqueo, gastos):
		total_ingresos = sum(_safe_float(getattr(arqueo, field), 0.0) for field in ('pos_tarjetas', 'yape', 'plin', 'efectivo'))
		gastos_total = sum(_safe_float(item.get('monto'), 0.0) for item in gastos) + _detailed_expenses_total(arqueo.id_arqueo)
		subtotal = total_ingresos + gastos_total - resumen_propinas(arqueo.id_arqueo)['pendiente']
		operativo = subtotal - _safe_float(arqueo.monto_inicial, 0.0)
		diferencia = operativo - _safe_float(arqueo.venta_sistema, 0.0)
		return total_ingresos, gastos_total, subtotal, operativo, diferencia


	def _cash_delivery_metrics(arqueo, sede):
		efectivo = _safe_float(arqueo.efectivo, 0.0)
		efectivo_entregado_real = _safe_float(arqueo.efectivo_entregado, 0.0)
		efectivo_base = _safe_float(sede.monto_inicial_base_esperado if sede else 0.0, 0.0)
		return (
			max(0.0, efectivo - efectivo_base),
			efectivo_entregado_real,
			max(0.0, efectivo - efectivo_entregado_real),
			_safe_float(arqueo.efectivo_dejado_caja_real, 0.0),
		)


	@app.route('/arqueo/export_report', methods=['GET'])
	@login_required
	def arqueo_export_report():
		if not current_user.can_view('arqueo'):
			return _forbidden_redirect()
		date_start, date_end = _arqueo_period_params(request.args, current_user)
		sede_ids = [int(value) for value in request.args.getlist('sede') if value.isdigit()] if current_user.rol_nombre == 'admin_general' else None
		turno_ids = request.args.getlist('turno') if current_user.rol_nombre == 'admin_general' else None
		rows = _arqueo_report_rows(date_start, date_end, current_user, sede_ids, turno_ids)
		if request.args.get('tipo') == 'comprobantes':
			wb = Workbook()
			ws_index = wb.active
			ws_index.title = 'Resumen mensual'
			ws_index.append(['Mes', 'Comprobantes', 'Detalle de Egresos', 'Resumen de Arqueos'])
			money_fmt = '"S/" #,##0.00'
			receipt_headers = [
				'N°', 'Fecha', 'Tipo de Comprobante', 'Serie-Correlativo', 'Valor del Comprobante (S/)',
				'METODO DE PAGO', 'N° de Operación', 'Cajero', 'Foto del Comprobante',
			]
			expense_headers = [
				'Fecha', 'Concepto', 'Proveedor', 'RUC/DNI', 'Destino/Área', 'Medio de Pago',
				'N° Operación', 'Importe S/', 'Cajero', 'Foto del Comprobante',
			]
			closure_headers = [
				'Fecha', 'Sede', 'Turno', 'Cajero', 'Tarjeta', 'Yape', 'Plin', 'Efectivo',
				'Total efectivo contado', 'Venta del Sistema', 'Efectivo a entregar (recomendado)',
				'Efectivo entregado (real)', 'Efectivo en caja (recomendado)',
				'Efectivo en caja (real)',
			]

			comprobante_query = db.session.query(
				ArqueoComprobante, ArqueoCaja, Sede, Usuario
			).join(
				ArqueoCaja, ArqueoCaja.id_arqueo == ArqueoComprobante.id_arqueo
			).outerjoin(
				Sede, Sede.id_sede == ArqueoCaja.id_sede
			).outerjoin(
				Usuario, Usuario.id_usuario == ArqueoComprobante.id_usuario
			).filter(
				ArqueoComprobante.fecha_operacion >= date_start,
				ArqueoComprobante.fecha_operacion <= date_end,
			)
			if current_user.rol_nombre != 'admin_general':
				comprobante_query = comprobante_query.filter(
					ArqueoCaja.id_usuario == current_user.id_usuario,
				)
			else:
				if sede_ids:
					comprobante_query = comprobante_query.filter(ArqueoCaja.id_sede.in_(sede_ids))
				if turno_ids:
					comprobante_query = comprobante_query.filter(ArqueoCaja.id_turno.in_(turno_ids))
			comprobante_rows = comprobante_query.order_by(
				ArqueoComprobante.fecha_operacion.asc(),
				ArqueoComprobante.id_comprobante.asc(),
			).all()

			payment_labels = {
				'pos': 'TARJETA',
				'efectivo': 'EFECTIVO',
				'yape': 'YAPE',
				'plin': 'PLIN',
				'transferencia': 'TRANSFERENCIA',
			}
			receipt_rows_by_month = defaultdict(list)
			expense_rows_by_month = defaultdict(list)
			closure_rows_by_month = defaultdict(list)

			drive_route_prefix = url_for('drive_file_view', file_id='__receipt_id__').rsplit('/', 1)[0] + '/'

			def receipt_download_url(stored_url):
				if not stored_url:
					return ''
				parsed_url = urlsplit(stored_url)
				if parsed_url.path.startswith(drive_route_prefix):
					file_id = parsed_url.path[len(drive_route_prefix):]
					if file_id and '/' not in file_id:
						download_url = url_for(
							'drive_file_view',
							file_id=file_id,
							descargar='1',
							_external=True,
						)
						forwarded_proto = request.headers.get('X-Forwarded-Proto', '').split(',', 1)[0].strip().lower()
						if forwarded_proto in ('http', 'https'):
							current_scheme = urlsplit(download_url).scheme
							if current_scheme != forwarded_proto:
								download_url = download_url.replace(
									current_scheme + '://',
									forwarded_proto + '://',
									1,
								)
						return download_url
				return stored_url

			for comprobante, arqueo, sede, usuario in comprobante_rows:
				cashier = ((usuario.nombre_completo or usuario.username) if usuario else (arqueo.id_usuario or '')).upper()
				payment_label = payment_labels.get(comprobante.medio_pago, (comprobante.medio_pago or '').upper())
				month = comprobante.fecha_operacion.strftime('%Y-%m')
				photo_url = receipt_download_url(comprobante.comprobante_url)
				if comprobante.tipo_movimiento == 'ingreso':
					receipt_number = len(receipt_rows_by_month[month]) + 1
					receipt_rows_by_month[month].append((
						comprobante.fecha_operacion,
						comprobante.id_comprobante,
						[
							receipt_number,
							comprobante.fecha_operacion,
							(
								('ANULADO - ' if comprobante.estado != 'activo' else '')
								+ (comprobante.tipo_comprobante or '').upper()
							),
							comprobante.serie_correlativo or '',
							float(comprobante.importe or 0),
							payment_label,
							comprobante.numero_operacion or '',
							cashier,
							'Descargar foto' if photo_url else '',
						],
						photo_url,
					))
				elif comprobante.tipo_movimiento == 'egreso':
					line_description = '\n'.join(
						'{}{} - S/ {:.2f}'.format(
							line.concepto,
							' ({})'.format(line.cantidad_medida) if line.cantidad_medida else '',
							float(line.importe or 0),
						)
						for line in comprobante.lineas
					)
					expense_rows_by_month[month].append((
						comprobante.fecha_operacion,
						comprobante.id_comprobante,
						[
							comprobante.fecha_operacion,
							('ANULADO - ' if comprobante.estado != 'activo' else '')
							+ (line_description or comprobante.concepto or ''),
							comprobante.proveedor_nombre or '',
							comprobante.proveedor_doc or '',
							comprobante.destino_nombre or '',
							payment_label,
							comprobante.numero_operacion or '',
							float(comprobante.importe or 0),
							cashier,
							'Descargar foto' if photo_url else '',
						],
						photo_url,
					))

			for arqueo, sede, turno, usuario in rows:
				cashier = ((usuario.nombre_completo or usuario.username) if usuario else (arqueo.id_usuario or '')).upper()
				efectivo_entregado_recomendado, efectivo_entregado_real, efectivo_dejado_recomendado, efectivo_dejado_real = _cash_delivery_metrics(arqueo, sede)
				month = arqueo.fecha.strftime('%Y-%m')
				for index, legacy_expense in enumerate(_safe_json_list(arqueo.gastos_json), 1):
					expense_rows_by_month[month].append((
						arqueo.fecha,
						arqueo.id_arqueo * 1000 + index,
						[
							arqueo.fecha,
							legacy_expense.get('nombre') or legacy_expense.get('tipo') or 'Gasto histórico',
							'',
							'',
							legacy_expense.get('tipo') or '',
							'',
							'',
							_safe_float(legacy_expense.get('monto')),
							cashier,
							'',
						],
						'',
					))
				closure_rows_by_month[month].append((
					arqueo.fecha,
					arqueo.id_arqueo,
					[
						arqueo.fecha,
						sede.nombre_sede if sede else '',
						turno.nombre_turno if turno else (arqueo.id_turno or ''),
						cashier,
						_safe_float(arqueo.pos_tarjetas),
						_safe_float(arqueo.yape),
						_safe_float(arqueo.plin),
						_safe_float(arqueo.efectivo),
						sum(_safe_float(getattr(arqueo, field), 0.0) for field in ('pos_tarjetas', 'yape', 'plin', 'efectivo')),
						_safe_float(arqueo.venta_sistema),
						efectivo_entregado_recomendado,
						efectivo_entregado_real,
						efectivo_dejado_recomendado,
						efectivo_dejado_real,
					],
					'',
				))

			def add_month_sheet(title, headers, entries, date_column, money_columns, photo_column=None):
				sheet = wb.create_sheet(title)
				sheet.sheet_view.showGridLines = False
				sheet.append(headers)
				for _, _, values, photo_url in sorted(entries, key=lambda entry: (entry[0], entry[1])):
					sheet.append(values)
					row_number = sheet.max_row
					sheet.cell(row_number, date_column).number_format = 'DD/MM/YYYY'
					for column in money_columns:
						sheet.cell(row_number, column).number_format = money_fmt
					if photo_column and photo_url:
						photo_cell = sheet.cell(row_number, photo_column)
						photo_cell.hyperlink = photo_url
						photo_cell.style = 'Hyperlink'
				return sheet

			monthly_keys = sorted(
				set(receipt_rows_by_month) | set(expense_rows_by_month) | set(closure_rows_by_month)
			)
			if not monthly_keys:
				ws_index.append(['Sin registros en el período', 0, 0, 0])
			for month in monthly_keys:
				receipt_sheet = f'Comprobantes {month}' if receipt_rows_by_month[month] else ''
				expense_sheet = f'Egresos {month}' if expense_rows_by_month[month] else ''
				closure_sheet = f'Arqueos {month}' if closure_rows_by_month[month] else ''
				ws_index.append([
					month,
					len(receipt_rows_by_month[month]),
					len(expense_rows_by_month[month]),
					len(closure_rows_by_month[month]),
				])
				index_row = ws_index.max_row
				for column, title in ((2, receipt_sheet), (3, expense_sheet), (4, closure_sheet)):
					if title:
						cell = ws_index.cell(index_row, column)
						cell.hyperlink = f"#'{title}'!A1"
						cell.style = 'Hyperlink'
				if receipt_sheet:
					add_month_sheet(
						receipt_sheet, receipt_headers, receipt_rows_by_month[month], 2, [5], 9,
					)
				if expense_sheet:
					expense_ws = add_month_sheet(
						expense_sheet, expense_headers, expense_rows_by_month[month], 1, [8], 10,
					)
					for cell in expense_ws['B']:
						cell.alignment = Alignment(vertical='top', wrap_text=True)
					expense_ws.column_dimensions['B'].width = 38
				if closure_sheet:
					add_month_sheet(
						closure_sheet, closure_headers, closure_rows_by_month[month], 1, list(range(5, 15)),
					)

			dark_fill = PatternFill('solid', fgColor='263238')
			for sheet in wb.worksheets:
				sheet.sheet_view.showGridLines = False
				sheet.freeze_panes = 'A2'
				for cell in sheet[1]:
					cell.font = Font(bold=True, color='FFFFFF')
					cell.fill = dark_fill
					cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
					sheet.column_dimensions[cell.column_letter].width = max(14, min(34, len(str(cell.value)) + 3))
				sheet.auto_filter.ref = f'A1:{sheet.cell(max(sheet.max_row, 1), sheet.max_column).coordinate}'
			buffer = BytesIO()
			wb.save(buffer)
			buffer.seek(0)
			return send_file(
				buffer,
				as_attachment=True,
				download_name=f'registro_comprobantes_{date_start}_{date_end}.xlsx',
				mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
			)

		wb = Workbook()
		ws_summary = wb.active
		ws_summary.title = 'Resumen Ejecutivo'
		ws_detail = wb.create_sheet('Arqueos Detalle')
		ws_expenses = wb.create_sheet('Gastos')
		ws_channels = wb.create_sheet('Ingresos por Canal')
		ws_audit = wb.create_sheet('Auditoria')
		ws_tips = wb.create_sheet('Propinas')
		ws_tips.append(['ID Propina', 'ID Arqueo', 'Fecha', 'Sede', 'Turno', 'Tipo', 'Monto',
			'Cobrada por', 'Mesero', 'Comprobante', 'Entregada en efectivo', 'Entregado por', 'Fecha de entrega'])
		for arqueo, sede, turno, usuario in rows:
			for tip in ArqueoPropina.query.filter_by(id_arqueo=arqueo.id_arqueo).order_by(ArqueoPropina.id_propina):
				ws_tips.append([tip.id_propina, arqueo.id_arqueo, arqueo.fecha,
					sede.nombre_sede if sede else '', turno.nombre_turno if turno else arqueo.id_turno,
					tip.tipo, float(tip.monto), tip.medio_pago, tip.mesero, tip.comprobante,
					'Sí' if tip.entregada else 'No (pendiente)', tip.entregado_por or '', tip.entregado_en])
		ws_tips.freeze_panes = 'A2'
		ws_week = wb.create_sheet('Comparativo Semanal')
		ws_month = wb.create_sheet('Comparativo Mensual')
		dark_fill = PatternFill('solid', fgColor='263238')
		money_fmt = '"S/" #,##0.00'
		for sheet in wb.worksheets:
			sheet.sheet_view.showGridLines = False

		prepared = []
		all_expenses = []
		for arqueo, sede, turno, usuario in rows:
			try:
				gastos = json.loads(arqueo.gastos_json or '[]')
			except (TypeError, ValueError):
				gastos = []
			metrics = _report_metrics(arqueo, gastos)
			prepared.append((arqueo, sede, turno, usuario, gastos, metrics))
			for index, item in enumerate(gastos, 1):
				all_expenses.append((f'{arqueo.id_arqueo}-{index}', arqueo, sede, turno, item, metrics[1]))

		values = [item[5] for item in prepared]
		total_ingresos = sum(item[0] for item in values)
		total_gastos = sum(item[1] for item in values)
		total_subtotal = sum(item[2] for item in values)
		total_operativo = sum(item[3] for item in values)
		total_venta = sum(_safe_float(item[0].venta_sistema, 0.0) for item in prepared)
		total_diferencia = sum(item[4] for item in values)
		cash_delivery_values = [_cash_delivery_metrics(item[0], item[1]) for item in prepared]
		total_entregado_recomendado = sum(item[0] for item in cash_delivery_values)
		total_entregado_real = sum(item[1] for item in cash_delivery_values)
		total_dejado_recomendado = sum(item[2] for item in cash_delivery_values)
		total_dejado_real = sum(item[3] for item in cash_delivery_values)
		ws_summary.append([f'Arqueo de Caja - Reporte Periodo {date_start} a {date_end}'])
		ws_summary.append([])
		for label, value in [
			('Total efectivo contado', total_ingresos),
			('Total Gastos', total_gastos),
			('Subtotal', total_subtotal),
			('Total Operativo', total_operativo),
			('Venta del Sistema total', total_venta),
			('Diferencia vs Sistema', total_diferencia),
			('Porcentaje de descuadre', total_diferencia / total_venta if total_venta else 0),
			('Efectivo a entregar (recomendado) total', total_entregado_recomendado),
			('Efectivo entregado (real) total', total_entregado_real),
			('Efectivo en caja (recomendado) total', total_dejado_recomendado),
			('Efectivo en caja (real) total', total_dejado_real),
			('Diferencia promedio efectivo dejado', sum(_safe_float(item[0].diferencia_efectivo_dejado, 0.0) for item in prepared) / len(prepared) if prepared else 0),
			('N de cierres', len(prepared)),
		]:
			ws_summary.append([label, value])
		ws_summary.column_dimensions['A'].width = 38
		ws_summary.column_dimensions['B'].width = 22
		ws_summary['A1'].font = Font(size=16, bold=True)
		for row in ws_summary.iter_rows(min_row=3, max_col=2):
			row[0].font = Font(bold=True)
			if isinstance(row[1].value, (int, float)):
				row[1].number_format = '0.00% ' if row[0].value == 'Porcentaje de descuadre' else money_fmt
		ws_summary.conditional_formatting.add('B8', CellIsRule(operator='greaterThan', formula=['0.02'], fill=PatternFill('solid', fgColor='FFC7CE')))

		detail_headers = [
			'ID Arqueo', 'Fecha', 'Sede', 'Turno', 'Monto de apertura', 'Venta del Sistema', 'Tarjeta',
			'Yape', 'Plin', 'Efectivo', 'Total efectivo contado', 'Gastos Totales', 'Subtotal',
			'Total Operativo', 'Efectivo a entregar (recomendado)', 'Efectivo entregado (real)',
			'Efectivo en caja (recomendado)', 'Efectivo en caja (real)',
			'Diferencia Efectivo Dejado', 'Diferencia vs Sistema', 'Observaciones',
			'Propinas total', 'Propinas entregadas', 'Propinas pendientes', 'Comprobantes netos', 'Efectivo neto',
		]
		ws_detail.append(detail_headers)
		for index, (arqueo, sede, turno, usuario, gastos, metrics) in enumerate(prepared, 2):
			total_ingresos_item, gastos_totales_item, subtotal_item, total_operativo_item, diferencia_item = metrics
			efectivo_entregado_recomendado, efectivo_entregado_real, efectivo_dejado_recomendado, efectivo_dejado_real = _cash_delivery_metrics(arqueo, sede)
			diferencia_efectivo_dejado = _safe_float(getattr(arqueo, 'diferencia_efectivo_dejado', 0.0), 0.0)
			ws_detail.append([
				arqueo.id_arqueo, arqueo.fecha, sede.nombre_sede if sede else '',
				turno.nombre_turno if turno else arqueo.id_turno, _safe_float(arqueo.monto_inicial),
				_safe_float(arqueo.venta_sistema), _safe_float(arqueo.pos_tarjetas),
				_safe_float(arqueo.yape), _safe_float(arqueo.plin), _safe_float(arqueo.efectivo),
				total_ingresos_item, gastos_totales_item, subtotal_item, total_operativo_item,
				efectivo_entregado_recomendado, efectivo_entregado_real, efectivo_dejado_recomendado,
				efectivo_dejado_real, diferencia_efectivo_dejado, diferencia_item,
				arqueo.observaciones or '',
				resumen_propinas(arqueo.id_arqueo)['total'],
				resumen_propinas(arqueo.id_arqueo)['entregada'],
				resumen_propinas(arqueo.id_arqueo)['pendiente'],
				_detailed_income_total(arqueo.id_arqueo) - resumen_propinas(arqueo.id_arqueo)['total'],
				_safe_float(arqueo.efectivo) - _safe_float(arqueo.monto_inicial),
			])
		ws_detail.freeze_panes = 'A2'
		ws_detail.auto_filter.ref = f'A1:U{max(ws_detail.max_row, 2)}'
		for column in range(5, 21):
			for cell in ws_detail.iter_cols(min_col=column, max_col=column, min_row=2):
				for value in cell: value.number_format = money_fmt

		ws_expenses.append(['ID Gasto', 'ID Arqueo', 'Fecha', 'Sede', 'Turno', 'Tipo Gasto', 'Nombre', 'Monto', '% del Total Gastos'])
		for expense_id, arqueo, sede, turno, item, total in all_expenses:
			ws_expenses.append([expense_id, arqueo.id_arqueo, arqueo.fecha, sede.nombre_sede if sede else '', turno.nombre_turno if turno else arqueo.id_turno, item.get('tipo', 'Otros'), item.get('nombre', ''), _safe_float(item.get('monto')), _safe_float(item.get('monto')) / total if total else 0])
		ws_expenses.freeze_panes = 'A2'
		ws_channels.append(['ID Arqueo', 'Fecha', 'Sede', 'Turno', 'Canal', 'Monto'])
		for arqueo, sede, turno, usuario, gastos, metrics in prepared:
			for channel in ('pos_tarjetas', 'yape', 'plin', 'efectivo'):
				ws_channels.append([arqueo.id_arqueo, arqueo.fecha, sede.nombre_sede if sede else '', turno.nombre_turno if turno else arqueo.id_turno, channel, _safe_float(getattr(arqueo, channel))])
		ws_audit.append(['ID Historial', 'Fecha Hora', 'Usuario', 'Tipo Evento', 'Campo/Sección', 'Valor Anterior', 'Valor Nuevo'])
		if prepared:
			audit_rows = ArqueoCajaHistorial.query.filter(ArqueoCajaHistorial.id_arqueo.in_([item[0].id_arqueo for item in prepared])).order_by(ArqueoCajaHistorial.fecha_hora.asc()).all()
			for log in audit_rows: ws_audit.append([log.id_historial, log.fecha_hora, log.usuario_id, log.tipo_evento, log.campo_o_seccion_afectada or log.accion, log.valor_anterior, log.valor_nuevo])

		for sheet in (ws_detail, ws_expenses, ws_channels, ws_audit, ws_tips):
			for cell in sheet[1]: cell.font = Font(bold=True, color='FFFFFF'); cell.fill = dark_fill
			for cell in sheet[1]: sheet.column_dimensions[cell.column_letter].width = max(14, min(34, len(str(cell.value)) + 3))
		ws_week.append([
			'Semana', 'Fecha Inicio', 'Fecha Fin', 'Total efectivo contado', 'Total Gastos',
			'Subtotal', 'Venta del Sistema', 'Diferencia', '% Descuadre',
			'Efectivo a entregar (recomendado)', 'Efectivo entregado (real)',
			'Efectivo en caja (recomendado)', 'Efectivo en caja (real)',
		])
		weekly = defaultdict(lambda: [0.0] * 9)
		for arqueo, sede, turno, usuario, gastos, metrics in prepared:
			key = arqueo.fecha.isocalendar().week
			cash_values = _cash_delivery_metrics(arqueo, sede)
			weekly[key][0] += metrics[0]; weekly[key][1] += metrics[1]; weekly[key][2] += metrics[2]; weekly[key][3] += _safe_float(arqueo.venta_sistema); weekly[key][4] += metrics[4]
			for index, value in enumerate(cash_values, 5):
				weekly[key][index] += value
		for week, values_week in sorted(weekly.items()):
			ws_week.append([
				week, '', '', *values_week[:4], values_week[4],
				values_week[4] / values_week[3] if values_week[3] else 0, *values_week[5:],
			])
		ws_month.append([
			'Mes', 'Total efectivo contado', 'Total Gastos', 'Subtotal', 'Venta del Sistema',
			'Diferencia', '% Descuadre', 'Efectivo a entregar (recomendado)',
			'Efectivo entregado (real)', 'Efectivo en caja (recomendado)',
			'Efectivo en caja (real)',
		])
		monthly = defaultdict(lambda: [0.0] * 9)
		for arqueo, sede, turno, usuario, gastos, metrics in prepared:
			key = arqueo.fecha.strftime('%Y-%m'); monthly[key][0] += metrics[0]; monthly[key][1] += metrics[1]; monthly[key][2] += metrics[2]; monthly[key][3] += _safe_float(arqueo.venta_sistema); monthly[key][4] += metrics[4]
			for index, value in enumerate(_cash_delivery_metrics(arqueo, sede), 5):
				monthly[key][index] += value
		for month, values_month in sorted(monthly.items()):
			ws_month.append([
				month, *values_month[:5],
				values_month[4] / values_month[3] if values_month[3] else 0,
				*values_month[5:],
			])
		for sheet in (ws_week, ws_month):
			for cell in sheet[1]: cell.font = Font(bold=True, color='FFFFFF'); cell.fill = dark_fill
			for row in sheet.iter_rows(min_row=2):
				for cell in row[3:]: cell.number_format = '0.00%' if cell.column == 9 or (sheet == ws_month and cell.column == 7) else money_fmt
		# Hoja de Gastos Operativos con detalle del cierre actual
		ws_operativos = wb.create_sheet('Gastos Operativos')
		ws_operativos.append(['Fecha y Hora', 'Categoria / Tipo de Gasto', 'Descripcion / Detalle', 'Monto'])
		operativos_total = 0.0
		for arqueo, sede, turno, usuario in rows:
			fecha_hora = (arq := arqueo.fecha).isoformat() if arqueo.fecha else ''
			for item in _safe_json_list(arqueo.gastos_json):
				monto = _safe_float(item.get('monto'), 0.0)
				operativos_total += monto
				ws_operativos.append([
					fecha_hora,
					item.get('tipo') or 'Otros',
					item.get('nombre') or 'Sin detalle',
					monto,
				])
		ws_operativos.append([])
		ws_operativos.append(['TOTAL GASTOS OPERATIVOS', '', '', operativos_total])
		for cell in ws_operativos[1]:
			cell.font = Font(bold=True, color='FFFFFF')
			cell.fill = dark_fill
		for row in ws_operativos.iter_rows(min_row=2, max_row=ws_operativos.max_row):
			for cell in row[3:4]:
				cell.number_format = money_fmt
		# Usar filtros normales en lugar de tablas estructuradas para mantener
		# compatibilidad con Excel y evitar reparaciones del libro descargado.
		for sheet in (ws_detail, ws_expenses, ws_channels, ws_audit, ws_tips, ws_week, ws_month, ws_operativos):
			if sheet.max_row >= 2 and sheet.max_column >= 1:
				sheet.auto_filter.ref = f'A1:{sheet.cell(sheet.max_row, sheet.max_column).coordinate}'
		buffer = BytesIO(); wb.save(buffer); buffer.seek(0)
		return send_file(buffer, as_attachment=True, download_name=f'reporte_arqueo_{date_start}_{date_end}.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/arqueo/export_month', methods=['GET'])
	@login_required
	def arqueo_export_month():
		# Exporta un Excel con todos los arqueos de un mes, separados por hoja por sede
		if current_user.rol_nombre != 'admin_general':
			return _forbidden_redirect()

		month_param = request.args.get('month', '').strip()
		if not month_param:
			month_param = _get_selected_app_date().strftime('%Y-%m')

		try:
			year_str, mon_str = month_param.split('-')
			year = int(year_str)
			month = int(mon_str)
		except Exception:
			flash('Formato de mes inválido. Use YYYY-MM.', 'error')
			return redirect(url_for('arqueo'))

		from calendar import monthrange
		first_day = datetime(year, month, 1).date()
		last_day = datetime(year, month, monthrange(year, month)[1]).date()

		rows = db.session.query(ArqueoCaja, Sede, Turno, Usuario).outerjoin(
			Sede, Sede.id_sede == ArqueoCaja.id_sede
		).outerjoin(
			Turno, Turno.id_turno == ArqueoCaja.id_turno
		).outerjoin(
			Usuario, Usuario.id_usuario == ArqueoCaja.id_usuario
		).filter(
			ArqueoCaja.fecha >= first_day,
			ArqueoCaja.fecha <= last_day,
		).order_by(Sede.nombre_sede.asc(), ArqueoCaja.fecha.asc()).all()

		# Agrupar por sede
		by_sede = defaultdict(list)
		for arqueo, sede, turno, usuario in rows:
			by_sede[sede.nombre_sede if sede else 'Sin Sede'].append((arqueo, sede, turno, usuario))

		wb = Workbook()
		# eliminar sheet por defecto
		default = wb.active
		wb.remove(default)

		for sede_name, items in by_sede.items():
			ws = wb.create_sheet(title=(sede_name[:31] or 'Sede'))
			headers = [
				'ID Arqueo', 'Sede', 'Turno', 'Fecha', 'Usuario (cierre)', 'Monto de apertura', 'Venta del Sistema', 'Monto final',
				'Tarjeta', 'Yape', 'Plin', 'Efectivo', 'Total efectivo contado',
				'Efectivo a entregar (recomendado)', 'Efectivo entregado (real)',
				'Efectivo en caja (recomendado)', 'Efectivo en caja (real)',
				'Diferencia Efectivo Dejado', 'Gastos (JSON)', 'Observaciones',
				'Propinas total', 'Propinas entregadas', 'Propinas pendientes', 'Venta Calculada', 'Comprobantes netos', 'Propinas detalle'
			]
			ws.append(headers)
			for arqueo, sede, turno, usuario in items:
				efectivo_entregado_recomendado, efectivo_entregado_real, efectivo_dejado_recomendado, efectivo_dejado_real = _cash_delivery_metrics(arqueo, sede)
				ws.append([
					arqueo.id_arqueo,
					sede.nombre_sede if sede else '',
					(turno.nombre_turno if turno else arqueo.id_turno),
					(arqueo.fecha.isoformat() if arqueo.fecha else ''),
					(usuario.username if usuario else arqueo.id_usuario),
					_safe_float(arqueo.monto_inicial, 0.0),
					_safe_float(arqueo.venta_sistema, 0.0),
					_safe_float(arqueo.monto_final, 0.0),
					_safe_float(arqueo.pos_tarjetas, 0.0),
					_safe_float(arqueo.yape, 0.0),
					_safe_float(arqueo.plin, 0.0),
					_safe_float(arqueo.efectivo, 0.0),
					sum(_safe_float(getattr(arqueo, field), 0.0) for field in ('pos_tarjetas', 'yape', 'plin', 'efectivo')),
					efectivo_entregado_recomendado,
					efectivo_entregado_real,
					efectivo_dejado_recomendado,
					efectivo_dejado_real,
					_safe_float(getattr(arqueo, 'diferencia_efectivo_dejado', 0.0), 0.0),
					(arqueo.gastos_json or ''),
					(arqueo.observaciones or ''),
					resumen_propinas(arqueo.id_arqueo)['total'],
					resumen_propinas(arqueo.id_arqueo)['entregada'],
					resumen_propinas(arqueo.id_arqueo)['pendiente'],
					_report_metrics(arqueo, _safe_json_list(arqueo.gastos_json))[3],
					_detailed_income_total(arqueo.id_arqueo) - resumen_propinas(arqueo.id_arqueo)['total'],
					json.dumps(resumen_propinas(arqueo.id_arqueo)['items'], ensure_ascii=False),
				])

		buffer = BytesIO()
		wb.save(buffer)
		buffer.seek(0)
		stamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
		filename = f'arqueos_{year:04d}_{month:02d}_{stamp}.xlsx'
		return send_file(buffer, as_attachment=True, download_name=filename, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

	@app.route('/admin/ajustes', methods=['GET', 'POST'])
	@login_required
	def ajustes():
		if not current_user.can_view('ajustes'):
			return _forbidden_redirect()

		if request.method == 'POST':
			if not current_user.can_write('ajustes', 'insert'):
				return _forbidden_redirect()

			tipo_form = request.form.get('tipo_form')
			if tipo_form == 'sede':
				nombre_sede = request.form.get('nombre_sede', '').strip()
				if not nombre_sede:
					flash('Nombre de sede requerido.', 'error')
					return redirect(url_for('ajustes'))
				db.session.add(Sede(nombre_sede=nombre_sede))
			elif tipo_form == 'update_sede':
				try:
					sede_id = int(request.form.get('id_sede', ''))
				except (TypeError, ValueError):
					flash('Sede invalida.', 'error')
					return redirect(url_for('ajustes'))
				nombre_sede = request.form.get('nombre_sede', '').strip()
				sede = Sede.query.get(sede_id)
				if not sede or not nombre_sede:
					flash('La sede y su nombre son obligatorios.', 'error')
					return redirect(url_for('ajustes'))
				sede.nombre_sede = nombre_sede
			elif tipo_form == 'delete_sede':
				try:
					sede_id = int(request.form.get('id_sede', ''))
				except (TypeError, ValueError):
					flash('Sede invalida.', 'error')
					return redirect(url_for('ajustes'))
				sede = Sede.query.get(sede_id)
				if not sede:
					flash('Sede no encontrada.', 'error')
					return redirect(url_for('ajustes'))
				in_use = any((
					Usuario.query.filter_by(id_sede=sede_id).first(),
					AreaSede.query.filter_by(id_sede=sede_id).first(),
					InventarioSede.query.filter_by(id_sede=sede_id).first(),
					ChecklistPedido.query.filter_by(id_sede=sede_id).first(),
					ArqueoCaja.query.filter_by(id_sede=sede_id).first(),
					RecordatorioCierre.query.filter_by(id_sede=sede_id).first(),
				))
				if in_use:
					flash('No se puede eliminar una sede con datos asociados. Puedes editar su nombre.', 'error')
					return redirect(url_for('ajustes'))
				db.session.delete(sede)
			elif tipo_form == 'recordatorio_cierre':
				try:
					id_sede = int(request.form.get('id_sede'))
				except (TypeError, ValueError):
					flash('Sede invalida.', 'error')
					return redirect(url_for('ajustes'))
				id_turno = request.form.get('id_turno', '').strip()
				hora_cierre = request.form.get('hora_cierre', '').strip()
				if not id_turno or not re.match(r'^([01]\d|2[0-3]):[0-5]\d$', hora_cierre):
					flash('Hora de cierre invalida.', 'error')
					return redirect(url_for('ajustes'))
				recordatorio = RecordatorioCierre.query.filter_by(id_sede=id_sede, id_turno=id_turno).first()
				if not recordatorio:
					recordatorio = RecordatorioCierre(id_sede=id_sede, id_turno=id_turno)
					db.session.add(recordatorio)
				recordatorio.hora_cierre = hora_cierre
				recordatorio.activo = request.form.get('activo') == 'on'
			elif tipo_form == 'update_recordatorio':
				try:
					recordatorio_id = int(request.form.get('id_recordatorio', ''))
				except (TypeError, ValueError):
					flash('Recordatorio invalido.', 'error')
					return redirect(url_for('ajustes'))
				recordatorio = RecordatorioCierre.query.get(recordatorio_id)
				hora_cierre = request.form.get('hora_cierre', '').strip()
				id_turno = request.form.get('id_turno', '').strip()
				if not recordatorio or not id_turno or not re.match(r'^([01]\d|2[0-3]):[0-5]\d$', hora_cierre):
					flash('Datos invalidos para el recordatorio.', 'error')
					return redirect(url_for('ajustes'))
				recordatorio.id_turno = id_turno
				recordatorio.hora_cierre = hora_cierre
				recordatorio.activo = request.form.get('activo') == 'on'
			elif tipo_form == 'delete_recordatorio':
				try:
					recordatorio_id = int(request.form.get('id_recordatorio', ''))
				except (TypeError, ValueError):
					flash('Recordatorio invalido.', 'error')
					return redirect(url_for('ajustes'))
				recordatorio = RecordatorioCierre.query.get(recordatorio_id)
				if recordatorio:
					db.session.delete(recordatorio)
			elif tipo_form in {'usuario', 'update_usuario', 'toggle_usuario_estado', 'delete_usuario'}:
				return app.view_functions['usuarios']()
			elif tipo_form in {'proveedor_atajo_add', 'proveedor_atajo_delete'}:
				if current_user.rol_nombre != 'admin_general':
					return _forbidden_redirect()
				if tipo_form == 'proveedor_atajo_add':
					try:
						proveedor_id = int(request.form.get('id_proveedor', ''))
					except (TypeError, ValueError):
						flash('Selecciona un proveedor válido para el acceso rápido.', 'error')
						return redirect(url_for('ajustes'))
					proveedor = db.session.get(Proveedor, proveedor_id)
					atajo = request.form.get('atajo', '').strip()
					if not proveedor or not proveedor.activo or not atajo or len(atajo) > 100:
						flash('El proveedor y un acceso rápido de hasta 100 caracteres son obligatorios.', 'error')
						return redirect(url_for('ajustes'))
					normalized, _ = _catalog_keys(atajo)
					if not normalized:
						flash('Escribe un acceso rápido válido.', 'error')
						return redirect(url_for('ajustes'))
					if ProveedorAccesoRapido.query.filter_by(clave_normalizada=normalized[:100]).first():
						flash('Ese acceso rápido ya está registrado.', 'error')
						return redirect(url_for('ajustes'))
					db.session.add(ProveedorAccesoRapido(
						id_proveedor=proveedor_id,
						atajo=atajo,
						clave_normalizada=normalized[:100],
					))
				else:
					try:
						shortcut_id = int(request.form.get('id_acceso', ''))
					except (TypeError, ValueError):
						flash('El acceso rápido no es válido.', 'error')
						return redirect(url_for('ajustes'))
					shortcut = db.session.get(ProveedorAccesoRapido, shortcut_id)
					if not shortcut:
						flash('No se encontró el acceso rápido.', 'error')
						return redirect(url_for('ajustes'))
					db.session.delete(shortcut)
			elif tipo_form in {'catalogo_add', 'catalogo_update', 'catalogo_deactivate', 'catalogo_merge'}:
				if current_user.rol_nombre != 'admin_general':
					return _forbidden_redirect()
				catalog_type = request.form.get('catalogo_tipo', '').strip()
				if catalog_type == 'proveedor':
					model, id_field = Proveedor, 'id_proveedor'
					name_field = 'nombre_razon_social'
				elif catalog_type == 'concepto':
					model, id_field = CatalogoConceptoEgreso, 'id_concepto'
					name_field = 'nombre'
				elif catalog_type == 'concepto_ingreso':
					model, id_field = CatalogoConceptoIngreso, 'id_concepto_ingreso'
					name_field = 'nombre'
				elif catalog_type == 'destino':
					model, id_field = CatalogoDestinoEgreso, 'id_destino'
					name_field = 'nombre'
				else:
					flash('Catálogo no válido.', 'error')
					return redirect(url_for('ajustes'))

				if tipo_form == 'catalogo_merge':
					try:
						source_id = int(request.form.get('id_origen', ''))
						target_id = int(request.form.get('id_destino', ''))
					except ValueError:
						flash('Selecciona dos registros válidos para fusionar.', 'error')
						return redirect(url_for('ajustes'))
					source = db.session.get(model, source_id)
					target = db.session.get(model, target_id)
					if not source or not target or source_id == target_id:
						flash('No se pudo fusionar el catálogo seleccionado.', 'error')
						return redirect(url_for('ajustes'))
					if catalog_type == 'proveedor':
						ArqueoComprobante.query.filter_by(proveedor_id=source_id).update(
							{ArqueoComprobante.proveedor_id: target_id}, synchronize_session=False,
						)
						Producto.query.filter_by(proveedor_id=source_id).update(
							{Producto.proveedor_id: target_id}, synchronize_session=False,
						)
					elif catalog_type == 'concepto':
						ArqueoComprobante.query.filter_by(id_concepto=source_id).update(
							{ArqueoComprobante.id_concepto: target_id}, synchronize_session=False,
						)
					elif catalog_type == 'concepto_ingreso':
						ArqueoComprobante.query.filter_by(id_concepto_ingreso=source_id).update(
							{ArqueoComprobante.id_concepto_ingreso: target_id}, synchronize_session=False,
						)
					else:
						ArqueoComprobante.query.filter_by(destino_id=source_id).update(
							{ArqueoComprobante.destino_id: target_id}, synchronize_session=False,
						)
					source.activo = False
				else:
					try:
						item_id = int(request.form.get('id_registro', '0'))
					except ValueError:
						item_id = 0
					item = db.session.get(model, item_id) if item_id else None
					if tipo_form != 'catalogo_add' and not item:
						flash('No se encontró el registro del catálogo.', 'error')
						return redirect(url_for('ajustes'))
					if tipo_form == 'catalogo_deactivate':
						item.activo = False
					else:
						name = request.form.get('nombre', '').strip()
						if not name:
							flash('El nombre del catálogo es obligatorio.', 'error')
							return redirect(url_for('ajustes'))
						if catalog_type == 'proveedor':
							document = request.form.get('doc_numero', '').strip()
							if not _valid_peruvian_document(document):
								flash('El proveedor requiere DNI de 8 dígitos o RUC de 11 dígitos.', 'error')
								return redirect(url_for('ajustes'))
							duplicate = Proveedor.query.filter(
								Proveedor.doc_numero == document,
								Proveedor.id_proveedor != (item.id_proveedor if item else 0),
							).first()
							if duplicate:
								flash('Ya existe un proveedor con ese documento.', 'error')
								return redirect(url_for('ajustes'))
							setattr(item, name_field, name[:160]) if item else db.session.add(
								Proveedor(nombre_razon_social=name[:160], doc_numero=document)
							)
							if item:
								item.doc_numero = document
						else:
							normalized, _ = _catalog_keys(name)
							duplicate = model.query.filter(
								model.clave_normalizada == normalized,
								getattr(model, id_field) != (getattr(item, id_field) if item else 0),
							).first()
							if duplicate:
								flash('Ya existe un registro equivalente en ese catálogo.', 'error')
								return redirect(url_for('ajustes'))
							max_length = 160 if catalog_type in {'concepto', 'concepto_ingreso'} else 100
							if item:
								setattr(item, name_field, name[:max_length])
								item.clave_normalizada = normalized[:max_length]
							else:
								db.session.add(model(
									nombre=name[:max_length],
									clave_normalizada=normalized[:max_length],
								))
			elif tipo_form == 'sede_base':
				# Actualizar Monto base esperado en caja para una sede (solo admin_general lo hace)
				if current_user.rol_nombre != 'admin_general':
					return _forbidden_redirect()
				sede_id = request.form.get('id_sede')
				valor = request.form.get('monto_inicial_base_esperado', '').strip()
				try:
					valor_f = float(valor) if valor != '' else 0.0
				except ValueError:
					flash('Valor inválido para Monto base esperado en caja.', 'error')
					return redirect(url_for('ajustes'))
				try:
					sede_id_int = int(sede_id)
				except Exception:
					sede_id_int = None
				sede = Sede.query.filter_by(id_sede=sede_id_int).first()
				if not sede:
					flash('Sede no encontrada.', 'error')
					return redirect(url_for('ajustes'))
				sede.monto_inicial_base_esperado = valor_f

			if tipo_form == 'sede':
				_sync_master_stock_rows()
			db.session.commit()
			flash('Configuracion guardada.', 'ok')

		sedes = Sede.query.order_by(Sede.nombre_sede).all()
		roles = Rol.query.order_by(Rol.nombre_rol).all()
		turnos = canonical_shifts()
		usuarios = Usuario.query.order_by(Usuario.username).all()
		recordatorios = RecordatorioCierre.query.order_by(RecordatorioCierre.id_sede, RecordatorioCierre.id_turno).all()
		proveedores = Proveedor.query.order_by(Proveedor.nombre_razon_social).all()
		return render_template(
			'admin/ajustes.html',
			allowed_views=_allowed_views(current_user),
			sedes=sedes,
			roles=roles,
			turnos=turnos,
			usuarios=usuarios,
			recordatorios=recordatorios,
			proveedores=proveedores,
			proveedor_atajos=ProveedorAccesoRapido.query.order_by(ProveedorAccesoRapido.atajo).all(),
			conceptos=CatalogoConceptoEgreso.query.order_by(CatalogoConceptoEgreso.nombre).all(),
			conceptos_ingreso=CatalogoConceptoIngreso.query.order_by(CatalogoConceptoIngreso.nombre).all(),
			destinos_egreso=CatalogoDestinoEgreso.query.order_by(CatalogoDestinoEgreso.nombre).all(),
			sede_names={s.id_sede: s.nombre_sede for s in sedes},
			turno_names={t.id_turno: t.nombre_turno for t in turnos},
		)

	@app.context_processor
	def inject_globals():
		selected_date = (_explicit_operation_date() or session.get('app_date', '')).strip()
		if not selected_date:
			app_date = _get_operation_date()
			selected_date = app_date.strftime('%Y-%m-%d')
			session['app_date'] = selected_date
		else:
			try:
				app_date = datetime.strptime(selected_date, '%Y-%m-%d')
			except ValueError:
				app_date = _get_operation_date()
				selected_date = app_date.strftime('%Y-%m-%d')
				session['app_date'] = selected_date
		reminder = None
		if current_user.is_authenticated and current_user.rol_nombre == 'admin_sala' and current_user.id_sede and current_user.id_turno:
			reminder = RecordatorioCierre.query.filter_by(id_sede=current_user.id_sede, id_turno=current_user.id_turno, activo=True).first()
		return {
			'allowed_views': _allowed_views(current_user) if current_user.is_authenticated else [],
			'today_text': app_date.strftime('%d/%m/%Y'),
			'today_value': selected_date,
			'calendar_today': _get_operation_date().date().isoformat(),
			'calendar_max': (_get_operation_date().date() + timedelta(days=1)).isoformat()
				if current_user.is_authenticated and current_user.rol_nombre == 'cocinero' else '',
			'current_date_obj': app_date.date(),
			'cierre_reminder': {'time': reminder.hora_cierre, 'sede': reminder.id_sede, 'turno': reminder.id_turno} if reminder else None,
		}

	return app


app = create_app()


if __name__ == '__main__':
	app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') == '1')
