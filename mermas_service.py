"""Registro transaccional de mermas y personal persistido. Sin datos de ejemplo."""
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy import update
from database import (db, AgendaPersistencia, FichaTrabajador, Rol, Sede, Turno,
                      Area, Subarea, Producto, InventarioSede, MovimientoInventario,
                      Merma, MermaDetalle, RevisionAprobacion)


def personal_real(user, sede=None, turno=None):
    row = db.session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row and row.datos_json else {}
    cargos = {str(c['id']): c.get('nombre', '') for c in data.get('cargos', [])}
    turnos = {str(t['id']): str(t.get('id_global') or t['id']) for t in data.get('turnos', [])}
    result, usuarios, dnis = [], set(), set()
    for worker in data.get('trabajadores', []):
        # La agenda SQL es el maestro del personal, incluidas fichas sin usuario.
        if worker.get('usuarioId'): usuarios.add(str(worker['usuarioId']))
        if worker.get('dni'): dnis.add(str(worker['dni']))
        if str(worker.get('estado', 'activo')).lower() not in ('activo', 'activa'): continue
        if user.rol_nombre != 'admin_general' and str(worker.get('sedeId')) != str(user.id_sede): continue
        role = db.session.get(Rol, worker['roleId']) if worker.get('roleId') else None
        cargo = (role.nombre_mostrar or role.nombre_rol) if role else cargos.get(str((worker.get('cargos') or [''])[0]), 'Sin cargo')
        result.append({'id': 'agenda:' + str(worker['id']),
                       'nombre': f"{worker.get('nombre', '')} {worker.get('apellido', '')}".strip(),
                       'cargo': cargo, 'sedeId': worker.get('sedeId'),
                       'turnoId': turnos.get(str(worker.get('turnoId')), str(worker.get('turnoId', '')))})
    for ficha in FichaTrabajador.query.all():
        if str(ficha.id_usuario) in usuarios or (ficha.dni and ficha.dni in dnis): continue
        if str(ficha.estado).lower() != 'activo': continue
        if user.rol_nombre != 'admin_general' and ficha.id_sede != user.id_sede: continue
        puesto = db.session.get(Subarea, ficha.id_subarea) if ficha.id_subarea else None
        result.append({'id': f'ficha:{ficha.id_ficha}', 'nombre': f'{ficha.nombres} {ficha.apellidos}'.strip(),
                       'cargo': puesto.nombre_subarea if puesto else 'Sin cargo',
                       'sedeId': ficha.id_sede, 'turnoId': ficha.id_turno})
    return sorted(result, key=lambda w: (str(w['sedeId']) != str(sede), str(w['turnoId']) != str(turno), w['nombre'].casefold()))


def numero(value, label):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > Decimal('999999999'): raise InvalidOperation
        return number
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f'{label}: ingresa un número válido.')


def reparto(total, cantidad):
    """Reparte centavos sin perder el total; diferencia máxima de un céntimo."""
    cents = int(total * 100)
    base, extra = divmod(cents, cantidad)
    return [Decimal(base + (i < extra)) / 100 for i in range(cantidad)]


def evidencia(file):
    if not file or not file.filename: return None, None
    raw = file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024: raise ValueError('La foto no puede superar 5 MB.')
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in ('JPEG', 'PNG', 'WEBP') or image.width * image.height > 20000000:
                raise ValueError('Adjunta una imagen JPG, PNG o WebP de hasta 20 megapíxeles.')
            image.load()
            output = BytesIO()
            image.convert('RGB').save(output, format='JPEG', quality=85)
            return output.getvalue(), 'image/jpeg'
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError('La foto adjunta no es una imagen válida.')


def registrar_merma(form, files, user):
    token = form.get('clave_envio', '').strip()
    if not token or len(token) > 64: raise ValueError('Falta la clave de envío. Recarga el formulario.')
    previous = MermaDetalle.query.filter_by(clave_envio=token).first()
    if previous:
        existing = db.session.get(Merma, previous.id_merma)
        if existing.id_usuario != user.id_usuario: raise ValueError('Clave de envío no válida.')
        return existing
    raw_sede = str(form.get('sede', '')).strip()
    if user.rol_nombre == 'admin_general' and raw_sede:
        try: sede_id = int(raw_sede)
        except ValueError: raise ValueError('Sede inválida.')
    else:
        sede_id = user.id_sede
    if not db.session.get(Sede, sede_id): raise ValueError('Sede inválida.')
    try: fecha = datetime.strptime(form.get('fecha', ''), '%Y-%m-%d').date()
    except ValueError: raise ValueError('Selecciona una fecha válida.')
    try: hora = datetime.strptime(form.get('hora', ''), '%H:%M').strftime('%H:%M')
    except ValueError: raise ValueError('Ingresa una hora válida (HH:MM).')
    turno = str(form.get('turno', '')).strip()
    if not turno or not db.session.get(Turno, turno): raise ValueError('Turno inválido.')
    try: area_id, subarea_id = int(form.get('area_id', 0)), int(form.get('subarea_id', 0))
    except (TypeError, ValueError): raise ValueError('Selecciona un área y puesto válidos del catálogo.')
    area = db.session.get(Area, area_id)
    puesto = db.session.get(Subarea, subarea_id)
    if not area or not area.activo or not puesto or not puesto.activo or puesto.id_area != area.id_area:
        raise ValueError('Selecciona un área y puesto válidos del catálogo.')
    ids = list(dict.fromkeys(form.getlist('responsables')))
    workers = {w['id']: w for w in personal_real(user, sede_id, turno)}
    if not ids or len(ids) > 100 or any(key not in workers for key in ids):
        raise ValueError('Selecciona responsables reales y activos dentro de tu alcance.')
    cantidad = numero(form.get('cantidad'), 'Cantidad')
    if cantidad <= 0: raise ValueError('La cantidad debe ser mayor que cero.')
    producto_id = form.get('id_producto', '')
    nuevo = producto_id == '__nuevo__'
    if nuevo:
        name = form.get('nombre_producto_nuevo', '').strip()
        if not name: raise ValueError('Escribe el nombre del producto nuevo.')
        unidad_nueva = str(form.get('unidad', 'unidad') or 'unidad').strip()[:50] or 'unidad'
        producto = Producto(id_producto='M' + uuid4().hex[:20], nombre_producto=name[:120],
                            id_area=str(area.id_area), area=area.nombre_area, subarea=puesto.nombre_subarea,
                            unidad=unidad_nueva,
                            costo_unitario=float(numero(form.get('costo_unitario', '0'), 'Costo')), estado='Activo')
        db.session.add(producto)
        db.session.flush()
    else:
        producto = db.session.get(Producto, producto_id)
        if not producto or producto.estado == 'Inactivo': raise ValueError('Producto inválido.')
    costo = numero(producto.costo_unitario or 0, 'Costo')
    total = (cantidad * costo).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    descuento = form.get('descuento') == 'si'
    monto = numero(form.get('monto') or total, 'Monto').quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if descuento else Decimal('0')
    amounts = reparto(monto, len(ids))
    people = [{**workers[key], 'monto': format(amounts[i], '.2f')} for i, key in enumerate(ids)]
    foto, tipo_foto = evidencia(files.get('foto'))
    tipo = str(form.get('tipo_merma', '')).strip()
    if not tipo or len(tipo) > 80: raise ValueError('Selecciona un tipo de merma válido.')
    observaciones = str(form.get('observaciones', '')).strip()
    if len(observaciones) > 5000: raise ValueError('Las observaciones no pueden superar 5000 caracteres.')
    if not nuevo:
        changed = db.session.execute(update(InventarioSede).where(
            InventarioSede.id_sede == sede_id, InventarioSede.id_producto == producto.id_producto,
            InventarioSede.stock_actual >= float(cantidad)
        ).values(stock_actual=InventarioSede.stock_actual - float(cantidad)))
        if changed.rowcount != 1: raise ValueError('Stock insuficiente. Actualiza el producto y revisa la cantidad.')
    merma = Merma(fecha=fecha, mes=fecha.strftime('%Y-%m'), turno=turno, area=area.nombre_area,
                  id_producto=producto.id_producto, tipo_merma=tipo, cantidad=float(cantidad),
                  unidad=producto.unidad or 'unidad', costo_unitario=float(costo), costo_total=float(total),
                  responsable='; '.join(p['nombre'] for p in people)[:100],
                  observaciones=observaciones, id_sede=sede_id,
                  id_usuario=user.id_usuario, bloqueada=True)
    db.session.add(merma)
    db.session.flush()
    db.session.add(MermaDetalle(id_merma=merma.id_merma, clave_envio=token, hora=hora,
                              id_area=area.id_area, id_subarea=puesto.id_subarea,
                              responsables_json=json.dumps(people, ensure_ascii=False),
                              descuento=descuento, monto=monto, foto=foto, foto_tipo=tipo_foto))
    db.session.add(RevisionAprobacion(tipo='merma', id_referencia=merma.id_merma, estado='registrada'))
    if not nuevo:
        db.session.add(MovimientoInventario(id_sede=sede_id, id_producto=producto.id_producto,
                                           cantidad=float(cantidad), tipo='SALIDA', motivo='Merma', id_usuario=user.id_usuario))
    db.session.commit()
    return merma
