"""Registro y edición de incidencias vinculadas al personal real."""
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.exc import IntegrityError

from database import (
    db, Area, CatalogoMerma, Incidencia, IncidenciaDetalle, RevisionAprobacion, Sede, Subarea, Turno,
)
from mermas_service import evidencia, numero, personal_real, reparto

TIPOS_INCIDENCIA = [
    'Tardanza',
    'Falta injustificada',
    'Actitud / Conducta',
    'Incumplimiento de protocolo',
    'Error operativo',
    'Daño a equipos / instalaciones',
    'Otro',
]
GRAVEDADES = ['Leve', 'Media', 'Grave']
QUICK_TEXTS = [
    'Tardanza sin aviso',
    'Falta de protocolo',
    'Error de registro',
    'Ausencia injustificada',
    'Incumplimiento de horario',
]
PROCESOS = {'evaluacion': 'registrada', 'visto': 'vista', 'aprobado': 'aprobada', 'desaprobada': 'rechazada'}
ESTADOS_PROCESO = {'registrada': 'evaluacion', 'vista': 'visto', 'aprobada': 'aprobado', 'rechazada': 'desaprobada'}


def _normalize_gravedad(value):
    raw = str(value or '').strip()
    for item in GRAVEDADES:
        if item.casefold() == raw.casefold():
            return item
    raise ValueError('Selecciona una gravedad válida (Leve, Media o Grave).')


def normalizar_tipo_incidencia(value):
    text = ' '.join(str(value or '').split())
    return text[:1].upper() + text[1:].lower() if text else ''


def tipos_incidencia_disponibles():
    custom = CatalogoMerma.query.filter_by(categoria='tipo_incidencia', activo=True).order_by(CatalogoMerma.nombre).all()
    result, seen = [], set()
    for item in [*TIPOS_INCIDENCIA, *[row.nombre for row in custom]]:
        key = normalizar_tipo_incidencia(item).casefold()
        if not key or key in seen or key == 'otro':
            continue
        seen.add(key)
        result.append(item if item in TIPOS_INCIDENCIA else normalizar_tipo_incidencia(item))
    result.append('Otro')
    return result


def guardar_tipo_incidencia(value):
    raw = ' '.join(str(value or '').split())
    if not raw:
        raise ValueError('Escribe el nuevo tipo de incidencia.')
    if len(raw) > 120:
        raise ValueError('El tipo de incidencia no puede superar 120 caracteres.')
    display = normalizar_tipo_incidencia(raw)
    key = display.casefold()
    if key == 'otro':
        raise ValueError('Escribe un tipo de incidencia distinto de Otro.')
    for base in TIPOS_INCIDENCIA:
        if normalizar_tipo_incidencia(base).casefold() == key:
            return base, False
    rows = CatalogoMerma.query.filter_by(categoria='tipo_incidencia').all()
    existing = next((row for row in rows if normalizar_tipo_incidencia(row.nombre).casefold() == key), None)
    if existing:
        if not existing.activo:
            existing.activo = True
            db.session.commit()
        return normalizar_tipo_incidencia(existing.nombre), False
    item = CatalogoMerma(categoria='tipo_incidencia', nombre=display, activo=True)
    db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = next((row for row in CatalogoMerma.query.filter_by(categoria='tipo_incidencia').all()
                         if normalizar_tipo_incidencia(row.nombre).casefold() == key), None)
        if existing:
            return normalizar_tipo_incidencia(existing.nombre), False
        raise
    return display, True


def registrar_incidencia(form, files, user):
    token = form.get('clave_envio', '').strip()
    if not token or len(token) > 64:
        raise ValueError('Falta la clave de envío. Recarga el formulario.')
    previous = IncidenciaDetalle.query.filter_by(clave_envio=token).first()
    if previous:
        existing = db.session.get(Incidencia, previous.id_incidencia)
        if existing.id_usuario != user.id_usuario:
            raise ValueError('Clave de envío no válida.')
        return existing

    raw_sede = str(form.get('sede', '')).strip()
    if user.rol_nombre == 'admin_general' and raw_sede:
        try:
            sede_id = int(raw_sede)
        except ValueError:
            raise ValueError('Sede inválida.')
    else:
        sede_id = user.id_sede
    if not db.session.get(Sede, sede_id):
        raise ValueError('Sede inválida.')

    try:
        fecha = datetime.strptime(form.get('fecha', ''), '%Y-%m-%d').date()
    except ValueError:
        raise ValueError('Selecciona una fecha válida.')
    try:
        hora = datetime.strptime(form.get('hora', ''), '%H:%M').strftime('%H:%M')
    except ValueError:
        raise ValueError('Ingresa una hora válida (HH:MM).')

    raw_turno = str(form.get('turno') or user.id_turno or '').strip()
    turno = raw_turno or None
    if turno and not db.session.get(Turno, turno):
        raise ValueError('Turno inválido.')

    try:
        area_id, subarea_id = int(form.get('area_id', 0)), int(form.get('subarea_id', 0))
    except (TypeError, ValueError):
        raise ValueError('Selecciona un área y puesto válidos del catálogo.')
    area = db.session.get(Area, area_id)
    puesto = db.session.get(Subarea, subarea_id)
    if not area or not area.activo or not puesto or not puesto.activo or puesto.id_area != area.id_area:
        raise ValueError('Selecciona un área y puesto válidos del catálogo.')

    ids = list(dict.fromkeys(form.getlist('responsables')))
    workers = {
        key: worker for key, worker in
        {w['id']: w for w in personal_real(user, sede_id, turno)}.items()
        if str(worker.get('sedeId')) == str(sede_id)
    }
    if not ids or len(ids) > 100 or any(key not in workers for key in ids):
        raise ValueError('Selecciona involucrados reales y activos dentro de tu alcance.')

    raw_tipo = str(form.get('incidencia') or form.get('tipo_incidencia') or '')
    if not raw_tipo.strip() or len(raw_tipo.strip()) > 120:
        raise ValueError('Selecciona un tipo de incidencia válido.')
    tipo_key = normalizar_tipo_incidencia(raw_tipo).casefold()
    tipo = next((item for item in tipos_incidencia_disponibles()
                 if normalizar_tipo_incidencia(item).casefold() == tipo_key), None)
    if not tipo:
        raise ValueError('Selecciona un tipo de incidencia válido.')
    gravedad = _normalize_gravedad(form.get('gravedad'))

    descuento = form.get('descuento') == 'si'
    if descuento:
        monto = numero(form.get('monto'), 'Monto').quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        if monto <= 0:
            raise ValueError('El monto del descuento debe ser mayor que cero.')
    else:
        monto = Decimal('0.00')
    amounts = reparto(monto, len(ids)) if descuento else [Decimal('0.00') for _ in ids]
    people = [{**workers[key], 'monto': format(amounts[index], '.2f')} for index, key in enumerate(ids)]

    descripcion = str(form.get('descripcion') or form.get('observaciones') or '').strip()
    if not descripcion:
        raise ValueError('Describe el incidente.')
    if len(descripcion) > 5000:
        raise ValueError('La descripción no puede superar 5000 caracteres.')

    foto, tipo_foto = evidencia(files.get('foto'))
    incidencia = Incidencia(
        fecha=fecha, mes=fecha.strftime('%Y-%m'), incidencia=tipo, descripcion=descripcion,
        responsable='; '.join(person['nombre'] for person in people)[:100],
        encargado=user.username, descuento=descuento, monto=float(monto) if descuento else 0.0,
        proceso='evaluacion', id_sede=sede_id, id_usuario=user.id_usuario, bloqueada=True,
    )
    db.session.add(incidencia)
    db.session.flush()
    db.session.add(IncidenciaDetalle(
        id_incidencia=incidencia.id_incidencia, clave_envio=token, hora=hora, turno=turno,
        id_area=area.id_area, id_subarea=puesto.id_subarea,
        responsables_json=json.dumps(people, ensure_ascii=False), gravedad=gravedad,
        foto=foto, foto_tipo=tipo_foto,
    ))
    db.session.add(RevisionAprobacion(
        tipo='incidencia', id_referencia=incidencia.id_incidencia, estado='registrada',
    ))
    db.session.commit()
    return incidencia


def actualizar_incidencia(incidencia, form, user):
    if 'fecha' in form and str(form.get('fecha', '')).strip():
        try:
            incidencia.fecha = datetime.strptime(form.get('fecha').strip(), '%Y-%m-%d').date()
        except ValueError:
            raise ValueError('Selecciona una fecha válida.')
    if 'incidencia' in form and form.get('incidencia', '').strip():
        incidencia.incidencia = form.get('incidencia').strip()[:120]
    if 'descripcion' in form and form.get('descripcion', '').strip():
        incidencia.descripcion = form.get('descripcion').strip()[:5000]
    if 'responsable' in form and form.get('responsable', '').strip():
        incidencia.responsable = form.get('responsable').strip()[:100]
    if 'encargado' in form and form.get('encargado', '').strip():
        incidencia.encargado = form.get('encargado').strip()[:100]

    descuento = form.get('descuento', 'no') == 'si' if 'descuento' in form else incidencia.descuento
    if descuento:
        raw_monto = form.get('monto') if form.get('monto') not in (None, '') else incidencia.monto
        monto = numero(raw_monto, 'Monto').quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        if monto <= 0:
            raise ValueError('El monto del descuento debe ser mayor que cero.')
    else:
        monto = Decimal('0.00')
    incidencia.descuento = descuento
    incidencia.monto = float(monto)
    incidencia.mes = incidencia.fecha.strftime('%Y-%m')

    proceso = str(form.get('proceso') or incidencia.proceso or 'evaluacion').strip().lower()
    if proceso not in PROCESOS:
        proceso = incidencia.proceso or 'evaluacion'
    incidencia.proceso = proceso

    detail = db.session.get(IncidenciaDetalle, incidencia.id_incidencia)
    if detail and detail.responsables_json:
        try:
            people = json.loads(detail.responsables_json)
        except (TypeError, ValueError):
            people = []
        if isinstance(people, list) and people:
            amounts = reparto(monto, len(people)) if (descuento and monto > 0) else [Decimal('0.00') for _ in people]
            for index, person in enumerate(people):
                if isinstance(person, dict):
                    person['monto'] = format(amounts[index], '.2f')
            detail.responsables_json = json.dumps(people, ensure_ascii=False)
        if 'gravedad' in form and str(form.get('gravedad', '')).strip():
            try:
                detail.gravedad = _normalize_gravedad(form.get('gravedad'))
            except ValueError:
                pass

    now = datetime.utcnow()
    revision = RevisionAprobacion.query.filter_by(tipo='incidencia', id_referencia=incidencia.id_incidencia).first()
    new_state = PROCESOS.get(proceso, 'registrada')
    if revision is None and new_state != 'registrada':
        revision = RevisionAprobacion(
            tipo='incidencia', id_referencia=incidencia.id_incidencia, estado=new_state,
            creado_en=now, actualizado_en=now,
        )
        db.session.add(revision)
    if revision is not None:
        revision.estado = new_state
        revision.actualizado_en = now
        if new_state == 'registrada':
            revision.visto_por = None
            revision.visto_en = None
            revision.resuelto_por = None
            revision.resuelto_en = None
            revision.motivo = None
        elif new_state == 'vista':
            if not revision.visto_por:
                revision.visto_por = user.id_usuario
                revision.visto_en = now
            revision.resuelto_por = None
            revision.resuelto_en = None
            revision.motivo = None
        else:
            if not revision.visto_por:
                revision.visto_por = user.id_usuario
                revision.visto_en = now
            revision.resuelto_por = user.id_usuario
            revision.resuelto_en = now
            default_reason = 'Aprobado por Administración General.' if new_state == 'aprobada' else 'Rechazado por Administración General.'
            revision.motivo = str(form.get('motivo') or default_reason).strip()[:1000]

    db.session.commit()
    return incidencia
