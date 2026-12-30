"""Relevo (Día -> Noche): ajuste de despacho y arrastre de stock Noche -> Día.

Este módulo apoya al Administrador de Sede / Administrador General durante la
ventana de 3:00 PM a 4:00 PM del día de entrega. No modifica columnas existentes
de Pedido Maestro: reutiliza ``line.relevo`` (ya soportado) y agrega únicamente
campos aditivos de trazabilidad.
"""
from datetime import time

from flask import abort

from database import db, Producto, Sede
import pedidos_service as pedidos

# Perfil visual del día (mismo color que Pedidos Almacén / Checklist).
PROFILE_LABELS = {
    'normal': 'Normal',
    'feriado': 'Feriado',
    'rush': 'Rush',
    'domingo': 'Domingo',
    'especial': 'Especial',
}
AREA_ICONS = {
    'Cocina Caliente': 'flame',
    'Cocina Fría': 'snowflake',
    'Bar': 'wine',
    'Salón': 'utensils',
}
AREA_ORDER = ('Cocina Caliente', 'Cocina Fría', 'Bar', 'Salón')
EDIT_ROLES = {'admin_general', 'admin_sala'}
WINDOW_START = time(15, 0)
WINDOW_END = time(16, 0)


def assert_roles(user):
    if user.rol_nombre not in EDIT_ROLES:
        abort(403)


def scope_sede(user, sede_id):
    """Valida permisos y devuelve la sede objetivo (Admin General puede elegir)."""
    assert_roles(user)
    if user.rol_nombre != 'admin_general':
        sede_id = user.id_sede
    if not sede_id or not db.session.get(Sede, sede_id):
        abort(404)
    return sede_id


def night_order(sede, entrega):
    return pedidos.PedidoMaestro.query.filter_by(sede=sede, entrega=entrega, turno='noche').first()


def day_orders(sede, entrega):
    return pedidos.PedidoMaestro.query.filter_by(sede=sede, entrega=entrega, turno='dia').all()


def objetivo_noche(line, order):
    """Stock Par objetivo del insumo para el perfil del día de entrega."""
    kind, factor = pedidos.profile(order.entrega, order.sede)
    return pedidos.target_stock(pedidos.par_perfil(line, order.entrega, order.sede), factor)


def impacto(envio, preliminar):
    """Verde (ahorro), ámbar (reposición) o gris (sin cambio) frente al preliminar."""
    if envio is None or preliminar is None:
        return {'clase': 'gris', 'texto': 'Sin datos', 'delta': 0}
    delta = envio - preliminar
    if delta < 0:
        return {'clase': 'verde', 'texto': f'{delta:g} ahorro / evita merma', 'delta': delta}
    if delta > 0:
        return {'clase': 'ambar', 'texto': f'+{delta:g} reposición / evita quiebre', 'delta': delta}
    return {'clase': 'gris', 'texto': 'Sin cambio', 'delta': 0}


def window_status(order, user, now=None):
    now = pedidos.now_lima() if now is None else now
    same_day = order is not None and now.date() == order.entrega
    in_time = WINDOW_START <= now.time().replace(tzinfo=None) <= WINDOW_END
    open_now = bool(order and same_day and in_time)
    if user.rol_nombre == 'admin_general':
        return {'open': True, 'forzado': True, 'etiqueta': 'Administrador General puede guardar fuera de la ventana 3:00 – 4:00 PM.'}
    etiqueta = 'Ventana de relevo abierta · 3:00 – 4:00 PM' if open_now else 'Relevo disponible el día de entrega de 3:00 a 4:00 PM.'
    return {'open': open_now, 'forzado': False, 'etiqueta': etiqueta}


def _row(line, order):
    objetivo = objetivo_noche(line, order)
    if line.hubo_relevo and line.pedido_preliminar is not None:
        preliminar = line.pedido_preliminar
    else:
        preliminar = pedidos.requested(line)
    stock = line.stock_relevo
    envio = pedidos.envio_ajustado(objetivo, stock) if stock is not None else None
    product = db.session.get(Producto, line.producto)
    return {
        'id': line.id,
        'producto': line.producto,
        'nombre': product.nombre_producto if product else line.producto,
        'unidad': (product.unidad if product else '') or '',
        'area': line.area,
        'subarea': line.subarea,
        'objetivo': objetivo,
        'preliminar': preliminar,
        'stock': stock,
        'envio': envio,
        'hubo_relevo': bool(line.hubo_relevo),
        'nota_relevo': line.nota_relevo,
        'impacto': impacto(envio, preliminar),
    }


def build(user, sede, entrega):
    sede = scope_sede(user, sede)
    order = night_order(sede, entrega)
    kind, _factor = pedidos.profile(entrega, sede)
    result = {
        'sede': sede,
        'entrega': entrega.isoformat(),
        'perfil': kind,
        'perfil_label': PROFILE_LABELS.get(kind, 'Normal'),
        'turno': 'noche',
        'areas': [],
        'window': window_status(order, user),
        'sin_pedido': order is None,
        'estado': order.estado if order else None,
    }
    if order is None:
        return result
    grouped = {}
    for line in pedidos.lines(order):
        grouped.setdefault(line.area, []).append(_row(line, order))
    ordered_areas = [a for a in AREA_ORDER if a in grouped] + [a for a in grouped if a not in AREA_ORDER]
    result['areas'] = [{'nombre': area, 'icono': AREA_ICONS.get(area, 'utensils'), 'filas': grouped[area]} for area in ordered_areas]
    result['total_insumos'] = sum(len(x['filas']) for x in result['areas'])
    result['total_relevo'] = sum(1 for x in result['areas'] for f in x['filas'] if f['hubo_relevo'])
    return result


def save(user, sede, entrega, stocks):
    """Aplica el relevo: fija ``line.relevo`` con el stock real 3:30 PM.

    Con ello ``requested(line)`` pasa a ser ``max(0, objetivo - stock real)`` y el
    DESPACHO SOLICITADO del turno Noche se actualiza automáticamente en
    Pedidos Almacén. Guarda además la trazabilidad (preliminar, stock y nota).
    """
    sede = scope_sede(user, sede)
    order = night_order(sede, entrega)
    if order is None:
        raise ValueError('No hay pedido de Noche para esta sede y fecha de entrega.')
    if order.estado == 'Borrador':
        raise ValueError('El pedido de Noche aún no fue emitido.')
    status = window_status(order, user)
    if not status['open']:
        raise ValueError('El relevo está disponible el día de entrega de 3:00 a 4:00 PM.')
    if not isinstance(stocks, dict) or not stocks:
        raise ValueError('Registra el stock real de al menos un insumo.')
    rows = {str(line.id): line for line in pedidos.lines(order)}
    now = pedidos.now_lima().replace(tzinfo=None)
    applied = 0
    for key, value in stocks.items():
        line = rows.get(str(key))
        if line is None:
            continue
        stock = pedidos.number(value)
        anterior = line.pedido_preliminar if line.hubo_relevo and line.pedido_preliminar is not None else pedidos.requested(line)
        line.relevo = stock
        line.stock_relevo = stock
        line.pedido_preliminar = anterior
        line.hubo_relevo = True
        line.nota_relevo = 'Relevo 3:30 PM'
        line.relevo_en, line.relevo_por = now, user.id_usuario
        applied += 1
    if not applied:
        raise ValueError('Ningún insumo válido para el relevo.')
    order.revision += 1
    return applied
