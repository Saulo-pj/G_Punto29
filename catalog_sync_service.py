"""Fuente unica entre roles, cargos, areas y subareas."""
import copy
import json
import re
import unicodedata
import uuid

from database import db, Rol, Area, AreaSede, Subarea, SubareaSede, Usuario, Producto, InventarioSede, Sede, DetallePedido, PlantillaChecklistItem, Merma, AgendaPersistencia, PermisoRol
from sqlalchemy import update
from sqlalchemy.orm.attributes import set_committed_value

SYSTEM_ROLE_SLUGS = {'admin_general'}
ROLE_MODULES = ('dashboard', 'productos', 'inventario', 'movimientos', 'pedidos', 'checklist', 'arqueo', 'mermas', 'incidencias', 'cupones', 'horarios', 'ajustes')


class RoleCargoConflictError(ValueError):
    """Error lanzado cuando ya existe un Rol / Cargo equivalente."""


def catalog_key(value):
    text = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')


def find_duplicate_role(session, name, exclude_role_id=None):
    key = catalog_key(name)
    if not key:
        return None
    for role in Rol.query.order_by(Rol.id_rol).all():
        if exclude_role_id is not None and role.id_rol == exclude_role_id:
            continue
        keys = {
            role.nombre_normalizado or '',
            catalog_key(role.nombre_mostrar or ''),
            catalog_key(role.nombre_rol or ''),
        }
        if key in keys:
            return role
    return None


def _ensure_subarea_for_area(session, area, subarea_id=None):
    if subarea_id:
        chosen = session.get(Subarea, int(subarea_id))
        if not chosen or chosen.id_area != area.id_area:
            raise ValueError('La subárea / puesto seleccionado no pertenece al área indicada.')
        return chosen
    existing = Subarea.query.filter_by(id_area=area.id_area, activo=True).order_by(Subarea.id_subarea).first()
    if not existing:
        existing = Subarea.query.filter_by(id_area=area.id_area).order_by(Subarea.id_subarea).first()
    if existing:
        return existing
    slug = f'{_slug(area.nombre_area)}_general'
    existing = Subarea(id_area=area.id_area, nombre_subarea=slug, nombre_normalizado=catalog_key(slug), activo=True)
    session.add(existing)
    session.flush()
    return existing


def _unique_role_slug(session, name, exclude_role_id=None):
    base = _slug(name)[:44] or 'cargo'
    existing = {
        row.nombre_rol.lower()
        for row in Rol.query.all()
        if exclude_role_id is None or row.id_rol != exclude_role_id
    }
    if base not in existing:
        return base
    counter = 2
    while f'{base}_{counter}' in existing:
        counter += 1
    return f'{base}_{counter}'[:50]


def _next_cargo_id(session):
    used = {row.id_cargo for row in Rol.query.all() if row.id_cargo}
    used.update(row.id_rol for row in Rol.query.all())
    candidate = 1
    while candidate in used:
        candidate += 1
    return candidate


def _role_permissions_map(role, session):
    result = {}
    if role.nombre_rol == 'admin_general':
        for module in ROLE_MODULES:
            result[module] = {'lectura': True, 'escritura': True}
        return result
    stored = {p.modulo: p for p in PermisoRol.query.filter_by(id_rol=role.id_rol).all()}
    sample = Usuario(id_rol=role.id_rol)
    set_committed_value(sample, 'rol', role)
    for module in ROLE_MODULES:
        if module in stored:
            result[module] = {'lectura': bool(stored[module].lectura), 'escritura': bool(stored[module].escritura)}
        else:
            result[module] = {
                'lectura': bool(sample.can_view(module)),
                'escritura': bool(sample.can_write(module)) if hasattr(sample, 'can_write') else False,
            }
    return result


def serialize_role_cargo(role, session, worker_counts=None, user_counts=None, include_permissions=True):
    area = session.get(Area, role.id_area) if role.id_area else None
    subarea = session.get(Subarea, role.id_subarea) if role.id_subarea else None
    cargo_id = role.id_cargo or role.id_rol
    activo = True if role.nombre_rol in SYSTEM_ROLE_SLUGS else (True if role.activo is None else bool(role.activo))
    if user_counts is None:
        user_count = Usuario.query.filter_by(id_rol=role.id_rol).count()
    else:
        user_count = int(user_counts.get(role.id_rol, 0))
    if worker_counts is None:
        row = session.get(AgendaPersistencia, 1)
        data = json.loads(row.datos_json) if row and row.datos_json else {}
        worker_count = sum(
            1 for w in data.get('trabajadores', [])
            if isinstance(w, dict) and (cargo_id in [int(x) for x in (w.get('cargos') or []) if str(x).isdigit()]
                                        or int(w.get('roleId') or 0) == role.id_rol)
        )
    else:
        worker_count = int(worker_counts.get(cargo_id, worker_counts.get(role.id_rol, 0)))
    payload = {
        'id': cargo_id,
        'roleId': role.id_rol,
        'nombreRol': role.nombre_rol,
        'nombre': role.nombre_mostrar or role.nombre_rol.replace('_', ' ').title(),
        'nombreNormalizado': role.nombre_normalizado or catalog_key(role.nombre_mostrar or role.nombre_rol),
        'areaId': role.id_area,
        'areaNombre': area.nombre_area if area else '',
        'subareaId': role.id_subarea,
        'subareaNombre': subarea.nombre_subarea if subarea else '',
        'descripcion': role.descripcion or '',
        'activo': activo,
        'estado': 'activo' if activo else 'inactivo',
        'esSistema': role.nombre_rol in SYSTEM_ROLE_SLUGS,
        'usuariosCount': user_count,
        'trabajadoresCount': worker_count,
    }
    if include_permissions:
        payload['permisos'] = _role_permissions_map(role, session)
    return payload


def save_role_cargo(session, payload, role_id=None, can_edit_permissions=True):
    """Crea o actualiza de forma atomica un Rol/Cargo maestro y sincroniza Agenda."""
    if not isinstance(payload, dict):
        raise ValueError('Datos de Rol / Cargo inválidos.')
    raw_name = str(payload.get('nombre') or payload.get('nombre_mostrar') or '').strip()
    raw_name = re.sub(r'\s+', ' ', raw_name)
    if not raw_name:
        raise ValueError('El nombre del Rol / Cargo es obligatorio.')
    if len(raw_name) > 50:
        raise ValueError('El nombre del Rol / Cargo no puede exceder 50 caracteres.')

    existing = None
    if role_id is not None:
        existing = session.get(Rol, int(role_id))
        if not existing:
            existing = Rol.query.filter_by(id_cargo=int(role_id)).first()
        if not existing:
            raise ValueError('Rol / Cargo no encontrado.')

    duplicate = find_duplicate_role(session, raw_name, exclude_role_id=existing.id_rol if existing else None)
    if duplicate:
        existing_label = duplicate.nombre_mostrar or duplicate.nombre_rol
        raise RoleCargoConflictError(f'Ya existe un Rol / Cargo equivalente: "{existing_label}".')

    raw_area_id = payload.get('areaId', payload.get('id_area'))
    try:
        area_id = int(raw_area_id)
    except (TypeError, ValueError):
        raise ValueError('Selecciona un área asociada válida.')
    area = session.get(Area, area_id)
    if not area:
        raise ValueError('El área seleccionada no existe.')

    raw_subarea_id = payload.get('subareaId', payload.get('id_subarea'))
    subarea_id = None
    if raw_subarea_id not in (None, '', 'null'):
        try:
            subarea_id = int(raw_subarea_id)
        except (TypeError, ValueError):
            raise ValueError('La subárea seleccionada no es válida.')
    elif existing and existing.id_area == area.id_area and existing.id_subarea:
        subarea_id = existing.id_subarea
    subarea = _ensure_subarea_for_area(session, area, subarea_id)

    descripcion = str(payload.get('descripcion') or '').strip()[:255]
    if 'activo' in payload:
        activo = bool(payload.get('activo')) if isinstance(payload.get('activo'), bool) else str(payload.get('activo')).strip().lower() in {'1', 'true', 'activo', 'si', 'yes'}
    elif 'estado' in payload:
        activo = str(payload.get('estado') or 'activo').strip().lower() != 'inactivo'
    else:
        activo = True if existing is None else (True if existing.activo is None else bool(existing.activo))

    norm_key = catalog_key(raw_name)
    if existing is None:
        slug = _unique_role_slug(session, payload.get('nombre_rol') or raw_name)
        role = Rol(
            nombre_rol=slug,
            nombre_mostrar=raw_name,
            nombre_normalizado=norm_key,
            descripcion=descripcion,
            activo=activo,
            id_area=area.id_area,
            id_subarea=subarea.id_subarea,
        )
        session.add(role)
        session.flush()
        role.id_cargo = _next_cargo_id(session) if Rol.query.filter_by(id_cargo=role.id_rol).first() else role.id_rol
    else:
        role = existing
        role.nombre_mostrar = raw_name
        role.nombre_normalizado = norm_key
        if 'descripcion' in payload:
            role.descripcion = descripcion
        role.activo = True if role.nombre_rol in SYSTEM_ROLE_SLUGS else activo
        role.id_area = area.id_area
        role.id_subarea = subarea.id_subarea
        if not role.id_cargo:
            role.id_cargo = _next_cargo_id(session)
        session.execute(
            update(Usuario).where(Usuario.id_rol == role.id_rol).values(subarea=subarea.nombre_subarea)
        )

    permisos_payload = payload.get('permisos')
    if can_edit_permissions and isinstance(permisos_payload, dict) and role.nombre_rol not in SYSTEM_ROLE_SLUGS:
        for module in ROLE_MODULES:
            if module not in permisos_payload:
                continue
            entry = permisos_payload[module]
            if not isinstance(entry, dict):
                continue
            read = bool(entry.get('lectura'))
            write = bool(entry.get('escritura'))
            perm = session.get(PermisoRol, (role.id_rol, module))
            if not perm:
                perm = PermisoRol(id_rol=role.id_rol, modulo=module)
                session.add(perm)
            perm.lectura = read or write
            perm.escritura = write

    session.flush()
    sync_agenda_from_master(session)
    return role


def set_role_cargo_estado(session, role_id, activo):
    """Activa o desactiva un Rol / Cargo sin borrar usuarios ni historiales."""
    role = session.get(Rol, int(role_id))
    if not role:
        role = Rol.query.filter_by(id_cargo=int(role_id)).first()
    if not role:
        raise ValueError('Rol / Cargo no encontrado.')
    if role.nombre_rol in SYSTEM_ROLE_SLUGS and not activo:
        raise ValueError('El rol Administrador General no puede desactivarse.')
    role.activo = bool(activo)
    session.flush()
    sync_agenda_from_master(session)
    return role


def propagate_catalog_names(session):
    """Reescribe referencias de texto heredadas usando siempre el nombre maestro actual."""
    all_areas = Area.query.all()
    area_by_id = {a.id_area: a for a in all_areas}
    area_by_key = {catalog_key(a.nombre_normalizado or a.nombre_area): a for a in all_areas}
    for a in all_areas:
        area_by_key.setdefault(catalog_key(a.nombre_area), a)

    all_subs = Subarea.query.all()
    sub_by_id = {s.id_subarea: s for s in all_subs}
    sub_by_area_key = {}
    for s in all_subs:
        sub_by_area_key[(s.id_area, catalog_key(s.nombre_normalizado or s.nombre_subarea))] = s
        sub_by_area_key.setdefault((s.id_area, catalog_key(s.nombre_subarea)), s)

    for product in session.query(Producto).all():
        area = area_by_key.get(catalog_key(product.area))
        if area:
            product.area = area.nombre_area
            subarea = sub_by_area_key.get((area.id_area, catalog_key(product.subarea)))
            if subarea:
                product.subarea = subarea.nombre_subarea

    for inv in session.query(InventarioSede).all():
        area = area_by_id.get(inv.id_area_sede) if inv.id_area_sede else None
        if not area and inv.area:
            area = area_by_key.get(catalog_key(inv.area))
        if area:
            inv.area = area.nombre_area
            inv.id_area_sede = area.id_area
        subarea = sub_by_id.get(inv.id_subarea_sede) if inv.id_subarea_sede else None
        if not subarea and area and inv.subarea:
            subarea = sub_by_area_key.get((area.id_area, catalog_key(inv.subarea)))
        if subarea:
            inv.subarea = subarea.nombre_subarea
            inv.id_subarea_sede = subarea.id_subarea

    for area in all_areas:
        a_key = catalog_key(area.nombre_normalizado or area.nombre_area)
        for detail in session.query(DetallePedido).filter(DetallePedido.area_destino.isnot(None)).all():
            if catalog_key(detail.area_destino) == a_key:
                detail.area_destino = area.nombre_area
        for template in session.query(PlantillaChecklistItem).filter(PlantillaChecklistItem.area.isnot(None)).all():
            if catalog_key(template.area) == a_key:
                template.area = area.nombre_area
        for merma in session.query(Merma).filter(Merma.area.isnot(None)).all():
            if catalog_key(merma.area) == a_key:
                merma.area = area.nombre_area


def sync_subareas_sede_to_agenda_assignments(session, sede_id):
    """Refleja los vínculos SQL `areas_sede`/`subareas_sede` en `asignacionesCatalogo` de la sede."""
    sede_id = int(sede_id)
    row = session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row and row.datos_json else {}
    assignments = data.get('asignacionesCatalogo')
    if not isinstance(assignments, list):
        assignments = []

    area_ids = sorted({a.id_area for a in AreaSede.query.filter_by(id_sede=sede_id).all()})
    subarea_ids = sorted({s.id_subarea for s in SubareaSede.query.filter_by(id_sede=sede_id, activo=True).all()})
    allowed_area_set = set(area_ids)
    allowed_sub_set = set(subarea_ids)

    matched = [a for a in assignments if isinstance(a, dict) and str(a.get('sedeId')) == str(sede_id)]
    if matched:
        for assignment in matched:
            assignment['areaIds'] = area_ids
            assignment['subareaIds'] = subarea_ids
            existing_puestos = assignment.get('puestos') if isinstance(assignment.get('puestos'), list) else []
            kept = [p for p in existing_puestos if isinstance(p, dict) and str(p.get('subareaId')).isdigit() and int(p['subareaId']) in allowed_sub_set]
            kept_ids = {int(p['subareaId']) for p in kept}
            for idx, sid in enumerate(subarea_ids, start=len(kept) + 1):
                if sid not in kept_ids:
                    kept.append({'subareaId': sid, 'prioridad': idx, 'minimoNormal': 0, 'minimoRush': 1})
            assignment['puestos'] = kept
    else:
        turnos = data.get('turnos') if isinstance(data.get('turnos'), list) else []
        turno_ids = [t.get('id_global') or t.get('id') for t in turnos if isinstance(t, dict) and t.get('estado', 'activo') != 'inactivo']
        if not turno_ids:
            from database import Turno
            turno_ids = [t.id_turno for t in Turno.query.order_by(Turno.id_turno).all() if t.id_turno != 'NA'] or ['MANANA']
        for tid in turno_ids:
            assignments.append({
                'id': f'asig_sql_{sede_id}_{tid}',
                'sedeId': sede_id,
                'turnoId': tid,
                'areaIds': area_ids,
                'subareaIds': subarea_ids,
                'puestos': [{'subareaId': sid, 'prioridad': idx, 'minimoNormal': 0, 'minimoRush': 1} for idx, sid in enumerate(subarea_ids, start=1)],
            })

    data['asignacionesCatalogo'] = assignments
    data['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(data, ensure_ascii=False)
    if row:
        row.datos_json = encoded
    else:
        session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded))
    return data


def sync_agenda_assignments_to_subareas_sede(session, data):
    """Sincroniza `asignacionesCatalogo` de Horarios hacia las tablas SQL `areas_sede`/`subareas_sede`."""
    assignments = data.get('asignacionesCatalogo') if isinstance(data, dict) else None
    if not isinstance(assignments, list) or not assignments:
        return
    valid_sedes = {s.id_sede for s in Sede.query.all()}
    valid_areas = {a.id_area for a in Area.query.all()}
    sub_area_map = {s.id_subarea: s.id_area for s in Subarea.query.all()}

    by_sede = {}
    for assignment in assignments:
        if not isinstance(assignment, dict):
            continue
        raw_sede = assignment.get('sedeId')
        if not str(raw_sede).isdigit():
            continue
        sede_id = int(raw_sede)
        if sede_id not in valid_sedes:
            continue
        entry = by_sede.setdefault(sede_id, {'areas': set(), 'subs': set()})
        for aid in (assignment.get('areaIds') or []):
            if str(aid).isdigit() and int(aid) in valid_areas:
                entry['areas'].add(int(aid))
        for sid in (assignment.get('subareaIds') or []):
            if str(sid).isdigit() and int(sid) in sub_area_map:
                sub_id = int(sid)
                parent_area_id = sub_area_map[sub_id]
                if parent_area_id in entry['areas']:
                    entry['subs'].add((parent_area_id, sub_id))

    for sede_id, entry in by_sede.items():
        AreaSede.query.filter_by(id_sede=sede_id).delete(synchronize_session=False)
        SubareaSede.query.filter_by(id_sede=sede_id).delete(synchronize_session=False)
        for aid in sorted(entry['areas']):
            session.add(AreaSede(id_sede=sede_id, id_area=aid))
        for aid, sid in sorted(entry['subs']):
            session.add(SubareaSede(id_sede=sede_id, id_area=aid, id_subarea=sid, activo=True))
    session.flush()


def normalize_and_merge_catalog(session):
    """Normaliza sin eliminar IDs que puedan tener referencias historicas.

    Los nombres equivalentes heredados se conservan; una fusion requiere
    una migracion explicita de todas sus referencias SQL y de Agenda.
    """
    areas = Area.query.order_by(Area.id_area).all()
    reserved = {area.nombre_normalizado for area in areas if area.nombre_normalizado}
    for area in areas:
        if area.nombre_normalizado:
            continue
        key = catalog_key(area.nombre_area)
        if key not in reserved:
            area.nombre_normalizado = key
            reserved.add(key)
    for subarea in Subarea.query.order_by(Subarea.id_subarea).all():
        if not subarea.nombre_normalizado:
            subarea.nombre_normalizado = catalog_key(subarea.nombre_subarea)
    session.flush()


def _slug(value):
    normalized = str(value or '').strip().lower()
    normalized = normalized.replace('á', 'a').replace('é', 'e').replace('í', 'i').replace('ó', 'o').replace('ú', 'u').replace('ñ', 'n')
    normalized = re.sub(r'[^a-z0-9]+', '_', normalized).strip('_')
    return normalized or 'general'


def ensure_role_catalog(session):
    """Crea/actualiza el catalogo maestro y devuelve el documento sincronizado."""
    normalize_and_merge_catalog(session)
    defaults = {
        'admin_general': ('administracion', 'administracion_general'),
        'admin_almacen': ('almacen', 'almacen_general'),
        'personal_prod': ('produccion', 'produccion_general'),
        'admin_sala': ('sala', 'sala_general'),
        'cocinero': ('cocina', 'cocina_general'),
        'cajera': ('sala', 'caja'),
        'bartender': ('sala', 'barra'),
    }
    for role in Rol.query.order_by(Rol.id_rol).all():
        if not role.nombre_mostrar:
            role.nombre_mostrar = role.nombre_rol.replace('_', ' ').title()
        if not role.nombre_normalizado:
            role.nombre_normalizado = catalog_key(role.nombre_mostrar or role.nombre_rol)
        if role.activo is None or role.nombre_rol in SYSTEM_ROLE_SLUGS:
            role.activo = True
        if not role.id_cargo:
            used = {row.id_cargo for row in Rol.query.all() if row.id_cargo}
            cargo_id = role.id_rol
            while cargo_id in used:
                cargo_id += 100
            role.id_cargo = cargo_id
        if role.id_area and role.id_subarea:
            existing_area = session.get(Area, role.id_area)
            existing_subarea = session.get(Subarea, role.id_subarea)
            if existing_area and existing_subarea and existing_subarea.id_area == existing_area.id_area:
                continue
        area_name, subarea_name = defaults.get(role.nombre_rol, ('general', _slug(role.nombre_rol)))
        area = Area.query.filter(db.func.lower(Area.nombre_area) == area_name).first()
        if not area:
            area = Area(nombre_area=area_name, nombre_normalizado=catalog_key(area_name), activo=True)
            session.add(area)
            session.flush()
        subarea = Subarea.query.filter_by(id_area=area.id_area, nombre_subarea=subarea_name).first()
        if not subarea:
            subarea = Subarea(id_area=area.id_area, nombre_subarea=subarea_name,
                              nombre_normalizado=catalog_key(subarea_name), activo=True)
            session.add(subarea)
            session.flush()
        role.id_area = area.id_area
        role.id_subarea = subarea.id_subarea
    session.flush()
    return sync_agenda_from_master(session)


def sync_agenda_from_master(session):
    row = session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row and row.datos_json else {}
    if not isinstance(data.get('asignacionesCatalogo'), list):
        data['asignacionesCatalogo'] = []
    old_sedes = {str(item.get('id')): item for item in data.get('sedes', []) if isinstance(item, dict)}
    data['sedes'] = [{
        **({'mesas': 0, 'observaciones': '', 'minimosPorArea': {}, 'estado': 'activo'} | old_sedes.get(str(sede.id_sede), {})),
        'id': sede.id_sede,
        'nombre': sede.nombre_sede,
        'estado': 'activo',
    } for sede in Sede.query.order_by(Sede.id_sede).all()]
    areas = [{'id': area.id_area, 'nombre': area.nombre_area, 'nombreNormalizado': area.nombre_normalizado or catalog_key(area.nombre_area),
              'estado': 'activo' if area.activo else 'inactivo'} for area in Area.query.order_by(Area.id_area).all()]
    subareas = [{'id': subarea.id_subarea, 'nombre': subarea.nombre_subarea, 'areaId': subarea.id_area,
                 'nombreNormalizado': subarea.nombre_normalizado or catalog_key(subarea.nombre_subarea),
                 'tipoSubarea': subarea.tipo_subarea or 'ambos',
                 'estado': 'activo' if subarea.activo else 'inactivo'}
                for subarea in Subarea.query.order_by(Subarea.id_subarea).all()]
    user_counts = {}
    for row_uid, row_rid in session.query(Usuario.id_usuario, Usuario.id_rol).all():
        if row_rid:
            user_counts[row_rid] = user_counts.get(row_rid, 0) + 1
    worker_counts = {}
    for worker in data.get('trabajadores', []):
        if not isinstance(worker, dict):
            continue
        for cid in (worker.get('cargos') or []):
            if str(cid).isdigit():
                key_cid = int(cid)
                worker_counts[key_cid] = worker_counts.get(key_cid, 0) + 1
    cargos = [
        serialize_role_cargo(role, session, worker_counts=worker_counts, user_counts=user_counts)
        for role in Rol.query.order_by(Rol.id_rol).all()
    ]
    data['areas'] = areas
    data['subareas'] = subareas
    data['cargos'] = cargos

    # Mantener `asignacionesCatalogo` alineado con `areas_sede`/`subareas_sede` cuando la sede
    # tiene vínculos SQL explícitos (sin borrar asignaciones heredadas de sedes aún sin migrar).
    sql_areas_by_sede = {}
    for link in AreaSede.query.all():
        sql_areas_by_sede.setdefault(int(link.id_sede), set()).add(int(link.id_area))
    sql_subs_by_sede = {}
    for link in SubareaSede.query.filter_by(activo=True).all():
        sql_subs_by_sede.setdefault(int(link.id_sede), set()).add(int(link.id_subarea))
        sql_areas_by_sede.setdefault(int(link.id_sede), set()).add(int(link.id_area))
    if sql_areas_by_sede or sql_subs_by_sede:
        configured_sedes = set(sql_areas_by_sede) | set(sql_subs_by_sede)
        existing_assignments = data.get('asignacionesCatalogo', [])
        seen_sedes = set()
        for assignment in existing_assignments:
            if not isinstance(assignment, dict) or not str(assignment.get('sedeId')).isdigit():
                continue
            sid = int(assignment['sedeId'])
            if sid not in configured_sedes:
                continue
            seen_sedes.add(sid)
            area_ids = sorted(sql_areas_by_sede.get(sid, set()))
            sub_ids = sorted(sql_subs_by_sede.get(sid, set()))
            allowed_sub_set = set(sub_ids)
            assignment['areaIds'] = area_ids
            assignment['subareaIds'] = sub_ids
            old_puestos = assignment.get('puestos') if isinstance(assignment.get('puestos'), list) else []
            kept = [p for p in old_puestos if isinstance(p, dict) and str(p.get('subareaId')).isdigit() and int(p['subareaId']) in allowed_sub_set]
            kept_ids = {int(p['subareaId']) for p in kept}
            for idx, sub_id in enumerate(sub_ids, start=len(kept) + 1):
                if sub_id not in kept_ids:
                    kept.append({'subareaId': sub_id, 'prioridad': idx, 'minimoNormal': 0, 'minimoRush': 1})
            assignment['puestos'] = kept
        # Para sedes con vínculos SQL que aún no tenían entrada en `asignacionesCatalogo`
        missing_sedes = sorted(configured_sedes - seen_sedes)
        if missing_sedes:
            turnos = data.get('turnos') if isinstance(data.get('turnos'), list) else []
            turno_ids = [t.get('id_global') or t.get('id') for t in turnos if isinstance(t, dict) and t.get('estado', 'activo') != 'inactivo']
            if not turno_ids:
                from database import Turno
                turno_ids = [t.id_turno for t in Turno.query.order_by(Turno.id_turno).all() if t.id_turno != 'NA'] or ['MANANA']
            for sid in missing_sedes:
                area_ids = sorted(sql_areas_by_sede.get(sid, set()))
                sub_ids = sorted(sql_subs_by_sede.get(sid, set()))
                for tid in turno_ids:
                    existing_assignments.append({
                        'id': f'asig_sql_{sid}_{tid}',
                        'sedeId': sid,
                        'turnoId': tid,
                        'areaIds': area_ids,
                        'subareaIds': sub_ids,
                        'puestos': [{'subareaId': sub_id, 'prioridad': idx, 'minimoNormal': 0, 'minimoRush': 1} for idx, sub_id in enumerate(sub_ids, start=1)],
                    })
        data['asignacionesCatalogo'] = existing_assignments

    for worker in data.get('trabajadores', []):
        role_id = worker.get('roleId')
        role = session.get(Rol, role_id) if role_id else None
        if not role and worker.get('usuarioId'):
            user = session.get(Usuario, worker['usuarioId'])
            role = user.rol if user else None
        if role:
            worker['roleId'] = role.id_rol
            worker['areaId'] = role.id_area
            worker['cargos'] = [role.id_cargo or role.id_rol]
            chosen = session.get(Subarea, worker.get('subareaId')) if worker.get('subareaId') else None
            if chosen and chosen.id_area == role.id_area:
                worker['subareaId'] = chosen.id_subarea
            else:
                worker['subareaId'] = role.id_subarea
            if worker.get('usuarioId'):
                user = session.get(Usuario, worker['usuarioId'])
                if user:
                    subarea = session.get(Subarea, role.id_subarea)
                    user.subarea = subarea.nombre_subarea if subarea else None

    data['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(data, ensure_ascii=False)
    if row:
        row.datos_json = encoded
    else:
        session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded))
    return data


def sync_master_from_agenda(session, data):
    """Actualiza Rol/Area/Subarea desde un parche guardado en Cargos y areas."""
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get('asignacionesCatalogo'), list):
        data['asignacionesCatalogo'] = []
    old_sedes = {str(item.get('id')): item for item in data.get('sedes', []) if isinstance(item, dict)}
    areas = {}
    subareas = {}
    for item in data.get('areas', []):
        if not isinstance(item, dict):
            continue
        area_id = item.get('id')
        key = catalog_key(item.get('nombre'))
        if isinstance(area_id, int):
            existing = session.get(Area, area_id)
            if existing:
                name = str(item.get('nombre', '')).strip()
                if name:
                    owner = next((other for other in Area.query.all()
                                  if other.id_area != existing.id_area
                                  and (other.nombre_normalizado or catalog_key(other.nombre_area)) == key), None)
                    if owner:
                        for role in Rol.query.filter_by(id_area=existing.id_area).all():
                            role.id_area = owner.id_area
                        session.execute(update(Subarea).where(Subarea.id_area == existing.id_area).values(id_area=owner.id_area))
                        session.delete(existing)
                        existing = owner
                    else:
                        old_name = existing.nombre_area
                        old_key = catalog_key(old_name)
                        existing.nombre_area = name
                        existing.nombre_normalizado = key
                        for product in session.query(Producto).all():
                            if product.area == old_name or catalog_key(product.area) == old_key:
                                product.area = name
                        for detail in session.query(DetallePedido).filter(DetallePedido.area_destino.isnot(None)).all():
                            if detail.area_destino == old_name or catalog_key(detail.area_destino) == old_key:
                                detail.area_destino = name
                        for template in session.query(PlantillaChecklistItem).filter(PlantillaChecklistItem.area.isnot(None)).all():
                            if template.area == old_name or catalog_key(template.area) == old_key:
                                template.area = name
                        for merma in session.query(Merma).filter(Merma.area.isnot(None)).all():
                            if merma.area == old_name or catalog_key(merma.area) == old_key:
                                merma.area = name
                        for inv in session.query(InventarioSede).filter(
                            (InventarioSede.id_area_sede == existing.id_area) | InventarioSede.area.isnot(None)
                        ).all():
                            if inv.id_area_sede == existing.id_area or inv.area == old_name or catalog_key(inv.area) == old_key:
                                inv.area = name
                                inv.id_area_sede = existing.id_area
                existing.activo = item.get('estado', 'activo') != 'inactivo'
                areas[int(existing.id_area)] = {**item, 'id': existing.id_area}
                continue
        owner = next((other for other in Area.query.all()
                      if (other.nombre_normalizado or catalog_key(other.nombre_area)) == key), None)
        if owner:
            areas[int(owner.id_area)] = {**item, 'id': owner.id_area}
            continue
        if isinstance(area_id, int):
            area = Area(nombre_area=str(item.get('nombre', '')).strip(), nombre_normalizado=key,
                        activo=item.get('estado', 'activo') != 'inactivo')
            session.add(area)
            session.flush()
            areas[area.id_area] = {**item, 'id': area.id_area}
    for item in data.get('subareas', []):
        if not isinstance(item, dict):
            continue
        area_id = item.get('areaId')
        target_area = session.get(Area, int(area_id)) if isinstance(area_id, int) else None
        if not target_area:
            continue
        subarea_id = item.get('id')
        key = catalog_key(item.get('nombre'))
        if isinstance(subarea_id, int):
            existing = session.get(Subarea, subarea_id)
            if existing:
                name = str(item.get('nombre', '')).strip()
                if name:
                    owner = next((other for other in Subarea.query.filter_by(id_area=target_area.id_area).all()
                                  if other.id_subarea != existing.id_subarea
                                  and (other.nombre_normalizado or catalog_key(other.nombre_subarea)) == key), None)
                    if owner:
                        for role in Rol.query.filter_by(id_subarea=existing.id_subarea).all():
                            role.id_subarea = owner.id_subarea
                        session.execute(update(Usuario).where(Usuario.subarea == existing.nombre_subarea).values(subarea=owner.nombre_subarea))
                        session.delete(existing)
                        existing = owner
                    else:
                        old_name = existing.nombre_subarea
                        old_key = catalog_key(old_name)
                        existing.nombre_subarea = name
                        existing.nombre_normalizado = key
                        existing.id_area = target_area.id_area
                        for product in session.query(Producto).all():
                            if product.subarea == old_name or catalog_key(product.subarea) == old_key:
                                product.subarea = name
                        for inv in session.query(InventarioSede).filter(
                            (InventarioSede.id_subarea_sede == existing.id_subarea) | InventarioSede.subarea.isnot(None)
                        ).all():
                            if inv.id_subarea_sede == existing.id_subarea or inv.subarea == old_name or catalog_key(inv.subarea) == old_key:
                                inv.subarea = name
                                inv.id_subarea_sede = existing.id_subarea
                        session.execute(update(Usuario).where(Usuario.subarea == old_name).values(subarea=name))
                if item.get('tipoSubarea') in {'fisica', 'puesto', 'ambos'}:
                    existing.tipo_subarea = item['tipoSubarea']
                existing.activo = item.get('estado', 'activo') != 'inactivo'
                subareas[int(existing.id_subarea)] = {**item, 'id': existing.id_subarea, 'areaId': target_area.id_area}
                continue
        owner = next((other for other in Subarea.query.filter_by(id_area=target_area.id_area).all()
                      if (other.nombre_normalizado or catalog_key(other.nombre_subarea)) == key), None)
        if owner:
            subareas[int(owner.id_subarea)] = {**item, 'id': owner.id_subarea, 'areaId': target_area.id_area}
            continue
        if isinstance(subarea_id, int):
            subarea = Subarea(id_area=target_area.id_area,
                              nombre_subarea=str(item.get('nombre', '')).strip(),
                              nombre_normalizado=key,
                              tipo_subarea=item.get('tipoSubarea') if item.get('tipoSubarea') in {'fisica', 'puesto', 'ambos'} else 'ambos',
                              activo=item.get('estado', 'activo') != 'inactivo')
            session.add(subarea)
            session.flush()
            subareas[subarea.id_subarea] = {**item, 'id': subarea.id_subarea, 'areaId': target_area.id_area}
    cargos = {int(item['id']): item for item in data.get('cargos', []) if isinstance(item, dict) and isinstance(item.get('id'), int)}

    for area_id, item in areas.items():
        area = session.get(Area, area_id)
        if area and str(item.get('nombre', '')).strip():
            name = str(item['nombre']).strip()
            key = catalog_key(name)
            owner = next((other for other in Area.query.all()
                          if other.id_area != area.id_area and other.nombre_normalizado == key), None)
            if owner:
                for role in Rol.query.filter_by(id_area=area.id_area).all():
                    role.id_area = owner.id_area
                for subarea in Subarea.query.filter_by(id_area=area.id_area).all():
                    subarea.id_area = owner.id_area
                session.delete(area)
                area = owner
            else:
                area.nombre_area = name
            area.nombre_normalizado = key
            area.activo = item.get('estado', 'activo') != 'inactivo'

    for subarea_id, item in subareas.items():
        subarea = session.get(Subarea, subarea_id)
        if subarea and str(item.get('nombre', '')).strip():
            name = str(item['nombre']).strip()
            target_area_id = int(item.get('areaId') or subarea.id_area)
            if not session.get(Area, target_area_id):
                raise ValueError('Subarea sin area valida')
            key = catalog_key(name)
            owner = next((other for other in Subarea.query.all()
                          if other.id_subarea != subarea.id_subarea
                          and other.id_area == target_area_id
                          and (other.nombre_normalizado or catalog_key(other.nombre_subarea)) == key), None)
            if owner:
                for role in Rol.query.filter_by(id_subarea=subarea.id_subarea).all():
                    role.id_subarea = owner.id_subarea
                session.delete(subarea)
                subarea = owner
            else:
                subarea.nombre_subarea = name
                subarea.id_area = target_area_id
            subarea.nombre_normalizado = key
            subarea.activo = item.get('estado', 'activo') != 'inactivo'

    for cargo_id, item in cargos.items():
        role_id = item.get('roleId')
        role = session.get(Rol, int(role_id)) if role_id is not None else None
        if not role:
            role = next((r for r in Rol.query.all() if r.id_cargo == cargo_id), None)
        name = re.sub(r'\s+', ' ', str(item.get('nombre', '')).strip())
        if not role:
            if not name:
                continue
            duplicate = find_duplicate_role(session, name)
            if duplicate:
                raise RoleCargoConflictError(f'Ya existe un Rol / Cargo equivalente: "{duplicate.nombre_mostrar or duplicate.nombre_rol}".')
            raw_area_id = item.get('areaId')
            target_area = session.get(Area, int(raw_area_id)) if raw_area_id is not None else None
            if not target_area:
                raise ValueError('El cargo requiere un área válida.')
            target_subarea = _ensure_subarea_for_area(session, target_area, item.get('subareaId'))
            activo = str(item.get('estado', 'activo')).strip().lower() != 'inactivo'
            slug = _unique_role_slug(session, name)
            role = Rol(
                nombre_rol=slug,
                nombre_mostrar=name[:50],
                nombre_normalizado=catalog_key(name),
                descripcion=str(item.get('descripcion') or '').strip()[:255],
                activo=activo,
                id_area=target_area.id_area,
                id_subarea=target_subarea.id_subarea,
            )
            session.add(role)
            session.flush()
            role.id_cargo = cargo_id if not Rol.query.filter_by(id_cargo=cargo_id).first() else _next_cargo_id(session)
            continue
        if name:
            duplicate = find_duplicate_role(session, name, exclude_role_id=role.id_rol)
            if duplicate:
                raise RoleCargoConflictError(f'Ya existe un Rol / Cargo equivalente: "{duplicate.nombre_mostrar or duplicate.nombre_rol}".')
            role.nombre_mostrar = name[:50]
            role.nombre_normalizado = catalog_key(name)
        if 'descripcion' in item:
            role.descripcion = str(item.get('descripcion') or '').strip()[:255]
        if 'estado' in item or 'activo' in item:
            desired_active = (
                bool(item['activo']) if 'activo' in item and isinstance(item['activo'], bool)
                else str(item.get('estado', 'activo')).strip().lower() != 'inactivo'
            )
            role.activo = True if role.nombre_rol in SYSTEM_ROLE_SLUGS else desired_active
        role.id_cargo = cargo_id
        if item.get('areaId') is not None:
            target_area = session.get(Area, int(item['areaId']))
            if target_area:
                role.id_area = target_area.id_area
        if item.get('subareaId') is not None:
            target_subarea = session.get(Subarea, int(item['subareaId']))
            if target_subarea and target_subarea.id_area == role.id_area:
                role.id_subarea = target_subarea.id_subarea
        subarea = session.get(Subarea, role.id_subarea)
        session.execute(update(Usuario).where(Usuario.id_rol == role.id_rol).values(
            subarea=subarea.nombre_subarea if subarea else None
        ))

        for product in session.query(Producto).all():
            area = next((a for a in Area.query.all()
                         if catalog_key(a.nombre_area) == catalog_key(product.area)), None)
            if area:
                product.area = area.nombre_area
            subarea = next((s for s in Subarea.query.all()
                            if s.area and catalog_key(s.area.nombre_area) == catalog_key(product.area)
                            and catalog_key(s.nombre_subarea) == catalog_key(product.subarea)), None)
            if subarea:
                product.subarea = subarea.nombre_subarea

    propagate_catalog_names(session)
    sync_agenda_assignments_to_subareas_sede(session, data)
    data['areas'] = [{'id': area.id_area, 'nombre': area.nombre_area,
                      'nombreNormalizado': area.nombre_normalizado or catalog_key(area.nombre_area),
                      'estado': 'activo' if area.activo else 'inactivo'}
                     for area in Area.query.order_by(Area.id_area).all()]
    data['subareas'] = [{'id': subarea.id_subarea, 'nombre': subarea.nombre_subarea, 'areaId': subarea.id_area,
                         'nombreNormalizado': subarea.nombre_normalizado or catalog_key(subarea.nombre_subarea),
                         'tipoSubarea': subarea.tipo_subarea or 'ambos',
                         'estado': 'activo' if subarea.activo else 'inactivo'}
                        for subarea in Subarea.query.order_by(Subarea.id_subarea).all()]
    user_counts = {}
    for row_uid, row_rid in session.query(Usuario.id_usuario, Usuario.id_rol).all():
        if row_rid:
            user_counts[row_rid] = user_counts.get(row_rid, 0) + 1
    worker_counts = {}
    for worker in data.get('trabajadores', []):
        if not isinstance(worker, dict):
            continue
        for cid in (worker.get('cargos') or []):
            if str(cid).isdigit():
                key_cid = int(cid)
                worker_counts[key_cid] = worker_counts.get(key_cid, 0) + 1
    data['cargos'] = [
        serialize_role_cargo(role, session, worker_counts=worker_counts, user_counts=user_counts)
        for role in Rol.query.order_by(Rol.id_rol).all()
    ]
    for worker in data.get('trabajadores', []):
        subarea_id = worker.get('subareaId')
        subarea = session.get(Subarea, subarea_id) if subarea_id else None
        area_id = worker.get('areaId')
        role_id = worker.get('roleId')
        role = session.get(Rol, role_id) if role_id else None
        if role:
            master_subarea = session.get(Subarea, role.id_subarea)
            if master_subarea:
                worker['areaId'] = role.id_area
                worker['subareaId'] = master_subarea.id_subarea
                if worker.get('usuarioId'):
                    session.execute(update(Usuario).where(Usuario.id_usuario == worker['usuarioId']).values(subarea=master_subarea.nombre_subarea))
        elif subarea and subarea.id_area == area_id:
            if worker.get('usuarioId'):
                session.execute(update(Usuario).where(Usuario.id_usuario == worker['usuarioId']).values(subarea=subarea.nombre_subarea))
    data['sedes'] = [{
        **old_sedes.get(str(sede.id_sede), {'mesas': 0, 'observaciones': '', 'minimosPorArea': {}, 'estado': 'activo'}),
        'id': sede.id_sede,
        'nombre': sede.nombre_sede,
        'estado': 'activo',
    } for sede in Sede.query.order_by(Sede.id_sede).all()]
    for worker in data.get('trabajadores', []):
        role = session.get(Rol, worker.get('roleId')) if worker.get('roleId') else None
        if not role and worker.get('usuarioId'):
            user = session.get(Usuario, worker['usuarioId'])
            role = user.rol if user else None
        if role:
            worker['roleId'] = role.id_rol
            worker['areaId'] = role.id_area
            worker['subareaId'] = role.id_subarea
            worker['cargos'] = [role.id_cargo or role.id_rol]
    return data
