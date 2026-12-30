"""Servicios de Catálogo Maestro (Productos), Inventario por Sede, Cascada Sede-Área-Subárea y Excel .xlsx."""
from collections import defaultdict
from datetime import datetime
from io import BytesIO
import math
import re
import unicodedata

from sqlalchemy import inspect, or_, text
from database import (
	db,
	Area,
	AreaSede,
	Categoria,
	InventarioSede,
	MovimientoInventario,
	PlantillaChecklistItem,
	Producto,
	Rol,
	Sede,
	Subarea,
	SubareaSede,
	Unidad,
)

# Áreas visuales de la pantalla "Configuración de Sedes · Áreas y Subáreas".
# Cada tarjeta agrupa las áreas reales cuyo nombre normalizado coincide.
_CONFIG_DISPLAY_AREAS = (
	{'key': 'cocina', 'titulo': 'Cocina', 'icon': 'flame', 'match': ('cocina',)},
	{'key': 'sala', 'titulo': 'Sala / Salón', 'icon': 'utensils', 'match': ('sala', 'salon')},
	{'key': 'administracion', 'titulo': 'Administración', 'icon': 'briefcase', 'match': ('administracion',)},
	{'key': 'oficina', 'titulo': 'Oficina / Almacén Central', 'icon': 'building-2', 'match': ('oficina', 'almacen')},
)

# Nombres que corresponden típicamente a puestos/cargos de Personal y Horarios
_PUESTO_KEYS = {
	'mesero',
	'jefe_de_meseros',
	'ayudante_de_cocina',
	'administrador_de_sede',
	'administracion_general',
	'produccion_general',
	'rrhh',
	'cocinero',
	'cajera',
	'bartender',
}

_FISICA_KEYS = {
	'cocina_caliente',
	'cocina_fria',
	'cocina_general',
	'mise_en_place',
	'barra',
	'bar',
	'salon',
	'sala',
	'lavadero',
	'almacen',
	'almacen_general',
	'caja',
}

EXCEL_HEADER_BG = '333333'
EXCEL_LEGEND_BG = '2B2B2B'
EXCEL_GOLD = 'E5C77F'
EXCEL_ZEBRA_BG = 'FAF7F0'
EXCEL_BORDER_COLOR = 'D6CFC0'
EXCEL_WHITE = 'FFFFFF'


def normalize_fuzzy_key(value):
	"""Normaliza mayúsculas, tildes, espacios y signos para búsqueda/comparación insensible."""
	raw = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
	return re.sub(r'[^a-z0-9]+', ' ', raw.lower()).strip()


def normalize_slug(value):
	raw = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
	return re.sub(r'[^a-z0-9]+', '_', raw.lower()).strip('_')


def safe_float(value, default=0.0):
	if value is None:
		return float(default)
	if isinstance(value, (int, float)):
		return float(default) if (isinstance(value, float) and not math.isfinite(value)) else float(value)
	text_val = str(value).strip().replace(',', '.')
	if not text_val:
		return float(default)
	try:
		parsed = float(text_val)
		return parsed if math.isfinite(parsed) else float(default)
	except ValueError:
		return float(default)


def parse_strict_number(value):
	"""Devuelve (float|None, error_msg|None) para validación estricta de Excel."""
	if value is None or str(value).strip() == '':
		return None, None
	if isinstance(value, bool):
		return None, 'debe ser un número válido'
	if isinstance(value, (int, float)):
		parsed = float(value)
		if not math.isfinite(parsed):
			return None, 'debe ser un número finito'
		if parsed < 0:
			return None, 'no puede ser negativo'
		return parsed, None
	raw = str(value).strip().replace(',', '.')
	try:
		parsed = float(raw)
	except ValueError:
		return None, f'valor numérico inválido ("{value}")'
	if not math.isfinite(parsed):
		return None, 'debe ser un número finito'
	if parsed < 0:
		return None, 'no puede ser negativo'
	return parsed, None


def compute_stock_status(stock, punto_minimo):
	stock = float(stock or 0)
	punto_minimo = float(punto_minimo or 0)
	if stock <= 0:
		return 'agotado'
	if punto_minimo > 0 and stock <= punto_minimo:
		return 'critico'
	return 'normal'


def ensure_inventory_catalog_schema(db_instance=db):
	"""Migración aditiva sin pérdida de datos para Productos, InventarioSede y SubareaSede."""
	inspector = inspect(db_instance.engine)
	tables = set(inspector.get_table_names())

	if 'subareas' in tables:
		sub_cols = {col['name'] for col in inspector.get_columns('subareas')}
		if 'tipo_subarea' not in sub_cols:
			with db_instance.engine.begin() as conn:
				conn.execute(text("ALTER TABLE subareas ADD COLUMN tipo_subarea VARCHAR(20) DEFAULT 'ambos'"))
		# Clasificación inicial suave (solo filas sin tipo explícito o 'ambos') usando una sola transacción
		with db_instance.engine.begin() as conn:
			rows = conn.execute(text("SELECT id_subarea, nombre_subarea, nombre_normalizado, tipo_subarea FROM subareas")).fetchall()
			for sub_id, nombre_subarea, nombre_normalizado, tipo_subarea in rows:
				current_tipo = tipo_subarea or 'ambos'
				if not tipo_subarea:
					conn.execute(text("UPDATE subareas SET tipo_subarea = 'ambos' WHERE id_subarea = :id"), {'id': sub_id})
				if current_tipo == 'ambos':
					key = nombre_normalizado or normalize_slug(nombre_subarea)
					if key in _PUESTO_KEYS:
						conn.execute(text("UPDATE subareas SET tipo_subarea = 'puesto' WHERE id_subarea = :id"), {'id': sub_id})
					elif key in _FISICA_KEYS:
						conn.execute(text("UPDATE subareas SET tipo_subarea = 'fisica' WHERE id_subarea = :id"), {'id': sub_id})

	if 'inventario_sedes' in tables:
		inv_cols = {col['name'] for col in inspector.get_columns('inventario_sedes')}
		for col_name, col_def in (
			('area', 'VARCHAR(50)'),
			('subarea', 'VARCHAR(80)'),
			('id_area_sede', 'INTEGER'),
			('id_subarea_sede', 'INTEGER'),
		):
			if col_name not in inv_cols:
				with db_instance.engine.begin() as conn:
					conn.execute(text(f'ALTER TABLE inventario_sedes ADD COLUMN {col_name} {col_def}'))
		# Backfill no destructivo desde Producto solo si el registro por sede aún no tiene ubicación
		with db_instance.engine.begin() as conn:
			if db_instance.engine.dialect.name == 'sqlite':
				conn.execute(text("""
					UPDATE inventario_sedes
					SET area = (SELECT p.area FROM productos p WHERE p.id_producto = inventario_sedes.id_producto)
					WHERE (area IS NULL OR TRIM(area) = '')
					  AND EXISTS (SELECT 1 FROM productos p WHERE p.id_producto = inventario_sedes.id_producto AND p.area IS NOT NULL AND TRIM(p.area) != '')
				"""))
				conn.execute(text("""
					UPDATE inventario_sedes
					SET subarea = (SELECT p.subarea FROM productos p WHERE p.id_producto = inventario_sedes.id_producto)
					WHERE (subarea IS NULL OR TRIM(subarea) = '')
					  AND EXISTS (SELECT 1 FROM productos p WHERE p.id_producto = inventario_sedes.id_producto AND p.subarea IS NOT NULL AND TRIM(p.subarea) != '')
				"""))
			else:
				conn.execute(text("""
					UPDATE inventario_sedes AS inv
					SET area = p.area
					FROM productos AS p
					WHERE p.id_producto = inv.id_producto
					  AND (inv.area IS NULL OR BTRIM(inv.area) = '')
					  AND p.area IS NOT NULL AND BTRIM(p.area) != ''
				"""))
				conn.execute(text("""
					UPDATE inventario_sedes AS inv
					SET subarea = p.subarea
					FROM productos AS p
					WHERE p.id_producto = inv.id_producto
					  AND (inv.subarea IS NULL OR BTRIM(inv.subarea) = '')
					  AND p.subarea IS NOT NULL AND BTRIM(p.subarea) != ''
				"""))

	if 'subareas_sede' not in tables:
		SubareaSede.__table__.create(bind=db_instance.engine, checkfirst=True)


def generate_product_id():
	"""Genera un ID consecutivo único estilo P001, P002, ..."""
	max_num = 0
	for (pid,) in db.session.query(Producto.id_producto).all():
		match = re.match(r'^P(\d+)$', str(pid or '').strip(), flags=re.IGNORECASE)
		if match:
			max_num = max(max_num, int(match.group(1)))
	candidate = max_num + 1
	while db.session.get(Producto, f'P{candidate:03d}') is not None:
		candidate += 1
	return f'P{candidate:03d}'


def is_central_site(sede):
	"""Identifica la sede central (Producción / Almacén Central) que recibe todo el catálogo."""
	if not sede:
		return False
	key = normalize_fuzzy_key(getattr(sede, 'nombre_sede', ''))
	return any(token in key for token in ('produccion', 'almacen'))


def sync_master_stock_rows(default_sede_ids=None):
	"""Materializa filas InventarioSede en 0 para productos activos únicamente en sedes centrales.

	Las sedes operativas inician vacías y no reciben clonación automática del
	catálogo maestro `Productos`; solo se siembran productos en sede central.
	"""
	db.session.flush()
	if default_sede_ids is not None:
		sedes = [s for s in Sede.query.filter(Sede.id_sede.in_(default_sede_ids)).all() if is_central_site(s)]
	else:
		sedes = [s for s in Sede.query.all() if is_central_site(s)]
	if not sedes:
		return 0
	sede_ids = [s.id_sede for s in sedes]
	known = {
		(r.id_sede, r.id_producto)
		for r in InventarioSede.query.filter(InventarioSede.id_sede.in_(sede_ids))
		.with_entities(InventarioSede.id_sede, InventarioSede.id_producto).all()
	}
	products = Producto.query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo')).all()
	created = 0
	for site in sedes:
		for product in products:
			if (site.id_sede, product.id_producto) not in known:
				db.session.add(InventarioSede(
					id_sede=site.id_sede,
					id_producto=product.id_producto,
					area=product.area or '',
					subarea=product.subarea or '',
					stock_actual=0.0,
					punto_minimo=0.0,
					estado_stock='agotado',
				))
				created += 1
	return created


def _is_physical_subarea(subarea):
	return (subarea.tipo_subarea or 'ambos') in {'fisica', 'ambos'}


def get_sede_area_subarea_tree(id_sede=None, only_physical=True):
	"""Construye el árbol Sede -> Área -> Subárea respetando vínculos explícitos.

	Si una sede tiene filas en `areas_sede` o `subareas_sede`, devuelve estrictamente
	las áreas y subáreas habilitadas para esa sede (ej. Sede 17 sin `barra`).
	Si una sede aún no tiene ninguna configuración explícita, hace fallback a las
	áreas/subáreas activas globales para mantener compatibilidad legacy.
	"""
	sedes = Sede.query.filter_by(id_sede=int(id_sede)).all() if id_sede else Sede.query.order_by(Sede.nombre_sede).all()
	areas = Area.query.filter_by(activo=True).order_by(Area.nombre_area).all()
	area_by_id = {a.id_area: a for a in areas}
	subareas = Subarea.query.filter_by(activo=True).order_by(Subarea.nombre_subarea).all()
	if only_physical:
		subareas = [s for s in subareas if _is_physical_subarea(s)]
	sub_by_id = {s.id_subarea: s for s in subareas}
	subs_by_area = defaultdict(list)
	for sub in subareas:
		subs_by_area[sub.id_area].append(sub)

	area_sede_rows = AreaSede.query.all()
	configured_areas_by_sede = defaultdict(set)
	for link in area_sede_rows:
		if link.id_area in area_by_id:
			configured_areas_by_sede[link.id_sede].add(link.id_area)

	sub_sede_rows = SubareaSede.query.filter_by(activo=True).all()
	configured_subs_by_sede_area = defaultdict(set)
	sedes_with_sub_links = set()
	for link in sub_sede_rows:
		if link.id_area in area_by_id and link.id_subarea in sub_by_id:
			sedes_with_sub_links.add(link.id_sede)
			configured_subs_by_sede_area[(link.id_sede, link.id_area)].add(link.id_subarea)
			configured_areas_by_sede[link.id_sede].add(link.id_area)

	tree = {}
	for sede in sedes:
		has_explicit_area = sede.id_sede in configured_areas_by_sede
		has_explicit_sub = sede.id_sede in sedes_with_sub_links
		sede_entry = {
			'id_sede': sede.id_sede,
			'nombre_sede': sede.nombre_sede,
			'configured': has_explicit_area or has_explicit_sub,
			'areas': {},
			'area_names': [],
		}
		target_area_ids = sorted(
			configured_areas_by_sede[sede.id_sede] if has_explicit_area else area_by_id.keys(),
			key=lambda aid: (area_by_id[aid].nombre_area or '').casefold(),
		)
		for aid in target_area_ids:
			area = area_by_id[aid]
			if has_explicit_sub:
				sub_ids = configured_subs_by_sede_area.get((sede.id_sede, aid), set())
				area_subs = sorted(
					[sub_by_id[sid].nombre_subarea for sid in sub_ids if sid in sub_by_id],
					key=lambda s: s.casefold(),
				)
			else:
				area_subs = [s.nombre_subarea for s in subs_by_area.get(aid, [])]
			sede_entry['areas'][area.nombre_area] = area_subs
			sede_entry['area_names'].append(area.nombre_area)
		tree[str(sede.id_sede)] = sede_entry
	return tree


def _config_label(value):
	"""Etiqueta legible: 'cocina_general' -> 'Cocina General', 'Cocina Caliente' intacto."""
	text = str(value or '').strip()
	return text.replace('_', ' ').title() if '_' in text else text


def _config_sede_kind(nombre_sede):
	key = normalize_slug(nombre_sede)
	if key == 'oficina':
		return 'Sede Administrativa · Oficina'
	if key in {'produccion', 'almacen', 'almacen_central'}:
		return 'Sede de Producción · Almacén'
	return 'Sede Operativa · Restaurante'


def build_sedes_area_config():
	"""Datos de la vista unificada Sede -> Área -> Subárea -> Roles/Cargos.

	Devuelve una lista de sedes con 4 tarjetas (Cocina, Sala/Salón, Administración,
	Oficina/Almacén Central). Cada tarjeta indica si el área está habilitada en la
	sede, sus subáreas (con estado ON/OFF por sede) y los roles/cargos asociados.
	"""
	areas = Area.query.filter_by(activo=True).order_by(Area.id_area).all()
	subareas = Subarea.query.filter_by(activo=True).all()
	roles = Rol.query.all()
	area_links = {(r.id_sede, r.id_area) for r in AreaSede.query.all()}
	sub_links = {
		(r.id_sede, r.id_area, r.id_subarea)
		for r in SubareaSede.query.filter_by(activo=True).all()
	}
	sedes_con_areas = {r[0] for r in area_links}

	subs_by_area = defaultdict(list)
	for sub in subareas:
		subs_by_area[sub.id_area].append(sub)
	roles_by_area = defaultdict(list)
	for role in roles:
		if role.id_area and role.nombre_rol != 'admin_general' and (role.activo is None or role.activo):
			roles_by_area[role.id_area].append(role)

	def area_key(area):
		return normalize_slug(area.nombre_normalizado or area.nombre_area)

	result = []
	for sede in Sede.query.order_by(Sede.nombre_sede).all():
		has_config = sede.id_sede in sedes_con_areas
		cards = []
		for disp in _CONFIG_DISPLAY_AREAS:
			matched = [a for a in areas if area_key(a) in disp['match']]
			primary = matched[0] if matched else None
			area_enabled = bool(primary) and (
				(sede.id_sede, primary.id_area) in area_links or not has_config
			)
			seen, rows, chips = set(), [], []
			for area in matched:
				for sub in subs_by_area.get(area.id_area, []):
					key = normalize_slug(sub.nombre_normalizado or sub.nombre_subarea)
					if key in seen:
						continue
					seen.add(key)
					rows.append({
						'id': sub.id_subarea,
						'nombre': _config_label(sub.nombre_subarea),
						'enabled': (sede.id_sede, area.id_area, sub.id_subarea) in sub_links,
					})
				for role in roles_by_area.get(area.id_area, []):
					label = role.nombre_mostrar or role.nombre_rol.replace('_', ' ').title()
					if label not in chips:
						chips.append(label)
			cards.append({
				'key': disp['key'],
				'titulo': disp['titulo'],
				'icon': disp['icon'],
				'area_id': primary.id_area if primary else None,
				'area_enabled': area_enabled,
				'subareas': rows,
				'roles': chips,
			})
		result.append({
			'id': sede.id_sede,
			'nombre': sede.nombre_sede,
			'tipo': _config_sede_kind(sede.nombre_sede),
			'cards': cards,
		})
	return result


def get_area_subarea_map_for_sede(id_sede, only_physical=True):
	"""Devuelve dict {nombre_area: [subarea1, subarea2, ...]} para una sede."""
	if not id_sede:
		areas = Area.query.filter_by(activo=True).order_by(Area.nombre_area).all()
		result = {}
		for area in areas:
			subs = Subarea.query.filter_by(id_area=area.id_area, activo=True).order_by(Subarea.nombre_subarea).all()
			if only_physical:
				subs = [s for s in subs if _is_physical_subarea(s)]
			result[area.nombre_area] = [s.nombre_subarea for s in subs]
		return result
	tree = get_sede_area_subarea_tree(id_sede=id_sede, only_physical=only_physical)
	return tree.get(str(int(id_sede)), {}).get('areas', {})


def validate_sede_area_subarea(id_sede, area_name, subarea_name):
	"""Valida que el área y subárea estén habilitadas para la sede indicada.

	Devuelve (canonical_area, canonical_subarea, error_msg|None).
	"""
	area_name = (area_name or '').strip()
	subarea_name = (subarea_name or '').strip()
	if not area_name and not subarea_name:
		return '', '', None

	tree = get_sede_area_subarea_tree(id_sede=id_sede, only_physical=True)
	entry = tree.get(str(int(id_sede)), {}) if id_sede else {}
	area_map = entry.get('areas', {})
	configured = bool(entry.get('configured'))

	matched_area = next((name for name in area_map if normalize_slug(name) == normalize_slug(area_name)), None)
	if area_name and not matched_area:
		if configured:
			sede_label = entry.get('nombre_sede') or f'Sede {id_sede}'
			return '', '', f'El área "{area_name}" no está habilitada para {sede_label}.'
		return area_name, subarea_name, None

	canonical_area = matched_area or area_name
	if not subarea_name:
		return canonical_area, '', None

	allowed_subs = area_map.get(canonical_area, [])
	matched_sub = next((name for name in allowed_subs if normalize_slug(name) == normalize_slug(subarea_name)), None)
	if not matched_sub:
		if configured:
			sede_label = entry.get('nombre_sede') or f'Sede {id_sede}'
			return '', '', f'La subárea "{subarea_name}" no está habilitada para {sede_label} → {canonical_area}.'
		return canonical_area, subarea_name, None
	return canonical_area, matched_sub, None


# --- CRUD Categorías y Unidades con Propagación Automática ---

def create_category(name):
	name = (name or '').strip()
	if not name:
		raise ValueError('Escribe el nombre de la categoría.')
	if len(name) > 80:
		raise ValueError('El nombre de la categoría es demasiado largo (máximo 80 caracteres).')
	exists = Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == name.lower()).first()
	if exists:
		raise ValueError(f'La categoría "{exists.nombre_categoria}" ya existe.')
	cat = Categoria(nombre_categoria=name)
	db.session.add(cat)
	db.session.flush()
	return cat


def rename_category(category_id, new_name):
	"""Renombra una categoría (incluyendo tildes/mayúsculas) y propaga a todos los productos."""
	cat = db.session.get(Categoria, int(category_id))
	if not cat:
		raise ValueError('Categoría no encontrada.')
	new_name = (new_name or '').strip()
	if not new_name:
		raise ValueError('El nuevo nombre de la categoría no puede estar vacío.')
	if len(new_name) > 80:
		raise ValueError('El nombre de la categoría es demasiado largo.')
	old_name = cat.nombre_categoria
	if old_name == new_name:
		return cat, 0
	conflict = Categoria.query.filter(
		db.func.lower(Categoria.nombre_categoria) == new_name.lower(),
		Categoria.id_categoria != cat.id_categoria,
	).first()
	if conflict:
		raise ValueError(f'Ya existe otra categoría llamada "{conflict.nombre_categoria}".')
	cat.nombre_categoria = new_name
	affected = Producto.query.filter(Producto.id_area == old_name).update(
		{Producto.id_area: new_name},
		synchronize_session=False,
	)
	db.session.flush()
	return cat, affected


def delete_category(category_id):
	cat = db.session.get(Categoria, int(category_id))
	if not cat:
		raise ValueError('Categoría no encontrada.')
	in_use = Producto.query.filter(Producto.id_area == cat.nombre_categoria).count()
	if in_use > 0:
		raise ValueError(f'No se puede eliminar "{cat.nombre_categoria}": tiene {in_use} producto(s) asociado(s).')
	db.session.delete(cat)
	db.session.flush()
	return cat.nombre_categoria


def create_unit(name):
	name = (name or '').strip()
	if not name:
		raise ValueError('Escribe el nombre de la unidad.')
	if len(name) > 50:
		raise ValueError('El nombre de la unidad es demasiado largo (máximo 50 caracteres).')
	exists = Unidad.query.filter(db.func.lower(Unidad.nombre_unidad) == name.lower()).first()
	if exists:
		raise ValueError(f'La unidad "{exists.nombre_unidad}" ya existe.')
	unit = Unidad(nombre_unidad=name)
	db.session.add(unit)
	db.session.flush()
	return unit


def rename_unit(unit_id, new_name):
	"""Renombra una unidad (incluyendo tildes/mayúsculas) y propaga a todos los productos."""
	unit = db.session.get(Unidad, int(unit_id))
	if not unit:
		raise ValueError('Unidad no encontrada.')
	new_name = (new_name or '').strip()
	if not new_name:
		raise ValueError('El nuevo nombre de la unidad no puede estar vacío.')
	if len(new_name) > 50:
		raise ValueError('El nombre de la unidad es demasiado largo.')
	old_name = unit.nombre_unidad
	if old_name == new_name:
		return unit, 0
	conflict = Unidad.query.filter(
		db.func.lower(Unidad.nombre_unidad) == new_name.lower(),
		Unidad.id_unidad != unit.id_unidad,
	).first()
	if conflict:
		raise ValueError(f'Ya existe otra unidad llamada "{conflict.nombre_unidad}".')
	unit.nombre_unidad = new_name
	affected = Producto.query.filter(Producto.unidad == old_name).update(
		{Producto.unidad: new_name},
		synchronize_session=False,
	)
	db.session.flush()
	return unit, affected


def delete_unit(unit_id):
	unit = db.session.get(Unidad, int(unit_id))
	if not unit:
		raise ValueError('Unidad no encontrada.')
	in_use = Producto.query.filter(Producto.unidad == unit.nombre_unidad).count()
	if in_use > 0:
		raise ValueError(f'No se puede eliminar "{unit.nombre_unidad}": tiene {in_use} producto(s) asociado(s).')
	db.session.delete(unit)
	db.session.flush()
	return unit.nombre_unidad


# --- CRUD Productos (Catálogo Maestro Global) ---

def upsert_master_product(id_producto, nombre_producto, categoria, unidad, estado='Activo'):
	id_producto = (id_producto or '').strip() or generate_product_id()
	nombre_producto = (nombre_producto or '').strip()
	categoria = (categoria or '').strip()
	unidad = (unidad or '').strip()
	estado = (estado or 'Activo').strip()
	if estado not in {'Activo', 'Inactivo'}:
		raise ValueError('Estado inválido. Debe ser Activo o Inactivo.')
	if not nombre_producto:
		raise ValueError('El nombre del producto es obligatorio.')
	if not categoria:
		raise ValueError('La categoría es obligatoria.')
	if not unidad:
		raise ValueError('La unidad es obligatoria.')

	# Garantizar coincidencia exacta con catálogos maestros
	cat_row = Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == categoria.lower()).first()
	if not cat_row:
		raise ValueError(f'La categoría "{categoria}" no existe en el catálogo maestro.')
	unit_row = Unidad.query.filter(db.func.lower(Unidad.nombre_unidad) == unidad.lower()).first()
	if not unit_row:
		raise ValueError(f'La unidad "{unidad}" no existe en el catálogo maestro.')

	product = db.session.get(Producto, id_producto)
	is_new = product is None
	if is_new:
		product = Producto(id_producto=id_producto)
		db.session.add(product)
	product.nombre_producto = nombre_producto
	product.id_area = cat_row.nombre_categoria
	product.unidad = unit_row.nombre_unidad
	product.estado = estado
	if is_new:
		db.session.flush()
		sync_master_stock_rows()
	elif estado == 'Inactivo':
		PlantillaChecklistItem.query.filter_by(id_producto=id_producto).delete(synchronize_session=False)
	db.session.flush()
	return product, is_new


# --- Operaciones de Inventario por Sede ---

def get_site_inventory_rows(target_sede_id, q='', categoria='', area='', subarea='', unidad='', include_inactive=False):
	sede_obj = db.session.get(Sede, int(target_sede_id)) if target_sede_id else None
	if is_central_site(sede_obj):
		sync_master_stock_rows([sede_obj.id_sede])
		db.session.commit()
	elif sede_obj:
		# Remove only a full legacy catalog auto-seed of empty rows, preserving intentional partial inventory.
		active_ids = {p.id_producto for p in Producto.query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo')).all()}
		existing_ids = {r.id_producto for r in InventarioSede.query.filter_by(id_sede=sede_obj.id_sede).all()}
		all_empty = not InventarioSede.query.filter(
			InventarioSede.id_sede == sede_obj.id_sede,
			db.or_(db.func.coalesce(InventarioSede.stock_actual, 0) != 0, db.func.coalesce(InventarioSede.punto_minimo, 0) != 0),
		).count()
		if active_ids and existing_ids == active_ids and all_empty:
			InventarioSede.query.filter_by(id_sede=sede_obj.id_sede).delete(synchronize_session=False)
			db.session.commit()
	query = db.session.query(Producto, InventarioSede, Sede).join(
		InventarioSede,
		Producto.id_producto == InventarioSede.id_producto,
	).join(
		Sede,
		Sede.id_sede == InventarioSede.id_sede,
	).filter(
		InventarioSede.id_sede == target_sede_id
	)
	if not include_inactive:
		query = query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo'))
	if categoria:
		query = query.filter(Producto.id_area == categoria)
	if unidad:
		query = query.filter(Producto.unidad == unidad)
	rows = query.order_by(Producto.nombre_producto.asc()).all()

	area_key = normalize_slug(area) if area else ''
	sub_key = normalize_slug(subarea) if subarea else ''
	q_key = normalize_fuzzy_key(q) if q else ''
	filtered = []
	for prod, inv, sede in rows:
		eff_area = (inv.area or prod.area or '').strip() if inv else (prod.area or '').strip()
		eff_subarea = (inv.subarea or prod.subarea or '').strip() if inv else (prod.subarea or '').strip()
		if area_key and normalize_slug(eff_area) != area_key:
			continue
		if sub_key and normalize_slug(eff_subarea) != sub_key:
			continue
		if q_key:
			haystack = normalize_fuzzy_key(f'{prod.id_producto} {prod.nombre_producto} {prod.id_area} {prod.unidad} {eff_area} {eff_subarea}')
			if not all(token in haystack for token in q_key.split()):
				continue
		filtered.append((prod, inv, sede))
	return filtered


def adjust_site_stock_delta(id_sede, id_producto, delta, user_id, motivo='Ajuste rápido inline'):
	delta = safe_float(delta, 0.0)
	if abs(delta) < 1e-9:
		raise ValueError('El ajuste debe ser distinto de cero.')
	product = db.session.get(Producto, id_producto)
	if not product or product.estado == 'Inactivo':
		raise ValueError('Producto no encontrado o inactivo.')
	inv = db.session.get(InventarioSede, (int(id_sede), id_producto))
	if not inv:
		inv = InventarioSede(
			id_sede=int(id_sede),
			id_producto=id_producto,
			area=product.area or '',
			subarea=product.subarea or '',
			stock_actual=0.0,
			punto_minimo=0.0,
		)
		db.session.add(inv)
	previous = float(inv.stock_actual or 0.0)
	new_stock = round(max(0.0, previous + delta), 4)
	applied_delta = new_stock - previous
	inv.stock_actual = new_stock
	inv.estado_stock = compute_stock_status(new_stock, inv.punto_minimo)
	if abs(applied_delta) > 1e-9:
		db.session.add(MovimientoInventario(
			id_sede=int(id_sede),
			id_producto=id_producto,
			cantidad=abs(applied_delta),
			tipo='ENTRADA' if applied_delta > 0 else 'SALIDA',
			motivo=motivo,
			fecha=datetime.utcnow(),
			id_usuario=user_id,
		))
	db.session.flush()
	return inv, previous, applied_delta


def set_site_stock_value(id_sede, id_producto, new_stock, user_id, motivo='Edición inline tabla inventario'):
	"""Establece un valor exacto de stock para una sede y registra el delta en Movimientos."""
	parsed, err = parse_strict_number(new_stock)
	if err or parsed is None:
		raise ValueError(err or 'Ingresa un número de stock válido.')
	product = db.session.get(Producto, id_producto)
	if not product or product.estado == 'Inactivo':
		raise ValueError('Producto no encontrado o inactivo.')
	inv = db.session.get(InventarioSede, (int(id_sede), id_producto))
	if not inv:
		inv = InventarioSede(
			id_sede=int(id_sede),
			id_producto=id_producto,
			area=product.area or '',
			subarea=product.subarea or '',
			stock_actual=0.0,
			punto_minimo=0.0,
		)
		db.session.add(inv)
	previous = float(inv.stock_actual or 0.0)
	inv.stock_actual = round(parsed, 4)
	inv.estado_stock = compute_stock_status(inv.stock_actual, inv.punto_minimo)
	applied_delta = inv.stock_actual - previous
	if abs(applied_delta) > 1e-6:
		db.session.add(MovimientoInventario(
			id_sede=int(id_sede),
			id_producto=id_producto,
			cantidad=abs(applied_delta),
			tipo='ENTRADA' if applied_delta > 0 else 'SALIDA',
			motivo=motivo,
			fecha=datetime.utcnow(),
			id_usuario=user_id,
		))
	db.session.flush()
	return inv, previous, applied_delta


def get_available_master_products_for_sede(id_sede, q=''):
	"""Lista productos activos de `Productos` que aún no existen en el inventario de `id_sede`."""
	existing_ids = {
		row[0]
		for row in InventarioSede.query.filter_by(id_sede=int(id_sede))
		.with_entities(InventarioSede.id_producto).all()
	}
	query = Producto.query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo'))
	if existing_ids:
		query = query.filter(~Producto.id_producto.in_(existing_ids))
	products = query.order_by(Producto.nombre_producto.asc()).all()
	q_key = normalize_fuzzy_key(q)
	if q_key:
		tokens = q_key.split()
		products = [
			p for p in products
			if all(tok in normalize_fuzzy_key(f'{p.id_producto} {p.nombre_producto} {p.id_area or ""} {p.unidad or ""}') for tok in tokens)
		]
	return products


def add_master_product_to_sede(id_sede, id_producto, area='', subarea='', punto_minimo=0.0, stock_actual=0.0, user_id=None):
	"""Agrega manualmente un único producto existente del catálogo maestro a una sede."""
	sede = db.session.get(Sede, int(id_sede))
	if not sede:
		raise ValueError('Sede no válida.')
	pid = (id_producto or '').strip()
	product = db.session.get(Producto, pid)
	if not product or product.estado == 'Inactivo':
		raise ValueError('El producto no existe o está inactivo en el Catálogo Maestro.')
	existing = db.session.get(InventarioSede, (sede.id_sede, pid))
	if existing:
		raise ValueError(f'El producto "{product.nombre_producto}" ya está agregado en {sede.nombre_sede}.')
	canonical_area, canonical_subarea = '', ''
	min_val, min_err = parse_strict_number(punto_minimo)
	if min_err:
		raise ValueError(f'Punto mínimo: {min_err}')
	stock_val, stock_err = parse_strict_number(stock_actual)
	if stock_err:
		raise ValueError(f'Stock inicial: {stock_err}')
	min_val = min_val or 0.0
	stock_val = stock_val or 0.0

	inv = InventarioSede(
		id_sede=sede.id_sede,
		id_producto=pid,
		area=canonical_area,
		subarea=canonical_subarea,
		id_area_sede=None,
		id_subarea_sede=None,
		punto_minimo=min_val,
		stock_actual=stock_val,
		estado_stock=compute_stock_status(stock_val, min_val),
	)
	db.session.add(inv)
	if stock_val > 0:
		db.session.add(MovimientoInventario(
			id_sede=sede.id_sede,
			id_producto=pid,
			cantidad=stock_val,
			tipo='ENTRADA',
			motivo='Alta manual en inventario de sede',
			fecha=datetime.utcnow(),
			id_usuario=user_id,
		))
	db.session.flush()
	return product, inv


def update_site_inventory_item(id_sede, id_producto, area='', subarea='', punto_minimo=0.0, stock_actual=0.0, user_id=None):
	product = db.session.get(Producto, id_producto)
	if not product:
		raise ValueError('El producto no existe en el Catálogo Maestro.')
	inv = db.session.get(InventarioSede, (int(id_sede), id_producto))
	if not inv:
		inv = InventarioSede(
			id_sede=int(id_sede),
			id_producto=id_producto,
			stock_actual=0.0,
			punto_minimo=0.0,
		)
		db.session.add(inv)

	prev_stock = float(inv.stock_actual or 0.0)
	new_stock = safe_float(stock_actual, prev_stock)
	if new_stock < 0:
		raise ValueError('El stock no puede ser negativo.')
	new_min = safe_float(punto_minimo, inv.punto_minimo or 0.0)
	if new_min < 0:
		raise ValueError('El punto mínimo no puede ser negativo.')


	inv.stock_actual = new_stock
	inv.punto_minimo = new_min
	inv.estado_stock = compute_stock_status(new_stock, new_min)

	delta = new_stock - prev_stock
	if abs(delta) > 1e-6:
		db.session.add(MovimientoInventario(
			id_sede=int(id_sede),
			id_producto=id_producto,
			cantidad=abs(delta),
			tipo='ENTRADA' if delta > 0 else 'SALIDA',
			motivo='Ajuste inventario sede',
			fecha=datetime.utcnow(),
			id_usuario=user_id,
		))
	db.session.flush()
	return inv


# --- Generación y Validación Excel (.xlsx con openpyxl) ---

def _build_legend_sections(sede_id=None):
	categorias = [c.nombre_categoria for c in Categoria.query.order_by(Categoria.nombre_categoria).all()]
	unidades = [u.nombre_unidad for u in Unidad.query.order_by(Unidad.nombre_unidad).all()]
	sedes = [s.nombre_sede for s in Sede.query.order_by(Sede.nombre_sede).all()]
	tree = get_sede_area_subarea_tree(id_sede=sede_id, only_physical=True)
	rel_lines = []
	for sede_data in tree.values():
		sede_name = sede_data['nombre_sede']
		if not sede_data['areas']:
			rel_lines.append(f'{sede_name}: (sin áreas asignadas)')
		for area_name, subs in sede_data['areas'].items():
			subs_text = ', '.join(subs) if subs else '(sin subáreas)'
			rel_lines.append(f'{sede_name} | {area_name} → {subs_text}')
	return [
		('Categorías válidas', ', '.join(categorias) or 'Ninguna'),
		('Unidades válidas', ', '.join(unidades) or 'Ninguna'),
		('Estados válidos', 'Activo, Inactivo'),
		('Sedes registradas', ', '.join(sedes) or 'Ninguna'),
		('Relaciones Sede | Área → Subárea', '  ;  '.join(rel_lines) or 'Sin relaciones configuradas'),
	]


def build_styled_excel(columns, rows, legend_sections=None, sheet_name='Datos'):
	"""Genera un .xlsx con formato Punto 29 obligatorio, autoajuste y leyenda integrada."""
	import openpyxl
	from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
	from openpyxl.utils import get_column_letter

	wb = openpyxl.Workbook()
	ws = wb.active
	ws.title = sheet_name[:31]

	header_fill = PatternFill(start_color=EXCEL_HEADER_BG, end_color=EXCEL_HEADER_BG, fill_type='solid')
	header_font = Font(name='Calibri', size=11, bold=True, color=EXCEL_GOLD)
	gold_bottom = Side(style='medium', color=EXCEL_GOLD)
	thin_side = Side(style='thin', color=EXCEL_BORDER_COLOR)
	header_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=gold_bottom)
	cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
	zebra_fill = PatternFill(start_color=EXCEL_ZEBRA_BG, end_color=EXCEL_ZEBRA_BG, fill_type='solid')
	white_fill = PatternFill(start_color=EXCEL_WHITE, end_color=EXCEL_WHITE, fill_type='solid')
	body_font = Font(name='Calibri', size=10, color='222222')

	ws.append(list(columns))
	ws.row_dimensions[1].height = 24
	for col_idx in range(1, len(columns) + 1):
		cell = ws.cell(row=1, column=col_idx)
		cell.fill = header_fill
		cell.font = header_font
		cell.border = header_border
		cell.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)

	for row_idx, row_values in enumerate(rows, start=2):
		ws.append(list(row_values))
		fill = zebra_fill if row_idx % 2 == 1 else white_fill
		for col_idx in range(1, len(columns) + 1):
			cell = ws.cell(row=row_idx, column=col_idx)
			cell.fill = fill
			cell.font = body_font
			cell.border = cell_border
			cell.alignment = Alignment(vertical='center')

	# Autoajuste real antes de añadir leyenda (para no deformar columnas cortas con texto largo)
	col_widths = [len(str(col or '')) for col in columns]
	for row_values in rows:
		for i, val in enumerate(row_values):
			if i < len(col_widths):
				col_widths[i] = max(col_widths[i], len(str(val if val is not None else '')))
	for i, width in enumerate(col_widths, start=1):
		ws.column_dimensions[get_column_letter(i)].width = min(max(width + 4, 12), 55)

	ws.freeze_panes = 'A2'
	ws.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{max(len(rows) + 1, 1)}'

	if legend_sections:
		start_row = len(rows) + 3
		title_fill = PatternFill(start_color=EXCEL_LEGEND_BG, end_color=EXCEL_LEGEND_BG, fill_type='solid')
		title_font = Font(name='Calibri', size=10, bold=True, color=EXCEL_GOLD)
		label_fill = PatternFill(start_color='F4EEE1', end_color='F4EEE1', fill_type='solid')
		label_font = Font(name='Calibri', size=9, bold=True, color='333333')
		value_font = Font(name='Calibri', size=9, color='444444')
		last_col = max(len(columns), 2)
		last_letter = get_column_letter(last_col)

		ws.merge_cells(f'A{start_row}:{last_letter}{start_row}')
		title_cell = ws.cell(row=start_row, column=1, value='LEYENDA DE REFERENCIA (Valores exactos válidos)')
		title_cell.fill = title_fill
		title_cell.font = title_font
		title_cell.alignment = Alignment(horizontal='left', vertical='center')
		ws.row_dimensions[start_row].height = 20
		for c in range(1, last_col + 1):
			ws.cell(row=start_row, column=c).fill = title_fill
			ws.cell(row=start_row, column=c).border = header_border

		for offset, (label, values_text) in enumerate(legend_sections, start=1):
			r = start_row + offset
			lbl_cell = ws.cell(row=r, column=1, value=label)
			lbl_cell.fill = label_fill
			lbl_cell.font = label_font
			lbl_cell.border = cell_border
			lbl_cell.alignment = Alignment(vertical='center', wrap_text=True)
			if last_col > 2:
				ws.merge_cells(f'B{r}:{last_letter}{r}')
			val_cell = ws.cell(row=r, column=2, value=values_text)
			val_cell.font = value_font
			val_cell.alignment = Alignment(vertical='center', wrap_text=True)
			for c in range(2, last_col + 1):
				ws.cell(row=r, column=c).border = cell_border
			ws.row_dimensions[r].height = 22

	output = BytesIO()
	wb.save(output)
	output.seek(0)
	return output


def build_productos_excel(template_only=False):
	columns = ['ID', 'Producto', 'Categoría', 'Unidad', 'Estado']
	if template_only:
		rows = []
		first_cat = Categoria.query.order_by(Categoria.nombre_categoria).first()
		first_unit = Unidad.query.order_by(Unidad.nombre_unidad).first()
		rows.append([
			'P001',
			'EJEMPLO - Arroz Extra',
			first_cat.nombre_categoria if first_cat else 'Abarrotes',
			first_unit.nombre_unidad if first_unit else 'kg',
			'Activo',
		])
	else:
		products = Producto.query.order_by(Producto.id_producto.asc()).all()
		rows = [
			[p.id_producto, p.nombre_producto, p.id_area or '', p.unidad or '', p.estado or 'Activo']
			for p in products
		]
	legend = _build_legend_sections(sede_id=None)
	return build_styled_excel(columns, rows, legend_sections=legend, sheet_name='Productos')


def _extract_table_rows_before_legend(ws):
	"""Lee filas de la hoja principal deteniéndose automáticamente al llegar a la leyenda."""
	rows = list(ws.iter_rows(values_only=True))
	if not rows:
		return None, []
	headers = rows[0]
	data_rows = []
	for idx, row in enumerate(rows[1:], start=2):
		first = str(row[0] if row and row[0] is not None else '').strip()
		if first.upper().startswith('LEYENDA DE REFERENCIA'):
			break
		if not row or all(cell is None or str(cell).strip() == '' for cell in row):
			continue
		data_rows.append((idx, row))
	return headers, data_rows


def _header_index_map(headers):
	return {normalize_slug(col): idx for idx, col in enumerate(headers or []) if col is not None}


def _find_col(header_map, aliases):
	for alias in aliases:
		if alias in header_map:
			return header_map[alias]
	return None


def _cell(row, col_idx):
	if col_idx is None or col_idx >= len(row):
		return None
	return row[col_idx]


def import_productos_excel(file_stream):
	"""Importación masiva de Productos (Catálogo Maestro Global). Actualización completa inmediata."""
	import openpyxl

	wb = openpyxl.load_workbook(file_stream, data_only=True)
	headers, data_rows = _extract_table_rows_before_legend(wb.active)
	if not headers:
		return {'ok': False, 'errors': ['El archivo no contiene encabezados.'], 'created': 0, 'updated': 0}

	hmap = _header_index_map(headers)
	id_idx = _find_col(hmap, ['id', 'id_producto', 'codigo'])
	prod_idx = _find_col(hmap, ['producto', 'nombre', 'nombre_producto'])
	cat_idx = _find_col(hmap, ['categoria', 'id_area'])
	unit_idx = _find_col(hmap, ['unidad', 'unidad_medida'])
	est_idx = _find_col(hmap, ['estado'])

	missing_cols = [label for label, col in (
		('ID', id_idx), ('Producto', prod_idx), ('Categoría', cat_idx), ('Unidad', unit_idx), ('Estado', est_idx),
	) if col is None]
	if missing_cols:
		return {'ok': False, 'errors': [f'Faltan columnas obligatorias: {", ".join(missing_cols)}.'], 'created': 0, 'updated': 0}

	errors = []
	parsed = []
	for row_num, row in data_rows:
		pid = str(_cell(row, id_idx) or '').strip()
		nombre = str(_cell(row, prod_idx) or '').strip()
		categoria = str(_cell(row, cat_idx) or '').strip()
		unidad = str(_cell(row, unit_idx) or '').strip()
		estado = str(_cell(row, est_idx) or 'Activo').strip() or 'Activo'

		if not pid:
			errors.append(f'Fila {row_num} · ID: obligatorio.')
			continue
		if not nombre:
			errors.append(f'Fila {row_num} · Producto: obligatorio.')
			continue
		if not categoria:
			errors.append(f'Fila {row_num} · Categoría: obligatoria.')
			continue
		if not unidad:
			errors.append(f'Fila {row_num} · Unidad: obligatoria.')
			continue
		if estado not in {'Activo', 'Inactivo'}:
			errors.append(f'Fila {row_num} · Estado: "{estado}" inválido (use Activo o Inactivo).')
			continue
		parsed.append((row_num, pid, nombre, categoria, unidad, estado))

	if errors:
		return {'ok': False, 'errors': errors, 'created': 0, 'updated': 0}

	created = 0
	updated = 0
	for _, pid, nombre, categoria, unidad, estado in parsed:
		cat_row = Categoria.query.filter(db.func.lower(Categoria.nombre_categoria) == categoria.lower()).first()
		if not cat_row:
			cat_row = Categoria(nombre_categoria=categoria)
			db.session.add(cat_row)
			db.session.flush()
		else:
			# Si cambió el acento o mayúscula en el archivo maestro, propagar
			if cat_row.nombre_categoria != categoria:
				old_cat = cat_row.nombre_categoria
				cat_row.nombre_categoria = categoria
				Producto.query.filter(Producto.id_area == old_cat).update({Producto.id_area: categoria}, synchronize_session=False)
		unit_row = Unidad.query.filter(db.func.lower(Unidad.nombre_unidad) == unidad.lower()).first()
		if not unit_row:
			unit_row = Unidad(nombre_unidad=unidad)
			db.session.add(unit_row)
			db.session.flush()
		else:
			if unit_row.nombre_unidad != unidad:
				old_unit = unit_row.nombre_unidad
				unit_row.nombre_unidad = unidad
				Producto.query.filter(Producto.unidad == old_unit).update({Producto.unidad: unidad}, synchronize_session=False)

		prod = db.session.get(Producto, pid)
		if not prod:
			prod = Producto(id_producto=pid)
			db.session.add(prod)
			created += 1
		else:
			updated += 1
		prod.nombre_producto = nombre
		prod.id_area = cat_row.nombre_categoria
		prod.unidad = unit_row.nombre_unidad
		prod.estado = estado
		if estado == 'Inactivo':
			PlantillaChecklistItem.query.filter_by(id_producto=pid).delete(synchronize_session=False)

	sync_master_stock_rows()
	db.session.commit()
	return {'ok': True, 'errors': [], 'created': created, 'updated': updated, 'total': len(parsed)}


def build_inventario_excel(rows, sede_obj=None, template_only=False):
	if template_only and sede_obj and not is_central_site(sede_obj):
		return build_styled_excel(
			['ID_PRODUCTO', 'PRODUCTO', 'MINIMO', 'STOCK'], [],
			sheet_name='Inventario',
		)
	columns = ['ID', 'Producto', 'Categoría', 'Unidad', 'Área', 'Subárea', 'Punto mínimo', 'Stock', 'Estado', 'Sede']
	if template_only and not rows:
		sede_name = sede_obj.nombre_sede if sede_obj else ''
		sample_prod = Producto.query.filter(or_(Producto.estado.is_(None), Producto.estado != 'Inactivo')).order_by(Producto.id_producto.asc()).first()
		data = [[
			sample_prod.id_producto if sample_prod else 'P001',
			sample_prod.nombre_producto if sample_prod else 'EJEMPLO - Arroz',
			sample_prod.id_area if sample_prod else '',
			sample_prod.unidad if sample_prod else '',
			'', '', 0, 0,
			sample_prod.estado if sample_prod else 'Activo',
			sede_name,
		]]
	else:
		data = [
			[
				prod.id_producto,
				prod.nombre_producto,
				prod.id_area or '',
				prod.unidad or '',
				(inv.area if inv and inv.area else prod.area) or '',
				(inv.subarea if inv and inv.subarea else prod.subarea) or '',
				inv.punto_minimo if inv else 0,
				inv.stock_actual if inv else 0,
				prod.estado or 'Activo',
				sede.nombre_sede if sede else (sede_obj.nombre_sede if sede_obj else ''),
			]
			for prod, inv, sede in rows
		]
	legend = _build_legend_sections(sede_id=sede_obj.id_sede if sede_obj else None)
	return build_styled_excel(columns, data, legend_sections=legend, sheet_name='Inventario')


def validate_inventario_excel(file_stream, target_sede_id):
	"""Valida estrictamente el .xlsx de Inventario contra el catálogo maestro `Productos`.

	NO modifica datos ni `Productos`. Devuelve vista previa con `valid_rows` y `error_rows`.
	"""
	import openpyxl

	wb = openpyxl.load_workbook(file_stream, data_only=True)
	headers, data_rows = _extract_table_rows_before_legend(wb.active)
	if not headers:
		return {'ok': False, 'errors': [{'row': 1, 'field': 'Encabezados', 'message': 'El archivo no tiene encabezados.'}], 'valid_rows': [], 'error_rows': [], 'total_rows': 0}

	hmap = _header_index_map(headers)
	id_idx = _find_col(hmap, ['id', 'id_producto', 'codigo'])
	prod_idx = _find_col(hmap, ['producto', 'nombre', 'nombre_producto'])
	cat_idx = _find_col(hmap, ['categoria', 'id_area'])
	unit_idx = _find_col(hmap, ['unidad', 'unidad_medida'])
	min_idx = _find_col(hmap, ['punto_minimo', 'punto_min', 'minimo'])
	stock_idx = _find_col(hmap, ['stock', 'stock_actual', 'stock_central', 'stock_de_sede'])
	sede_idx = _find_col(hmap, ['sede', 'nombre_sede'])

	missing = [label for label, col in (
		('ID_PRODUCTO', id_idx), ('PRODUCTO', prod_idx),
	) if col is None]
	if missing:
		return {
			'ok': False,
			'errors': [{'row': 1, 'field': 'Columnas', 'message': f'Faltan columnas obligatorias para validación estricta: {", ".join(missing)}.'}],
			'valid_rows': [],
			'error_rows': [],
			'total_rows': 0,
		}

	master_by_id = {p.id_producto: p for p in Producto.query.all()}
	sedes_by_key = {normalize_fuzzy_key(s.nombre_sede): s for s in Sede.query.all()}
	default_sede = db.session.get(Sede, int(target_sede_id)) if target_sede_id else None

	valid_rows = []
	error_rows = []
	flat_errors = []
	seen_ids = set()

	for row_num, row in data_rows:
		pid = str(_cell(row, id_idx) or '').strip()
		nombre = str(_cell(row, prod_idx) or '').strip()
		categoria = str(_cell(row, cat_idx) or '').strip()
		unidad = str(_cell(row, unit_idx) or '').strip()
		sede_name = str(_cell(row, sede_idx) or '').strip() if sede_idx is not None else ''
		row_errors = []

		master = master_by_id.get(pid)
		if not pid:
			row_errors.append({'row': row_num, 'field': 'ID', 'message': 'ID_PRODUCTO es obligatorio.'})
		elif pid in seen_ids:
			row_errors.append({'row': row_num, 'field': 'ID', 'message': f'El ID_PRODUCTO "{pid}" está duplicado en el Excel.'})
		else:
			seen_ids.add(pid)
			if not master:
				row_errors.append({'row': row_num, 'field': 'ID', 'message': f'El ID "{pid}" no existe en el Catálogo Maestro Productos.'})
			elif nombre != (master.nombre_producto or ''):
				row_errors.append({
					'row': row_num, 'field': 'Producto',
					'message': f'No coincide con Productos (esperado: "{master.nombre_producto}", recibido: "{nombre}").',
				})

		target_sede = default_sede
		if sede_name and target_sede_id is None:
			target_sede = sedes_by_key.get(normalize_fuzzy_key(sede_name))
			if not target_sede:
				row_errors.append({'row': row_num, 'field': 'Sede', 'message': f'La sede "{sede_name}" no existe.'})
		elif sede_name and default_sede and normalize_fuzzy_key(sede_name) != normalize_fuzzy_key(default_sede.nombre_sede):
			row_errors.append({
				'row': row_num, 'field': 'Sede',
				'message': f'La sede del archivo ("{sede_name}") no coincide con la sede seleccionada ("{default_sede.nombre_sede}").',
			})

		min_val, min_err = parse_strict_number(_cell(row, min_idx)) if min_idx is not None else (0.0, None)
		if min_idx is not None and _cell(row, min_idx) in (None, ''):
			min_val, min_err = 0.0, None
		if min_err:
			row_errors.append({'row': row_num, 'field': 'Punto mínimo', 'message': min_err})
		stock_val, stock_err = parse_strict_number(_cell(row, stock_idx)) if stock_idx is not None else (0.0, None)
		if stock_idx is not None and _cell(row, stock_idx) in (None, ''):
			stock_val, stock_err = 0.0, None
		if stock_err:
			row_errors.append({'row': row_num, 'field': 'Stock', 'message': stock_err})


		if row_errors:
			flat_errors.extend(row_errors)
			error_rows.append({
				'row': row_num,
				'id_producto': pid,
				'producto': nombre,
				'categoria': categoria,
				'unidad': unidad,
				'errors': row_errors,
			})
		else:
			inv_existing = db.session.get(InventarioSede, (target_sede.id_sede, pid)) if target_sede else None
			valid_rows.append({
				'row': row_num,
				'id_sede': target_sede.id_sede if target_sede else None,
				'sede': target_sede.nombre_sede if target_sede else '',
				'id_producto': pid,
				'producto': master.nombre_producto,
				'categoria': master.id_area or '',
				'unidad': master.unidad or '',
				'punto_minimo': min_val if min_val is not None else 0.0,
				'stock_actual': stock_val if stock_val is not None else 0.0,
				'is_new_in_sede': inv_existing is None,
			})

	return {
		'ok': len(error_rows) == 0,
		'total_rows': len(valid_rows) + len(error_rows),
		'valid_rows': valid_rows,
		'error_rows': error_rows,
		'errors': flat_errors,
	}


def apply_validated_inventario_rows(valid_rows, fallback_sede_id, user_id):
	"""Aplica en transacción únicamente Stock, Punto mínimo (y ubicación válida) para filas ya validadas."""
	applied = 0
	added = 0
	for item in valid_rows:
		sede_id = int(item.get('id_sede') or fallback_sede_id)
		pid = item['id_producto']
		master = db.session.get(Producto, pid)
		if not master:
			continue
		inv = db.session.get(InventarioSede, (sede_id, pid))
		if not inv:
			inv = InventarioSede(
				id_sede=sede_id,
				id_producto=pid,
				area='',
				subarea='',
				stock_actual=0.0,
				punto_minimo=0.0,
			)
			db.session.add(inv)
			added += 1
		prev_stock = float(inv.stock_actual or 0.0)
		new_stock = safe_float(item.get('stock_actual'), prev_stock)
		new_min = safe_float(item.get('punto_minimo'), inv.punto_minimo or 0.0)
		inv.stock_actual = new_stock
		inv.punto_minimo = new_min
		inv.estado_stock = compute_stock_status(new_stock, new_min)
		delta = new_stock - prev_stock
		if abs(delta) > 1e-6:
			db.session.add(MovimientoInventario(
				id_sede=sede_id,
				id_producto=pid,
				cantidad=abs(delta),
				tipo='ENTRADA' if delta > 0 else 'SALIDA',
				motivo='Importación Excel Inventario de Productos',
				fecha=datetime.utcnow(),
				id_usuario=user_id,
			))
		applied += 1
	db.session.commit()
	return {'applied': applied, 'added': added}
