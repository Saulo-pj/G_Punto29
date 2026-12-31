"""Pedido Maestro: dominio y persistencia aditiva, sin modificar inventarios histÃ³ricos."""
import json
import math
import unicodedata
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from io import BytesIO
from decimal import Decimal, ROUND_CEILING

from flask import abort
from sqlalchemy import UniqueConstraint
from database import db, Producto, InventarioSede, Sede, AgendaPersistencia, Area, AreaSede, Subarea, SubareaSede
from fecha_operativa import get_fecha_operativa, hora_lima

LIMA = ZoneInfo('America/Lima')
AREAS = ('Cocina Caliente', 'Cocina Fría', 'Bar', 'Salón')
WAREHOUSE = {'admin_general', 'admin_almacen', 'admin_produccion'}
EDITORS = {'admin_general', 'admin_sala'}


class PedidoMaestro(db.Model):
    __tablename__ = 'pedidos_maestros'
    id = db.Column(db.Integer, primary_key=True)
    sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
    jornada = db.Column(db.Date, nullable=False)
    entrega = db.Column(db.Date, nullable=False)
    turno = db.Column(db.String(10), nullable=False)
    estado = db.Column(db.String(20), nullable=False, default='Borrador')
    enviado = db.Column(db.DateTime)
    emisor = db.Column(db.String(50))
    tardio = db.Column(db.Boolean, nullable=False, default=False)
    revision = db.Column(db.Integer, nullable=False, default=1)
    __mapper_args__ = {'version_id_col': revision}
    __table_args__ = (UniqueConstraint('sede', 'jornada', 'turno', name='uq_maestro_jornada'),)


class PedidoMaestroLinea(db.Model):
    __tablename__ = 'pedidos_maestros_lineas'
    id = db.Column(db.Integer, primary_key=True)
    pedido = db.Column(db.Integer, db.ForeignKey('pedidos_maestros.id'), nullable=False)
    producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'), nullable=False)
    area = db.Column(db.String(30), nullable=False)
    subarea = db.Column(db.String(80), nullable=False, default='')
    lista = db.Column(db.String(80), nullable=False, default='')
    normal = db.Column(db.Float, nullable=False, default=0)
    sabado = db.Column(db.Float, nullable=False, default=0)
    domingo = db.Column(db.Float, nullable=False, default=0)
    feriado = db.Column(db.Float, nullable=False, default=0)
    rush = db.Column(db.Float, nullable=False, default=0)
    manual_feriado = db.Column(db.Boolean, nullable=False, default=False)
    manual_rush = db.Column(db.Boolean, nullable=False, default=False)
    manual_domingo = db.Column(db.Boolean, nullable=False, default=False)
    actual = db.Column(db.Float)
    sugerido = db.Column(db.Float, nullable=False, default=0)
    final = db.Column(db.Float, nullable=False, default=0)
    objetivo = db.Column(db.Float, nullable=False, default=0)
    perfil = db.Column(db.String(20), default='normal')
    entregado = db.Column(db.Float, nullable=False, default=0)
    picking = db.Column(db.Boolean, nullable=False, default=False)
    relevo = db.Column(db.Float)
    relevo_en = db.Column(db.DateTime)
    relevo_por = db.Column(db.String(50))
    # Trazabilidad de Relevo (Día -> Noche). Columnas aditivas, opcionales.
    stock_relevo = db.Column(db.Float)
    pedido_preliminar = db.Column(db.Float)
    hubo_relevo = db.Column(db.Boolean, nullable=False, default=False)
    nota_relevo = db.Column(db.String(40))
    __table_args__ = (UniqueConstraint('pedido', 'producto', 'area', name='uq_maestro_linea'),)


class PedidoPar(db.Model):
    __tablename__ = 'pedidos_par_stock'
    id = db.Column(db.Integer, primary_key=True)
    sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
    turno = db.Column(db.String(10), nullable=False)
    producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'), nullable=False)
    area = db.Column(db.String(30), nullable=False)
    subarea = db.Column(db.String(80), nullable=False, default='')
    lista = db.Column(db.String(80), nullable=False, default='')
    normal = db.Column(db.Float, nullable=False, default=0)
    sabado = db.Column(db.Float, nullable=False, default=0)
    domingo = db.Column(db.Float, nullable=False, default=0)
    feriado = db.Column(db.Float, nullable=False, default=0)
    rush = db.Column(db.Float, nullable=False, default=0)
    manual_feriado = db.Column(db.Boolean, nullable=False, default=False)
    manual_rush = db.Column(db.Boolean, nullable=False, default=False)
    manual_domingo = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (UniqueConstraint('sede', 'turno', 'producto', 'area', name='uq_par_sede'),)


class PedidoProrroga(db.Model):
    __tablename__ = 'pedidos_prorrogas'
    id = db.Column(db.Integer, primary_key=True)
    sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
    jornada = db.Column(db.Date, nullable=False)
    turno = db.Column(db.String(10), nullable=False)
    prorroga_hasta = db.Column(db.DateTime, nullable=False)
    corte_hasta = db.Column(db.DateTime)
    autorizado_por = db.Column(db.String(50), nullable=False)
    autorizado_en = db.Column(db.DateTime, nullable=False)
    __table_args__ = (UniqueConstraint('sede', 'jornada', 'turno', name='uq_prorroga_jornada'),)


class PedidoMaestroLista(db.Model):
    __tablename__ = 'pedidos_maestros_listas'
    id = db.Column(db.Integer, primary_key=True)
    id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False, index=True)
    nombre = db.Column(db.String(80), nullable=False)
    es_personalizada = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    __table_args__ = (UniqueConstraint('id_sede', 'nombre', name='uq_maestro_lista_sede_nombre'),)


def now_lima():
    return datetime.now(LIMA)


def getFechaOperativa(now=None):
    now = hora_lima(now or now_lima())
    madrugada = now.hour < 2
    jornada = get_fecha_operativa(now)
    return {'jornada': jornada, 'entrega': jornada + timedelta(days=1), 'madrugada': madrugada}


def fecha_entrega_default(warehouse=False):
    """Fecha de entrega por defecto según la vista.

    /pedidos (Almacén / Producción) trabaja con la entrega del mismo día real de Lima;
    /checklist (Sede) prepara con calma la entrega del día siguiente.
    """
    if warehouse:
        return now_lima().date()
    return getFechaOperativa()['entrega']


def turno_inicial(user):
    """Turno asignado al usuario, sin limitar el selector de la interfaz."""
    turno = (user.turno_nombre or '').lower() if user.id_turno else ''
    codigo = (user.id_turno or '').lower()
    return 'noche' if 'noche' in turno or codigo in {'n', 'noche'} else 'dia'



def fuera_de_corte(jornada, turno, now=None):
    now = now or now_lima()
    if now.tzinfo:
        now = now.astimezone(LIMA).replace(tzinfo=None)
    corte = datetime.combine(jornada, time(17, 30)) if turno == 'dia' else datetime.combine(jornada + timedelta(days=1), time(1))
    return now > corte


def ventana_pedido(sede, jornada, turno, now=None):
    if turno not in {'dia', 'noche'}:
        raise ValueError('Turno invÃ¡lido.')
    now = hora_lima(now or now_lima()).replace(tzinfo=None)
    day = jornada if turno == 'dia' else jornada + timedelta(days=1)
    default_corte = datetime.combine(day, time(17, 30) if turno == 'dia' else time(1))
    extension = PedidoProrroga.query.filter_by(sede=sede, jornada=jornada, turno=turno).first()
    corte = extension.corte_hasta if extension and extension.corte_hasta else default_corte
    bloqueo = corte + timedelta(minutes=30)
    limite = max(bloqueo, extension.prorroga_hasta) if extension and extension.prorroga_hasta else bloqueo
    key = 'abierto' if now < corte else 'prorroga' if now < limite else 'bloqueado'
    etiqueta = (f'Abierto · Límite {corte.strftime("%H:%M")}' if key == 'abierto' else
                f'Prórroga · Cierra {limite.strftime("%H:%M")}' if key == 'prorroga' else
                f'Bloqueado · {limite.strftime("%H:%M")}')
    return dict(key=key, estado={'abierto':'Abierto', 'prorroga':'PrÃ³rroga', 'bloqueado':'Bloqueado'}[key], etiqueta=etiqueta,
                corte=corte.isoformat(), limite=limite.isoformat(),
                prorroga_hasta=extension.prorroga_hasta.isoformat() if extension and extension.prorroga_hasta else None,
                servidor=now.isoformat())


def assert_window(user, sede, jornada, turno):
    assert_site(user, sede)
    if user.rol_nombre != 'admin_general' and ventana_pedido(sede, jornada, turno)['key'] == 'bloqueado':
        abort(403, 'Plazo bloqueado. Solicita una extensiÃ³n al Administrador General.')


def extend_deadline(user, sede, jornada, turno, horas, corte=None):
    if user.rol_nombre != 'admin_general':
        abort(403)
    assert_site(user, sede)
    hours = number(horas)
    if not 0 < hours <= 24:
        raise ValueError('La extensiÃ³n debe ser mayor a 0 y de hasta 24 horas.')
    now = hora_lima(now_lima()).replace(tzinfo=None)
    row = PedidoProrroga.query.filter_by(sede=sede, jornada=jornada, turno=turno).with_for_update().first()
    if row is None:
        row = PedidoProrroga(sede=sede, jornada=jornada, turno=turno, prorroga_hasta=now,
                             autorizado_por=user.id_usuario, autorizado_en=now)
        db.session.add(row)
    if corte:
        day = jornada if turno == 'dia' else jornada + timedelta(days=1)
        row.corte_hasta = datetime.combine(day, time.fromisoformat(str(corte)))
    row.autorizado_por, row.autorizado_en = user.id_usuario, now
    current = ventana_pedido(sede, jornada, turno)
    row.prorroga_hasta = max(now, datetime.fromisoformat(current['limite'])) + timedelta(hours=hours)
    db.session.flush()
    return ventana_pedido(sede, jornada, turno)


def enabled_areas(sede):
    """Pestañas visibles según subáreas físicas vinculadas a la sede."""
    names = set()
    for link in SubareaSede.query.filter_by(id_sede=sede, activo=True).all():
        area, child = db.session.get(Area, link.id_area), db.session.get(Subarea, link.id_subarea)
        if area and area.activo and child and child.activo and child.id_area == area.id_area and child.tipo_subarea in {'fisica', 'ambos'}:
            mapped = checklist_tab(area.nombre_area, child.nombre_subarea)
            if mapped:
                names.add(mapped)
    return [area for area in AREAS if area in names]


# La fila superior del Checklist usa nombres de subáreas físicas.
# COCINA CALIENTE -> Cocina/Cocina Caliente; COCINA FRIA -> Cocina/Cocina Fría;
# BAR/BARRA -> Sala/Barra; SALON/SALA -> Sala/Salón.
CHECKLIST_SUBAREA_ALIASES = {
    'COCINA CALIENTE': AREAS[0], 'COCINA FRIA': AREAS[1],
    'BAR': AREAS[2], 'BARRA': AREAS[2],
    'SALON': AREAS[3], 'SALA': AREAS[3],
}


def checklist_tab(parent, child):
    """Identifica la pestaña usando también el área padre; evita duplicados de Cocina."""
    parent_key, child_key = normalize(parent), normalize(child)
    tab = CHECKLIST_SUBAREA_ALIASES.get(child_key)
    if tab in AREAS[:2] and parent_key in {'COCINA', 'COCINA CALIENTE', 'COCINA FRIA'}:
        return tab
    if tab == AREAS[2] and parent_key in {'BAR', 'BARRA', 'SALA', 'SALON', 'SALA SALON'}:
        return tab
    if tab == AREAS[3] and parent_key in {'SALA', 'SALON', 'SALA SALON'}:
        return tab
    return None


def checklist_alias(value):
    key = normalize(value or '')
    if key in {'BAR', 'BARRA'}:
        return 'BAR'
    if key in {'SALA', 'SALON', 'SALA SALON'}:
        return 'SALON'
    return key


def destination_area_matches(value, option):
    key = normalize(value or '')
    if key in {'BAR', 'BARRA', 'SALON'}:
        return checklist_alias(key) == checklist_alias(option['tab'])
    return checklist_alias(key) in {checklist_alias(option['tab']), checklist_alias(option['area'])}


def site_area_options(sede):
    links = SubareaSede.query.filter_by(id_sede=sede, activo=True).all()
    result = []
    enabled = set(enabled_areas(sede))
    for link in links:
        area, sub = db.session.get(Area, link.id_area), db.session.get(Subarea, link.id_subarea)
        if not area or not sub or not area.activo or not sub.activo or sub.id_area != area.id_area or sub.tipo_subarea not in {'fisica', 'ambos'}:
            continue
        label = checklist_tab(area.nombre_area, sub.nombre_subarea)
        if not label or label not in enabled:
            continue
        result.append({'area': area.nombre_area, 'subarea': sub.nombre_subarea, 'tab': label})
    canonical = {row['tab'] for row in result if normalize(row['area']) == 'SALA SALON'}
    result = [row for row in result if row['tab'] not in AREAS[2:]
              or row['tab'] not in canonical or normalize(row['area']) == 'SALA SALON']
    return result


def configured_destination(sede, area, subarea):
    return resolve_destination(sede, area, subarea)


def resolve_destination(sede, area, subarea):
    area_key, sub_key = normalize(area or ''), normalize(subarea or '')
    matches = [x for x in site_area_options(sede)
               if destination_area_matches(area_key, x)
               and (not sub_key or checklist_alias(sub_key) == checklist_alias(x['subarea']))]
    if len(matches) != 1:
        raise ValueError('Elige un área y una subárea vinculadas a esta sede.')
    return matches[0]['tab'], matches[0]['subarea']


def consolidate_subareas():
    """Conserva IDs usados en historial y unifica los vínculos activos."""
    areas = {normalize(x.nombre_area): x for x in Area.query.all()}
    if areas.get('SALA'):
        areas['SALA'].nombre_area = 'Sala'
    for legacy_key, parent_key, child_keys in (
        ('COCINA FRIA', 'COCINA', ('COCINA FRIA',)),
        ('BAR', 'SALA', ('BARRA', 'BAR')),
        ('SALON', 'SALA', ('SALON', 'SALA')),
    ):
        legacy, parent = areas.get(legacy_key), areas.get(parent_key)
        if not legacy or not parent or legacy.id_area == parent.id_area:
            continue
        canonical = next((s for s in Subarea.query.filter_by(id_area=parent.id_area).all()
                          if normalize(s.nombre_subarea) in child_keys), None)
        if canonical is None:
            continue
        canonical.activo = True
        for duplicate in Subarea.query.filter_by(id_area=legacy.id_area).all():
            if normalize(duplicate.nombre_subarea) not in child_keys:
                continue
            for link in SubareaSede.query.filter_by(id_subarea=duplicate.id_subarea).all():
                if link.activo:
                    if not db.session.get(AreaSede, (link.id_sede, parent.id_area)):
                        db.session.add(AreaSede(id_sede=link.id_sede, id_area=parent.id_area))
                    target = db.session.get(SubareaSede, (link.id_sede, parent.id_area, canonical.id_subarea))
                    if target:
                        target.activo = True
                    else:
                        db.session.add(SubareaSede(id_sede=link.id_sede, id_area=parent.id_area,
                                                   id_subarea=canonical.id_subarea, activo=True))
                link.activo = False
            PedidoPar.query.filter_by(subarea=duplicate.nombre_subarea).update({'subarea': canonical.nombre_subarea}, synchronize_session=False)
            drafts = db.session.query(PedidoMaestro.id).filter_by(estado='Borrador')
            PedidoMaestroLinea.query.filter(PedidoMaestroLinea.pedido.in_(drafts),
                                            PedidoMaestroLinea.subarea == duplicate.nombre_subarea).update(
                                                {'subarea': canonical.nombre_subarea}, synchronize_session=False)
            duplicate.activo = False
        if not any(x.activo for x in Subarea.query.filter_by(id_area=legacy.id_area).all()):
            legacy.activo = False
    canonical_names = {'COCINA CALIENTE': 'Cocina Caliente', 'COCINA FRIA': 'Cocina Fría',
                       'BARRA': 'Barra', 'BAR': 'Barra', 'SALA': 'Salón', 'SALON': 'Salón'}
    for sub in Subarea.query.filter_by(activo=True).all():
        parent = db.session.get(Area, sub.id_area)
        key = normalize(sub.nombre_subarea)
        if parent and normalize(parent.nombre_area) in {'COCINA', 'SALA'} and key in canonical_names:
            sub.nombre_subarea = canonical_names[key]
            sub.nombre_normalizado = normalize(sub.nombre_subarea)
    groups = {}
    for sub in Subarea.query.order_by(Subarea.id_subarea).all():
        groups.setdefault((sub.id_area, normalize(sub.nombre_subarea)), []).append(sub)
    for variants in groups.values():
        if len(variants) < 2:
            continue
        canonical = next((x for x in variants if x.activo and '_' not in x.nombre_subarea and x.nombre_subarea == x.nombre_subarea.title()), variants[0])
        canonical.activo = True
        canonical.nombre_normalizado = normalize(canonical.nombre_subarea)
        for duplicate in variants:
            if duplicate.id_subarea == canonical.id_subarea:
                continue
            for link in SubareaSede.query.filter_by(id_subarea=duplicate.id_subarea).all():
                if link.activo and not db.session.get(AreaSede, (link.id_sede, link.id_area)):
                    db.session.add(AreaSede(id_sede=link.id_sede, id_area=link.id_area))
                target = db.session.get(SubareaSede, (link.id_sede, link.id_area, canonical.id_subarea))
                if target:
                    target.activo = bool(target.activo or link.activo)
                else:
                    db.session.add(SubareaSede(id_sede=link.id_sede, id_area=link.id_area,
                                               id_subarea=canonical.id_subarea, activo=link.activo))
                link.activo = False
            PedidoPar.query.filter_by(subarea=duplicate.nombre_subarea).update({'subarea': canonical.nombre_subarea}, synchronize_session=False)
            draft_ids = db.session.query(PedidoMaestro.id).filter_by(estado='Borrador')
            PedidoMaestroLinea.query.filter(PedidoMaestroLinea.pedido.in_(draft_ids),
                                            PedidoMaestroLinea.subarea == duplicate.nombre_subarea).update(
                                                {'subarea': canonical.nombre_subarea}, synchronize_session=False)
            duplicate.activo = False
    for par in PedidoPar.query.all():
        try:
            _, canonical_name = resolve_destination(par.sede, par.area, par.subarea)
        except ValueError:
            try:
                _, canonical_name = resolve_destination(par.sede, par.area, '')
            except ValueError:
                continue
        par.subarea = canonical_name
    for line, order in db.session.query(PedidoMaestroLinea, PedidoMaestro).join(
            PedidoMaestro, PedidoMaestro.id == PedidoMaestroLinea.pedido).filter(
                PedidoMaestro.estado == 'Borrador').all():
        try:
            _, canonical_name = resolve_destination(order.sede, line.area, line.subarea)
        except ValueError:
            try:
                _, canonical_name = resolve_destination(order.sede, line.area, '')
            except ValueError:
                continue
        line.subarea = canonical_name
    # Las pestañas estándar se derivan del vínculo físico, no de `lista`.
    PedidoPar.query.filter(PedidoPar.lista.in_(AREAS)).update({'lista': ''}, synchronize_session=False)
    draft_ids = db.session.query(PedidoMaestro.id).filter_by(estado='Borrador')
    PedidoMaestroLinea.query.filter(PedidoMaestroLinea.pedido.in_(draft_ids),
                                    PedidoMaestroLinea.lista.in_(AREAS)).update(
                                        {'lista': ''}, synchronize_session=False)


def number(value):
    if value is None or isinstance(value, bool) or str(value).strip() == '':
        raise ValueError('Stock y cantidades son obligatorios.')
    value = float(value)
    if not math.isfinite(value) or value < 0 or value > 1000000:
        raise ValueError('Usa cantidades entre 0 y 1000000.')
    return value


def stock_sugerido(par, actual, multiplicador=1):
    """Sugerido Auto = máximo entre 0 y (Stock Par del día − Stock Actual).

    El multiplicador se conserva por compatibilidad de firma, pero el Stock Par
    del día ya viene por perfil, así que no se vuelve a escalar.
    """
    return max(0, number(par) - number(actual))


def target_stock(par, factor):
    return int((Decimal(str(number(par))) * Decimal(str(factor))).to_integral_value(rounding=ROUND_CEILING))


def envio_ajustado(objetivo, stock):
    return max(0, number(objetivo) - number(stock))


def campo_par(entrega):
    """Stock Par aplicable al día de entrega: normal en semana, sábado o domingo."""
    if entrega.weekday() == 5:
        return 'sabado'
    if entrega.weekday() == 6:
        return 'domingo'
    return 'normal'


def par_dia(line, entrega):
    return getattr(line, campo_par(entrega))


def par_perfil(line, entrega, sede):
    kind, _ = profile(entrega, sede)
    return getattr(line, kind if kind in {'normal', 'feriado', 'rush', 'domingo'} else 'normal')


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKD', str(value).replace('_', ' ').replace('-', ' ').replace('/', ' ')).encode('ascii', 'ignore').decode().upper().split())


def canonical_products():
    """Alias no destructivos de los dos duplicados conocidos; conserva IDs e historial."""
    groups, aliases = {}, {}
    for p in Producto.query.order_by(Producto.id_producto).all():
        name = normalize(p.nombre_producto)
        if name in {'PESCADO FILETE 180G', 'ZUKO DE NARANJA'}:
            key = (name, normalize(p.unidad or ''))
            groups.setdefault(key, p.id_producto)
            aliases[p.id_producto] = groups[key]
    return aliases


def profile(day, sede):
    from horarios_service import seed_peru_special_dates
    row = db.session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row else {}
    seed_peru_special_dates(data)
    matches = [x for x in data.get('fechasEspeciales', []) if x.get('fecha') == day.isoformat()
               and (x.get('sedeId') in (None, '', 'all') or str(x.get('sedeId')) == str(sede))]
    specific = [x for x in matches if str(x.get('sedeId')) == str(sede)]
    matches = specific or matches
    factors = {'normal': 1, 'feriado': 1.20, 'rush': 1.30, 'domingo': 1.35}
    kind = max((x.get('tipo', 'normal') for x in matches), key=lambda k: factors.get(k, 1), default='normal')
    return kind, factors.get(kind, 1)


def delivery_event(day, sede):
    row = db.session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row else {}
    from horarios_service import seed_peru_special_dates
    seed_peru_special_dates(data)
    matches = [x for x in data.get('fechasEspeciales', []) if x.get('fecha') == day.isoformat()
               and (x.get('sedeId') in (None, '', 'all') or str(x.get('sedeId')) == str(sede))]
    specific = [x for x in matches if str(x.get('sedeId')) == str(sede)]
    return (specific or matches)


def site_increments(sede):
    row = db.session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row else {}
    values = data.get('pedidoParIncrementos', {}).get(str(sede), {})
    return {key: values.get(key, default) for key, default in {'feriado': 4, 'rush': 2, 'domingo': 3}.items()}


def save_site_increments(sede, values):
    parsed = {key: number(values.get(key)) for key in ('feriado', 'rush', 'domingo')}
    row = db.session.get(AgendaPersistencia, 1)
    if row is None:
        row = AgendaPersistencia(id_agenda=1, datos_json='{}')
        db.session.add(row)
    data = json.loads(row.datos_json or '{}')
    data.setdefault('pedidoParIncrementos', {})[str(sede)] = parsed
    row.datos_json = json.dumps(data, ensure_ascii=False)
    return parsed


def assert_site(user, sede, warehouse=False, emit=False):
    roles = WAREHOUSE if warehouse else ({'admin_general', 'admin_sala'} if emit else EDITORS)
    if user.rol_nombre not in roles:
        abort(403)
    if not warehouse and user.rol_nombre != 'admin_general' and user.id_sede != sede:
        abort(403)
    if not db.session.get(Sede, sede):
        abort(404)


def assert_area(user, area, sede=None):
    assert_site(user, sede or user.id_sede)
    if not isinstance(area, str) or not area.strip() or len(area.strip()) > 30:
        raise ValueError('Ingresa un área de destino de hasta 30 caracteres.')


def inventory(sede):
    aliases = canonical_products()
    result = {}
    for inv, p in db.session.query(InventarioSede, Producto).join(Producto, Producto.id_producto == InventarioSede.id_producto).filter(InventarioSede.id_sede == sede, Producto.estado != 'Inactivo').all():
        key = aliases.get(p.id_producto, p.id_producto)
        row = result.setdefault(key, {'id': key, 'nombre': p.nombre_producto, 'unidad': p.unidad or '', 'categoria': p.id_area or 'Sin categorÃ­a', 'stock': 0})
        row['stock'] += inv.stock_actual or 0
    return list(result.values())


def inventory_catalog(sede):
    """Todos los productos activos asignados al inventario de una sede, sin alias ni filtros por área."""
    rows = (db.session.query(InventarioSede, Producto)
            .join(Producto, Producto.id_producto == InventarioSede.id_producto)
            .filter(InventarioSede.id_sede == sede, Producto.estado != 'Inactivo')
            .order_by(Producto.id_producto).all())
    return [{'id': product.id_producto, 'nombre': product.nombre_producto,
             'unidad': product.unidad or '', 'stock': inv.stock_actual or 0}
            for inv, product in rows]


def search_inventory(sede, query):
    """Busca directamente el inventario asignado a la sede, sin depender del pedido abierto."""
    needle = normalize(query or '')
    rows = (db.session.query(InventarioSede, Producto)
            .join(Producto, Producto.id_producto == InventarioSede.id_producto)
            .filter(InventarioSede.id_sede == sede)
            .order_by(Producto.id_producto).all())
    result = []
    for inv, product in rows:
        if needle and needle not in normalize(product.id_producto) and needle not in normalize(product.nombre_producto):
            continue
        result.append({'id': product.id_producto, 'nombre': product.nombre_producto,
                       'unidad': product.unidad or '', 'stock': inv.stock_actual or 0})
        if len(result) >= 60:
            break
    return result


def inventory_product_for_site(sede, product_id):
    """Consulta la asignación real, sin el límite visual de la búsqueda rápida."""
    product_id = str(product_id or '').strip()
    direct = db.session.get(InventarioSede, (sede, product_id))
    if direct:
        return direct.id_producto
    key = normalize(product_id)
    return next((row.id_producto for row in InventarioSede.query.filter_by(id_sede=sede).all()
                 if normalize(row.id_producto) == key), None)


def missing_inventory_message(sede, product_id):
    site = db.session.get(Sede, sede)
    site_name = site.nombre_sede if site else f'Sede {sede}'
    known = db.session.get(Producto, product_id) or next(
        (row for row in Producto.query.all() if normalize(row.id_producto) == normalize(product_id)), None)
    if known:
        return f'{known.id_producto} - {known.nombre_producto} existe en Productos, pero falta cargarlo en InventarioSede de {site_name}.'
    return f'El producto {product_id} no existe en Productos ni en el inventario de {site_name}.'


def sanear_vinculos_bar_salon():
    """Sanea solo vínculos de Sala de Sede 17/20; se puede ejecutar repetidamente."""
    from database import Turno
    parents = sorted((a for a in Area.query.filter_by(activo=True).all()
                      if normalize(a.nombre_area) in {'SALA', 'SALON', 'SALA SALON'}),
                     key=lambda a: (normalize(a.nombre_area) != 'SALA SALON', normalize(a.nombre_area) != 'SALA'))
    options = {}
    for parent in parents:
        for sub in Subarea.query.filter_by(id_area=parent.id_area, activo=True).all():
            tab = checklist_tab(parent.nombre_area, sub.nombre_subarea)
            if tab in AREAS[2:] and sub.tipo_subarea in {'fisica', 'ambos'}:
                options.setdefault(tab, (parent, sub))
    sites = [site for site in Sede.query.all()
             if normalize(site.nombre_sede) in {'SEDE 17', 'SEDE 20'}]
    changed = {'sedes': [], 'vinculos': 0, 'inventarios': 0, 'asignaciones': 0}
    agenda = db.session.get(AgendaPersistencia, 1)
    data = json.loads(agenda.datos_json or '{}') if agenda else {}
    assignments = data.get('asignacionesCatalogo')
    if not isinstance(assignments, list):
        assignments = []
    for site in sites:
        sid = site.id_sede
        changed['sedes'].append(site.nombre_sede)
        for parent, sub in options.values():
            if not db.session.get(AreaSede, (sid, parent.id_area)):
                db.session.add(AreaSede(id_sede=sid, id_area=parent.id_area))
                changed['vinculos'] += 1
            link = db.session.get(SubareaSede, (sid, parent.id_area, sub.id_subarea))
            if not link:
                db.session.add(SubareaSede(id_sede=sid, id_area=parent.id_area,
                                            id_subarea=sub.id_subarea, activo=True))
                changed['vinculos'] += 1
            elif not link.activo:
                link.activo = True
                changed['vinculos'] += 1
        db.session.flush()
        for inv, product in db.session.query(InventarioSede, Producto).join(
                Producto, Producto.id_producto == InventarioSede.id_producto).filter(InventarioSede.id_sede == sid).all():
            if normalize(inv.area or product.area or '').startswith('COCINA'):
                continue
            source = inv.subarea or product.subarea or inv.area or product.area
            tab = CHECKLIST_SUBAREA_ALIASES.get(normalize(source))
            if tab not in options or tab not in AREAS[2:]:
                continue
            parent, sub = options[tab]
            desired = (parent.nombre_area, sub.nombre_subarea, parent.id_area, sub.id_subarea)
            current = (inv.area, inv.subarea, inv.id_area_sede, inv.id_subarea_sede)
            if current != desired:
                inv.area, inv.subarea, inv.id_area_sede, inv.id_subarea_sede = desired
                changed['inventarios'] += 1
        area_ids = {link.id_area for link in AreaSede.query.filter_by(id_sede=sid).all()}
        sub_ids = {link.id_subarea for link in SubareaSede.query.filter_by(id_sede=sid, activo=True).all()
                   if db.session.get(Subarea, link.id_subarea).activo}
        rows = [a for a in assignments if isinstance(a, dict) and str(a.get('sedeId')) == str(sid)]
        if not rows:
            for turno in Turno.query.all():
                if turno.id_turno == 'NA':
                    continue
                row = {'id': f'asig_pedido_maestro_{sid}_{turno.id_turno}', 'sedeId': sid,
                       'turnoId': turno.id_turno, 'areaIds': [], 'subareaIds': [], 'puestos': []}
                assignments.append(row)
                rows.append(row)
        for assignment in rows:
            old_areas = {int(x) for x in (assignment.get('areaIds') or []) if str(x).isdigit()}
            old_subs = {int(x) for x in (assignment.get('subareaIds') or []) if str(x).isdigit()}
            new_areas = sorted(old_areas | area_ids)
            new_subs = sorted(old_subs | sub_ids)
            if assignment.get('areaIds') != new_areas or assignment.get('subareaIds') != new_subs:
                assignment['areaIds'], assignment['subareaIds'] = new_areas, new_subs
                changed['asignaciones'] += 1
            puestos = assignment.get('puestos') if isinstance(assignment.get('puestos'), list) else []
            known = {str(p.get('subareaId')) for p in puestos if isinstance(p, dict)}
            for sub_id in new_subs:
                if str(sub_id) not in known:
                    puestos.append({'subareaId': sub_id, 'prioridad': len(puestos) + 1,
                                    'minimoNormal': 0, 'minimoRush': 1})
                    changed['asignaciones'] += 1
            assignment['puestos'] = puestos
    if changed['asignaciones']:
        data['asignacionesCatalogo'] = assignments
        encoded = json.dumps(data, ensure_ascii=False)
        if agenda:
            agenda.datos_json = encoded
        else:
            db.session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded))
    return changed


def custom_lists(sede):
    return [row.nombre for row in PedidoMaestroLista.query.filter_by(id_sede=sede, es_personalizada=True)
            .order_by(PedidoMaestroLista.nombre).all()]


def create_custom_list(user, sede, name):
    assert_site(user, sede)
    value = ' '.join(str(name or '').split())
    if not value or len(value) > 80:
        raise ValueError('Escribe un nombre de hasta 80 caracteres.')
    if normalize(value) in {normalize(x) for x in AREAS}:
        raise ValueError('Ese nombre está reservado para una pestaña predeterminada.')
    existing = PedidoMaestroLista.query.filter_by(id_sede=sede).all()
    if any(normalize(row.nombre) == normalize(value) for row in existing):
        raise ValueError('Ya existe una lista con ese nombre en esta sede.')
    row = PedidoMaestroLista(id_sede=sede, nombre=value, es_personalizada=True)
    db.session.add(row)
    db.session.flush()
    return row


def enable_import_configuration(sede, records):
    """Activa o crea las áreas y subáreas informadas por filas válidas del Excel."""
    areas = Area.query.all()
    subareas = Subarea.query.all()
    for item in records:
        area_name = str(item.get('area') or '').strip()[:50]
        subarea_name = str(item.get('subarea') or '').strip()[:80]
        if not area_name:
            continue
        area = next((row for row in areas if normalize(row.nombre_area) == normalize(area_name)), None)
        area_subarea = next((row for row in subareas if normalize(row.nombre_subarea) == normalize(area_name)), None)
        if area is None and area_subarea is not None:
            area = next((row for row in areas if row.id_area == area_subarea.id_area), None)
        if area is None:
            area = Area(nombre_area=area_name, nombre_normalizado=normalize(area_name), activo=True)
            db.session.add(area)
            db.session.flush()
            areas.append(area)
        elif not area.activo:
            area.activo = True
        if not AreaSede.query.filter_by(id_sede=sede, id_area=area.id_area).first():
            db.session.add(AreaSede(id_sede=sede, id_area=area.id_area))
        if not subarea_name and area_subarea and area_subarea.id_area == area.id_area:
            subarea_name = area_subarea.nombre_subarea
        if not subarea_name:
            continue
        subarea = next((row for row in subareas if row.id_area == area.id_area and normalize(row.nombre_subarea) == normalize(subarea_name)), None)
        if subarea is None:
            subarea = Subarea(id_area=area.id_area, nombre_subarea=subarea_name,
                              nombre_normalizado=normalize(subarea_name), tipo_subarea='ambos', activo=True)
            db.session.add(subarea)
            db.session.flush()
            subareas.append(subarea)
        elif not subarea.activo:
            subarea.activo = True
        link = SubareaSede.query.filter_by(id_sede=sede, id_area=area.id_area, id_subarea=subarea.id_subarea).first()
        if link:
            link.activo = True
        else:
            db.session.add(SubareaSede(id_sede=sede, id_area=area.id_area, id_subarea=subarea.id_subarea, activo=True))


def lines(order):
    return PedidoMaestroLinea.query.filter_by(pedido=order.id).order_by(PedidoMaestroLinea.id).all()


def create_order(user, sede, turno, jornada=None, allow_late=False):
    assert_site(user, sede)
    if user.rol_nombre not in EDITORS:
        abort(403)
    if turno not in {'dia', 'noche'}:
        raise ValueError('Turno invÃ¡lido.')
    fechas = getFechaOperativa()
    if jornada is not None:
        fechas = {'jornada': jornada, 'entrega': jornada + timedelta(days=1)}
    if not allow_late:
        assert_window(user, sede, fechas['jornada'], turno)
    order = PedidoMaestro.query.filter_by(sede=sede, jornada=fechas['jornada'], turno=turno).first()
    if order:
        return order
    order = PedidoMaestro(sede=sede, turno=turno, jornada=fechas['jornada'], entrega=fechas['entrega'])
    db.session.add(order)
    db.session.flush()
    available = {x['id'] for x in inventory(sede)}
    for p in PedidoPar.query.filter_by(sede=sede, turno=turno).all():
        if p.producto in available:
            db.session.add(PedidoMaestroLinea(pedido=order.id, producto=p.producto, area=p.area, subarea=p.subarea, lista=p.lista, normal=p.normal, sabado=p.sabado, domingo=p.domingo, feriado=p.feriado, rush=p.rush, manual_feriado=p.manual_feriado, manual_rush=p.manual_rush, manual_domingo=p.manual_domingo))
    db.session.flush()
    return order


def replace_lines(order, user, records, allow_late=False):
    assert_site(user, order.sede)
    if not allow_late:
        assert_window(user, order.sede, order.jornada, order.turno)
    editable(order, user)
    if not isinstance(records, list) or not records or len(records) > 2000:
        raise ValueError('No hay filas válidas para importar.')
    seen = set()
    normalized = []
    for item in records:
        product = str(item.get('producto', '')).strip()
        area = str(item.get('area') or '').strip()[:30]
        subarea = str(item.get('subarea') or '').strip()[:80]
        area, subarea = resolve_destination(order.sede, area, subarea)
        lista = str(item.get('lista') or '').strip()[:80]
        if not db.session.get(Producto, product):
            raise ValueError(f'ID_PRODUCTO {product or "vacío"} no existe en Productos.')
        if (product, area) in seen:
            continue
        values = {key: number(item.get(key, 0)) for key in ('normal', 'sabado', 'feriado', 'rush', 'domingo')}
        flags = {f'manual_{key}': bool(item.get(f'manual_{key}', False)) for key in ('feriado', 'rush', 'domingo')}
        normalized.append((product, area, subarea, lista, values, flags))
        seen.add((product, area))
    for old in lines(order):
        db.session.delete(old)
    db.session.flush()
    for product, area, subarea, lista, values, flags in normalized:
        db.session.add(PedidoMaestroLinea(pedido=order.id, producto=product, area=area, subarea=subarea, lista=lista, **values, **flags))
        par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=product, area=area).first()
        if not par:
            par = PedidoPar(sede=order.sede, turno=order.turno, producto=product, area=area)
            db.session.add(par)
        par.normal, par.sabado, par.feriado, par.rush, par.domingo = (values[k] for k in ('normal', 'sabado', 'feriado', 'rush', 'domingo'))
        for key, value in flags.items():
            setattr(par, key, value)
    order.revision += 1


def editable(order, user):
    """Bloquea la edición una vez emitido el pedido.

    Solo el Administrador General puede seguir editando una lista o pedido ya
    confirmado; el resto de roles (Administrador de Sede / Producción) queda bloqueado.
    """
    if order.estado != 'Borrador' and user.rol_nombre != 'admin_general':
        abort(409, 'El pedido ya fue emitido; no se puede editar.')


def add_line(order, user, payload):
    assert_site(user, order.sede)
    assert_window(user, order.sede, order.jornada, order.turno)
    editable(order, user)
    area = payload.get('area')
    assert_area(user, area, order.sede)
    subarea = str(payload.get('subarea') or '').strip()[:80]
    area, subarea = resolve_destination(order.sede, area, subarea)
    lista = str(payload.get('lista') or '').strip()[:80]
    requested_product = str(payload.get('producto', '')).strip()
    product = inventory_product_for_site(order.sede, requested_product)
    if not product:
        raise ValueError(missing_inventory_message(order.sede, requested_product))
    if any(x.producto == product for x in lines(order)):
        raise ValueError('El producto ya estÃ¡ en el pedido.')
    values = {k: number(payload.get(k, 0)) for k in ('normal', 'sabado', 'feriado', 'rush', 'domingo')}
    if values['normal'] > 0:
        for key, increment in site_increments(order.sede).items():
            if values[key] == 0 and not payload.get('manual_' + key):
                values[key] = values['normal'] + increment
    flags = {f'manual_{key}': bool(payload.get(f'manual_{key}', False)) for key in ('feriado', 'rush', 'domingo')}
    line = PedidoMaestroLinea(pedido=order.id, producto=product, area=area.strip(), subarea=subarea, lista=lista, **values, **flags)
    db.session.add(line)
    if payload.get('fija') is True:
        p = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=product, area=area).first()
        if not p:
            p = PedidoPar(sede=order.sede, turno=order.turno, producto=product, area=area)
            db.session.add(p)
        p.subarea, p.lista = subarea, lista
        for k, v in values.items():
            setattr(p, k, v)
        for k, v in flags.items():
            setattr(p, k, v)
    order.revision += 1


def save_line(order, line, user, payload):
    assert_site(user, order.sede)
    assert_window(user, order.sede, order.jornada, order.turno)
    assert_area(user, payload.get('area', line.area), order.sede)
    editable(order, user)
    if 'area' in payload or 'subarea' in payload:
        configured_destination(order.sede, payload.get('area', line.area), payload.get('subarea', line.subarea))
    actual = number(payload.get('actual'))
    line.area = payload.get('area', line.area).strip()
    line.subarea = str(payload.get('subarea', line.subarea) or '').strip()[:80]
    # Cálculo automático: Sugerido = Stock Par del día (× factor de perfil) − Stock Actual.
    # Se conserva el ajuste manual previo (final − sugerido) para no perder trazabilidad.
    kind, factor = profile(order.entrega, order.sede)
    par = par_perfil(line, order.entrega, order.sede)
    ajuste = (line.final or 0) - (line.sugerido or 0)
    line.actual = actual
    line.objetivo, line.perfil = target_stock(par, factor), kind
    line.sugerido = stock_sugerido(par, actual, factor)
    line.final = number(payload['final']) if payload.get('final') is not None else max(0, line.sugerido + ajuste)
    order.revision += 1


def save_par(order, line, user, payload):
    """Guarda la configuración de una fila de la lista predeterminada.

    Acepta el Stock Par por perfil (normal, feriado, rush y domingo) y, opcionalmente,
    área y subárea. Mantiene compatibilidad con el envío de un único
    ``par`` (Stock Par del día de entrega) y persiste todo en PedidoPar de la
    sede, turno y área correspondientes.
    """
    assert_site(user, order.sede)
    assert_window(user, order.sede, order.jornada, order.turno)
    editable(order, user)
    fields = ('normal', 'feriado', 'rush', 'domingo')
    if any(payload.get(key) is not None for key in fields):
        values = {key: number(payload.get(key, getattr(line, key))) for key in fields}
        if payload.get('normal') is not None and values['normal'] != line.normal:
            increments = site_increments(order.sede)
            for key in ('feriado', 'rush', 'domingo'):
                if values[key] == 0 and not payload.get('manual_' + key, getattr(line, 'manual_' + key)):
                    values[key] = values['normal'] + increments[key]
    else:
        values = {profile(order.entrega, order.sede)[0]: number(payload.get('par'))}
    area = str(payload.get('area', line.area) or '').strip()[:30]
    if area and area != line.area:
        assert_area(user, area, order.sede)
    else:
        area = line.area
    subarea = str(payload.get('subarea', line.subarea) or '').strip()[:80]
    if 'area' in payload or 'subarea' in payload:
        configured_destination(order.sede, area, subarea)
    par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=line.producto, area=line.area).first()
    if par and par.area != area:
        db.session.delete(par)
        db.session.flush()
        par = None
    if not par:
        par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=line.producto, area=area).first()
    if not par:
        par = PedidoPar(sede=order.sede, turno=order.turno, producto=line.producto, area=area)
        db.session.add(par)
    line.area, line.subarea = area, subarea
    par.subarea = subarea
    for key, value in values.items():
        setattr(line, key, value)
        setattr(par, key, value)
    for key in ('feriado', 'rush', 'domingo'):
        flag = 'manual_' + key
        if flag in payload:
            setattr(line, flag, bool(payload[flag]))
            setattr(par, flag, bool(payload[flag]))
    if line.actual is not None:
        kind, factor = profile(order.entrega, order.sede)
        ajuste = (line.final or 0) - (line.sugerido or 0)
        current = par_perfil(line, order.entrega, order.sede)
        line.objetivo, line.perfil = target_stock(current, factor), kind
        line.sugerido = stock_sugerido(current, line.actual, factor)
        line.final = max(0, line.sugerido + ajuste)
    order.revision += 1


def remove_line(order, line, user):
    """Quita un insumo de la lista predeterminada (sede, turno, área, subárea)."""
    assert_site(user, order.sede)
    assert_window(user, order.sede, order.jornada, order.turno)
    editable(order, user)
    par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=line.producto, area=line.area).first()
    if par:
        db.session.delete(par)
    db.session.delete(line)
    order.revision += 1


def emit(order, user):
    assert_site(user, order.sede, emit=True)
    current_window = ventana_pedido(order.sede, order.jornada, order.turno)
    if user.rol_nombre != 'admin_general' and current_window['key'] == 'bloqueado':
        abort(403, 'Plazo bloqueado. Solicita una extensiÃ³n al Administrador General.')
    if order.estado != 'Borrador':
        return
    rows = lines(order)
    if not rows or any(x.actual is None for x in rows):
        raise ValueError('Registra Stock Actual en todos los insumos antes de enviar.')
    # Congela el perfil de calendario al emitir y conserva los ajustes manuales deliberados.
    kind, factor = profile(order.entrega, order.sede)
    for line in rows:
        assert_area(user, line.area, order.sede)
        ajuste = line.final - line.sugerido
        par = par_perfil(line, order.entrega, order.sede)
        line.objetivo, line.perfil = target_stock(par, factor), kind
        # Sugerido Auto = max(0, Stock Par del día (por perfil) − Stock Actual).
        # No se usa el objetivo escalado por el factor para no inflar el sugerido.
        line.sugerido = stock_sugerido(par, line.actual)
        line.final = max(0, line.sugerido + ajuste)
    now = now_lima()
    order.enviado, order.emisor = now.replace(tzinfo=None), user.id_usuario
    order.tardio = current_window['key'] == 'prorroga'
    order.estado = 'Pendiente'


def shared_relay(order):
    day = PedidoMaestro.query.filter_by(sede=order.sede, entrega=order.entrega, turno='dia').first()
    day_ids = {x.producto for x in lines(day)} if day else set()
    return [x for x in lines(order) if x.producto in day_ids] if order.turno == 'noche' else []


def noche_closing(sede, entrega):
    """Stock de cierre que dejó la Noche, indexado por (producto, área).

    El turno Noche no tiene una pantalla de relevo propia: solo registra su
    conteo final (Stock Actual) en su Checklist. Ese valor es el que la mañana
    (8:30 AM) reutiliza como referencia discreta para no pedir de más o de menos.
    """
    order = PedidoMaestro.query.filter_by(sede=sede, entrega=entrega, turno='noche').first()
    if not order or order.estado == 'Borrador':
        return {}
    return {(line.producto, line.area): line.actual
            for line in lines(order) if line.actual is not None}


def save_relay(order, user, payload):
    assert_site(user, order.sede, emit=True)
    now = now_lima()
    if now.date() != order.entrega or not time(15, 30) <= now.time().replace(tzinfo=None) <= time(16):
        raise ValueError('El relevo estÃ¡ disponible el dÃ­a de entrega de 3:30 PM a 4:00 PM.')
    if order.estado != 'Pendiente':
        abort(409)
    shared = shared_relay(order)
    products = {x.producto for x in shared}
    if set(payload) != products or not products:
        raise ValueError('Registra el stock real de todos los insumos compartidos.')
    stocks = {k: number(v) for k, v in payload.items()}
    for product in products:
        stock = stocks[product]
        for line in [x for x in shared if x.producto == product]:
            used = min(stock, line.objetivo)
            line.relevo = used
            stock -= used
            # Trazabilidad aditiva: conserva el preliminar original y el stock real 3:30 PM.
            line.pedido_preliminar = line.final if line.pedido_preliminar is None else line.pedido_preliminar
            line.stock_relevo = stocks[product]
            # El despacho solicitado es el Pedido Final: el Relevo ajusta ese mismo valor.
            line.final = envio_ajustado(line.objetivo, used)
            line.hubo_relevo = True
            line.nota_relevo = 'Relevo 3:30 PM'
            line.relevo_en, line.relevo_por = now.replace(tzinfo=None), user.id_usuario
    order.revision += 1


def requested(line):
    """Despacho solicitado en Almacen: SIEMPRE el Pedido Final vigente de la linea.

    Ambas vistas (/checklist y /pedidos) leen este mismo campo, de modo que
    cualquier edicion de Pedido Final (o el ajuste del Relevo) queda reflejada
    de inmediato en el despacho solicitado.
    """
    return line.final


def consolidated_dispatch(sede, delivery, turno=None):
    """Consolidado de despacho para Pedidos Almacén.

    Agrupa los insumos de TODAS las áreas/subáreas de la sede de la entrega
    (Cocina Caliente, Cocina Fría, Bar, Salón y listas personalizadas) y
    conserva únicamente los que tengan Pedido Final (solicitado) mayor que cero.
    """
    query = PedidoMaestro.query.filter_by(sede=sede, entrega=delivery)
    if turno:
        query = query.filter_by(turno=turno)
    groups = {}
    closing = noche_closing(sede, delivery)
    for order in query.order_by(PedidoMaestro.id).all():
        if order.estado == 'Borrador':
            continue
        for line in lines(order):
            amount = requested(line)
            if not amount or amount <= 0:
                continue
            product = db.session.get(Producto, line.producto)
            row = groups.setdefault(line.producto, {
                'id': line.id, 'producto': line.producto,
                'nombre': product.nombre_producto if product else line.producto,
                'unidad': (product.unidad if product else '') or '',
                'categoria': (product.id_area if product else '') or 'Sin categoría',
                'actual': 0, 'pedido': 0, 'entregado': 0, 'picking': True, 'members': [],
                'hubo_relevo': False, 'relevo_antes': None, 'nota_relevo': None, 'dejo_noche': None})
            row['actual'] += line.actual or 0
            row['pedido'] += amount
            row['entregado'] += line.entregado or 0
            row['picking'] = row['picking'] and bool(line.picking)
            # Trazabilidad de Relevo: conserva el Pedido Preliminar previo al ajuste
            # 3:30 PM para que Almacén vea exactamente qué cambió antes de despachar.
            if line.hubo_relevo:
                row['hubo_relevo'] = True
                row['relevo_antes'] = (row['relevo_antes'] or 0) + (line.pedido_preliminar or 0)
                row['nota_relevo'] = line.nota_relevo or row['nota_relevo']
            row['members'].append({'id': line.id, 'area': line.area, 'subarea': line.subarea,
                                   'pedido': amount, 'entregado': line.entregado or 0,
                                   'picking': bool(line.picking), 'actual': line.actual or 0,
                                   'hubo_relevo': bool(line.hubo_relevo),
                                   'pedido_preliminar': line.pedido_preliminar,
                                   'nota_relevo': line.nota_relevo})
    # Referencia discreta "Dejó Noche: X" para la mañana (8:30 AM): stock de cierre
    # compartido entre turnos de la misma sede/área, mostrado sin pantalla de relevo.
    if turno == 'dia':
        for product, row in groups.items():
            dejado = sum(value for (prod, _area), value in closing.items() if prod == product and value)
            row['dejo_noche'] = dejado if dejado else None
    # Despachado Real arranca igual a Despacho Solicitado: mientras el almacén no registre
    # el despacho real (sin picking ni cantidad), la diferencia (DIF.) queda en cero.
    for row in groups.values():
        for member in row['members']:
            if not member['picking'] and not member['entregado']:
                member['entregado'] = member['pedido']
        row['entregado'] = sum(member['entregado'] for member in row['members'])
    return list(groups.values())


def serialize(order, user, warehouse=False):
    result = {'id': order.id, 'sede': order.sede, 'sede_nombre': db.session.get(Sede, order.sede).nombre_sede,
              'jornada': order.jornada.isoformat(), 'entrega': order.entrega.isoformat(), 'turno': order.turno,
              'perfil_entrega': profile(order.entrega, order.sede)[0],
              'entrega_eventos': delivery_event(order.entrega, order.sede),
              'estado': order.estado, 'revision': order.revision, 'enviado': order.enviado.isoformat() if order.enviado else None,
              'tardio': order.tardio, 'ventana': ventana_pedido(order.sede, order.jornada, order.turno),
              'alerta_despacho': dispatch_late(order), 'alerta_despacho_texto': 'ConfirmaciÃ³n posterior a las 08:30 AM.' if dispatch_late(order) else None, 'lineas': []}
    shared = {x.producto for x in shared_relay(order)}
    closing = noche_closing(order.sede, order.entrega) if order.turno == 'dia' else {}
    for line in lines(order):
        p = db.session.get(Producto, line.producto)
        result['lineas'].append({k: getattr(line, k) for k in ('id', 'producto', 'area', 'subarea', 'lista', 'normal', 'sabado', 'feriado', 'rush', 'domingo', 'manual_feriado', 'manual_rush', 'manual_domingo', 'actual', 'sugerido', 'final', 'objetivo', 'perfil', 'entregado', 'picking', 'relevo', 'stock_relevo', 'pedido_preliminar', 'hubo_relevo', 'nota_relevo')})
        result['lineas'][-1].update(nombre=p.nombre_producto, unidad=p.unidad or '', categoria=p.id_area or 'Sin categorÃ­a', pedido=requested(line), compartido=line.producto in shared, dejo_noche=closing.get((line.producto, line.area)))
    if warehouse:
        result['consolidado'] = consolidated_dispatch(order.sede, order.entrega, order.turno)
    return result


def dispatch_late(order):
    # La confirmaciÃ³n de AlmacÃ©n se controla a las 08:30 para ambos turnos.
    return hora_lima(now_lima()).replace(tzinfo=None) > datetime.combine(order.entrega, time(8, 30)) and order.estado == 'Pendiente'


def dispatch(order, user, payload):
    assert_site(user, order.sede, warehouse=True)
    if order.estado not in {'Pendiente', 'Reabierto'}:
        abort(409)
    if order.estado == 'Reabierto' and user.rol_nombre != 'admin_general':
        abort(403)
    rows = {x.id: x for x in lines(order)}
    incoming = payload.get('lineas')
    if not isinstance(incoming, list) or len(incoming) != len(rows) or {x.get('id') for x in incoming} != set(rows):
        raise ValueError('La selecciÃ³n de picking estÃ¡ incompleta.')
    for item in incoming:
        if type(item.get('picking')) is not bool:
            raise ValueError('Picking invÃ¡lido.')
        row = rows[item['id']]
        row.entregado, row.picking = number(item.get('entregado')), item['picking']
    if payload.get('cerrar'):
        if not all(x.picking for x in rows.values()):
            raise ValueError('Completa el picking antes de cerrar el despacho.')
        order.estado = 'Despachado'
    order.revision += 1


def reopen_dispatch(order, user):
    assert_site(user, order.sede, warehouse=True)
    if user.rol_nombre != 'admin_general':
        abort(403)
    if order.estado != 'Despachado':
        abort(409)
    order.estado = 'Reabierto'
    order.revision += 1


def build_list_excel(order, sede):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'LISTA'
    ws.append(['ID_PRODUCTO', 'PRODUCTO', 'AREA', 'SUBAREA'])
    if order:
        for line in lines(order):
            product = db.session.get(Producto, line.producto)
            ws.append([line.producto, product.nombre_producto if product else '', line.area, line.subarea or ''])
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = PatternFill('solid', fgColor='333333')
        cell.font = Font(color='E5C77F', bold=True)
        cell.border = Border(bottom=Side(style='thin', color='E5C77F'))
    for column in ws.columns:
        ws.column_dimensions[get_column_letter(column[0].column)].width = max(14, max(len(str(cell.value or '')) for cell in column) + 4)
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream
def build_excel(sede, order=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'LISTA_PEDIDO'
    ws.append(['ID_PRODUCTO', 'PRODUCTO', 'AREA', 'SUBAREA'])
    guide = wb.create_sheet('GUIA_NOMBRES')
    guide.append(['GRUPO', 'NOMBRE_ACEPTADO'])
    guide.append(['Cocina', 'cocina_caliente'])
    guide.append(['Cocina', 'cocina_fria'])
    guide.append(['Sala / Sal\u00f3n', 'salon'])
    guide.append(['Sala / Sal\u00f3n', 'bar'])
    catalog = wb.create_sheet('CATALOGO_SEDE')
    catalog.append(['ID_PRODUCTO', 'PRODUCTO'])
    for item in inventory_catalog(sede):
        catalog.append([item['id'], item['nombre']])
    for sheet in wb.worksheets:
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.fill = PatternFill('solid', fgColor='333333')
            cell.font = Font(color='E5C77F', bold=True)
            cell.border = Border(bottom=Side(style='thin', color='E5C77F'))
        for column in sheet.columns:
            sheet.column_dimensions[get_column_letter(column[0].column)].width = max(14, max(len(str(cell.value or '')) for cell in column) + 4)
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream


def build_stock_excel(sede):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = 'STOCK_SEDE'
    ws.append(['ID_PRODUCTO', 'PRODUCTO', 'STOCK'])
    for item in inventory_catalog(sede):
        ws.append([item['id'], item['nombre'], item['stock']])
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for column, width in {'A': 24, 'B': 48, 'C': 14}.items():
        ws.column_dimensions[column].width = width
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream


PAR_COLUMNS = ('Par Normal', 'Par Feriado', 'Par Rush', 'Par Domingo')
PAR_FIELDS = ('normal', 'feriado', 'rush', 'domingo')


def assert_par_importable(user, order):
    assert_site(user, order.sede)
    if user.rol_nombre not in EDITORS:
        abort(403)
    # El Administrador General conserva la importación de Stock Par aunque la lista
    # ya haya sido enviada o la ventana esté en prórroga/bloqueada. El resto de roles
    # (Administrador de Sede / Producción) sí queda bloqueado.
    if user.rol_nombre == 'admin_general':
        return
    if order.estado != 'Borrador' or ventana_pedido(order.sede, order.jornada, order.turno)['key'] == 'bloqueado':
        abort(409, 'La lista ya fue enviada o bloqueada.')


def build_par_excel(order):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'STOCK_PAR'
    ws.append(['ID', 'Insumo', 'Categoría', 'Área', 'Unidad', *PAR_COLUMNS])
    for line in sorted(lines(order), key=lambda row: ((db.session.get(Producto, row.producto).nombre_producto or '').casefold(), row.producto, row.area)):
        product = db.session.get(Producto, line.producto)
        par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=line.producto, area=line.area).first()
        source = par or line
        ws.append([line.producto, product.nombre_producto if product else line.producto,
                   product.id_area if product else '', line.area, product.unidad if product else '',
                   *(getattr(source, field) for field in PAR_FIELDS)])
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = PatternFill('solid', fgColor='333333')
        cell.font = Font(color='E5C77F', bold=True)
        cell.border = Border(bottom=Side(style='thin', color='E5C77F'))
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=9):
        for cell in row:
            cell.fill = PatternFill('solid', fgColor='FFF3D6')
    for column in ws.columns:
        ws.column_dimensions[get_column_letter(column[0].column)].width = max(len(str(cell.value or '')) for cell in column) + 4
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream


def validate_par_rows(order, rows):
    import math
    allowed = {(line.producto, line.area): line for line in lines(order)}
    valid, errors, seen = [], [], set()
    for number_row, row in rows:
        product = str(row.get('id') or '').strip()
        area = str(row.get('area') or '').strip()
        key = product, area
        try:
            if key not in allowed:
                raise ValueError('El ID y área no pertenecen a esta lista.')
            if key in seen:
                raise ValueError('ID y área duplicados.')
            values = {}
            for field in PAR_FIELDS:
                raw = row.get(field)
                if isinstance(raw, bool) or raw is None or str(raw).strip() == '':
                    raise ValueError('Los cuatro valores de Par deben ser numéricos y mayores o iguales a cero.')
                value = float(raw)
                if not math.isfinite(value) or value < 0:
                    raise ValueError('Los cuatro valores de Par deben ser finitos y mayores o iguales a cero.')
                values[field] = value
            seen.add(key)
            valid.append({'fila': number_row, 'id': product, 'area': area,
                          'nombre': db.session.get(Producto, product).nombre_producto, **values})
        except (ValueError, TypeError) as exc:
            errors.append({'fila': number_row, 'id': product, 'area': area, 'mensaje': str(exc)})
    return valid, errors


def apply_par_rows(order, rows):
    valid, errors = validate_par_rows(order, [(i + 2, row) for i, row in enumerate(rows)])
    if errors or not valid:
        raise ValueError('Hay filas inválidas o no hay valores para importar.')
    by_key = {(line.producto, line.area): line for line in lines(order)}
    for row in valid:
        key = row['id'], row['area']
        line = by_key[key]
        par = PedidoPar.query.filter_by(sede=order.sede, turno=order.turno, producto=key[0], area=key[1]).first()
        if not par:
            par = PedidoPar(sede=order.sede, turno=order.turno, producto=key[0], area=key[1], subarea=line.subarea, lista=line.lista)
            db.session.add(par)
        for field in PAR_FIELDS:
            setattr(par, field, row[field])
            setattr(line, field, row[field])
        if line.actual is not None:
            kind, factor = profile(order.entrega, order.sede)
            previous = line.final - line.sugerido
            current = par_perfil(line, order.entrega, order.sede)
            line.objetivo, line.perfil = target_stock(current, factor), kind
            line.sugerido = stock_sugerido(current, line.actual, factor)
            line.final = max(0, line.sugerido + previous)
    order.revision += 1
def ensure_pedidos_schema():
    """Crea el dominio nuevo y aplica migraciones aditivas idempotentes."""
    for model in (PedidoMaestro, PedidoMaestroLinea, PedidoPar, PedidoProrroga, PedidoMaestroLista):
        model.__table__.create(db.engine, checkfirst=True)
    inspector = __import__('sqlalchemy').inspect(db.engine)
    columns = {table: {column['name'] for column in inspector.get_columns(table)}
               for table in ('pedidos_maestros_lineas', 'pedidos_par_stock', 'pedidos_prorrogas')}
    with db.engine.begin() as connection:
        for table in ('pedidos_maestros_lineas', 'pedidos_par_stock'):
            for field in ('feriado', 'rush'):
                if field not in columns[table]:
                    connection.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {field} FLOAT NOT NULL DEFAULT 0'))
                    if field == 'rush' and table == 'pedidos_par_stock':
                        connection.execute(db.text('UPDATE pedidos_par_stock SET rush = sabado'))
                    if field == 'rush' and table == 'pedidos_maestros_lineas':
                        connection.execute(db.text("UPDATE pedidos_maestros_lineas SET rush = sabado WHERE pedido IN (SELECT id FROM pedidos_maestros WHERE estado = 'Borrador')"))
            for field in ('manual_feriado', 'manual_rush', 'manual_domingo'):
                if field not in columns[table]:
                    connection.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {field} BOOLEAN NOT NULL DEFAULT FALSE'))
        if 'subarea' not in columns['pedidos_maestros_lineas']:
            connection.execute(db.text("ALTER TABLE pedidos_maestros_lineas ADD COLUMN subarea VARCHAR(80) NOT NULL DEFAULT ''"))
        if 'lista' not in columns['pedidos_maestros_lineas']:
            connection.execute(db.text("ALTER TABLE pedidos_maestros_lineas ADD COLUMN lista VARCHAR(80) NOT NULL DEFAULT ''"))
        if 'subarea' not in columns['pedidos_par_stock']:
            connection.execute(db.text("ALTER TABLE pedidos_par_stock ADD COLUMN subarea VARCHAR(80) NOT NULL DEFAULT ''"))
        if 'lista' not in columns['pedidos_par_stock']:
            connection.execute(db.text("ALTER TABLE pedidos_par_stock ADD COLUMN lista VARCHAR(80) NOT NULL DEFAULT ''"))
        if 'corte_hasta' not in columns['pedidos_prorrogas']:
            connection.execute(db.text("ALTER TABLE pedidos_prorrogas ADD COLUMN corte_hasta DATETIME"))
        # Dominio Relevo (aditivo, idempotente): base del soporte Día -> Noche y trazabilidad.
        for field, ddl in (
            ('relevo', 'FLOAT'),
            ('relevo_en', 'DATETIME'),
            ('relevo_por', 'VARCHAR(50)'),
            ('stock_relevo', 'FLOAT'),
            ('pedido_preliminar', 'FLOAT'),
            ('hubo_relevo', 'BOOLEAN NOT NULL DEFAULT FALSE'),
            ('nota_relevo', 'VARCHAR(40)'),
        ):
            if field not in columns['pedidos_maestros_lineas']:
                connection.execute(db.text(f'ALTER TABLE pedidos_maestros_lineas ADD COLUMN {field} {ddl}'))
    db.session.commit()  # release locks before ALTER TABLE runs on a separate connection
    from inventario_service import ensure_inventory_catalog_schema
    ensure_inventory_catalog_schema()
    consolidate_subareas()
    db.session.commit()
