"""Documentos revisables (incidencias y mermas) para la bandeja de Solicitudes.

Mantiene una línea de tiempo de 3 pasos (Registrada -> Vista -> Resuelta) sin
modificar las tablas históricas: usa `RevisionAprobacion` como estado de flujo y
`IncidenciaDetalle`/`MermaDetalle` para el detalle estructurado.
"""
import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from database import (
    db, AgendaAuditoria, Area, Incidencia, IncidenciaDetalle, Merma, MermaDetalle,
    Producto, RevisionAprobacion, Sede, Subarea, Turno, Usuario,
)
from mermas_service import reparto

HR_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}
ROLE_LABELS = {
    'admin_general': 'Admin General', 'rrhh': 'RR. HH.', 'personal_rrhh': 'RR. HH.',
    'recursos_humanos': 'RR. HH.', 'admin_sala': 'Admin Sala', 'admin_almacen': 'Admin Almacén',
}
ESTADO_LABELS = {'registrada': 'Registrada', 'vista': 'Vista', 'aprobada': 'Aprobada', 'rechazada': 'Rechazada'}
LEGACY_PROCESO = {'evaluacion': 'registrada', 'visto': 'vista', 'aprobado': 'aprobada', 'desaprobada': 'rechazada'}
LIMA = ZoneInfo('America/Lima')
TIPOS_DOCUMENTO = ('incidencia', 'merma')


class DocumentoError(Exception):
    def __init__(self, status, error, message):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message


def _ctx():
    return {'areas': {}, 'subareas': {}, 'turnos': {}, 'users': {}, 'productos': {}, 'sedes': {}}


def _cached(ctx, bucket, model, ident):
    if ident in (None, ''):
        return None
    cache = ctx[bucket]
    if ident not in cache:
        cache[ident] = db.session.get(model, ident)
    return cache[ident]


def _fmt_dt(value):
    if not value:
        return ''
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(LIMA).strftime('%d/%m/%Y %H:%M')


def _iso(value):
    return value.isoformat() if value else ''


def _user_info(user_id, ctx):
    if not user_id:
        return '', ''
    actor = _cached(ctx, 'users', Usuario, user_id)
    if not actor:
        return str(user_id), ''
    return actor.username or str(user_id), ROLE_LABELS.get(actor.rol_nombre, actor.rol_nombre or '')


def _site_name(sede_id, ctx):
    site = _cached(ctx, 'sedes', Sede, sede_id)
    return site.nombre_sede if site else ''


def _turno_name(turno_id, ctx):
    if not turno_id:
        return ''
    turno = _cached(ctx, 'turnos', Turno, turno_id)
    return turno.nombre_turno if turno else str(turno_id)


def _codigo(tipo, ref_id):
    return f"{'INC' if tipo == 'incidencia' else 'MER'}-{int(ref_id):05d}"


def _state_for(tipo, row, revision):
    if revision and revision.estado in ESTADO_LABELS:
        return revision.estado
    if tipo == 'incidencia':
        return LEGACY_PROCESO.get(str(getattr(row, 'proceso', '') or '').lower(), 'registrada')
    return 'registrada'


def _parse_people(raw, fallback_text):
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [p for p in parsed if isinstance(p, dict) and str(p.get('nombre') or '').strip()]
        except (TypeError, ValueError):
            pass
    names = [part.strip() for part in str(fallback_text or '').split(';') if part.strip()]
    return [{'nombre': name, 'cargo': ''} for name in names]


def _build_people(raw_people, total_amount, descuento):
    people = [{
        'nombre': str(p.get('nombre') or '').strip() or 'Sin nombre',
        'cargo': str(p.get('cargo') or '').strip(),
        'monto': None,
        'monto_texto': '',
    } for p in raw_people]
    total = Decimal(str(total_amount or 0)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if descuento and total > 0 and people:
        amounts = reparto(total, len(people))
        for i, person in enumerate(people):
            person['monto'] = float(amounts[i])
            person['monto_texto'] = f'S/ {amounts[i]:.2f}'
    return people


def _per_person_text(total_amount, people, descuento):
    if not descuento or not people:
        return ''
    total = Decimal(str(total_amount or 0)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if total <= 0:
        return ''
    amounts = reparto(total, len(people))
    text = f'S/ {amounts[0]:.2f} c/u'
    if any(amount != amounts[0] for amount in amounts):
        text += ' (aprox.)'
    return text


def _timeline(state, *, reg_fecha, reg_actor, reg_rol, revision, motivo, ctx):
    visto_done = state in ('vista', 'aprobada', 'rechazada')
    v_actor, v_rol = ('', '')
    if revision and revision.visto_por:
        v_actor, v_rol = _user_info(revision.visto_por, ctx)
    resolved = state in ('aprobada', 'rechazada')
    r_actor, r_rol = ('', '')
    if revision and revision.resuelto_por:
        r_actor, r_rol = _user_info(revision.resuelto_por, ctx)
    resultado = 'Aprobada' if state == 'aprobada' else ('Rechazada' if state == 'rechazada' else '')
    return [
        {
            'key': 'registrada', 'label': 'Registrada / En proceso', 'icon': 'fa-file-lines',
            'state': 'done', 'done': True, 'resultado': '',
            'fecha': reg_fecha or '', 'actor': reg_actor or '', 'rol': reg_rol or '', 'detalle': '',
        },
        {
            'key': 'vista', 'label': 'Vista por RR. HH. / Admin', 'icon': 'fa-eye',
            'state': 'done' if visto_done else 'current', 'done': visto_done, 'resultado': '',
            'fecha': _fmt_dt(revision.visto_en) if (visto_done and revision and revision.visto_en) else '',
            'actor': v_actor if visto_done else '', 'rol': v_rol if visto_done else '',
            'detalle': '',
        },
        {
            'key': 'resolucion', 'label': 'Resuelta: Aprobada / Rechazada',
            'icon': 'fa-circle-xmark' if state == 'rechazada' else 'fa-circle-check',
            'state': 'rejected' if state == 'rechazada' else ('done' if resolved else 'pending'),
            'done': resolved, 'resultado': resultado,
            'fecha': _fmt_dt(revision.resuelto_en) if (resolved and revision and revision.resuelto_en) else '',
            'actor': r_actor if resolved else '', 'rol': r_rol if resolved else '',
            'detalle': (motivo or '') if resolved else '',
        },
    ]


def _common_document(tipo, row, *, state, codigo, titulo, people, descuento, monto_total,
                     descripcion, motivo_card, reg_fecha, reg_actor, reg_rol, turno, hora,
                     sede, revision, motivo_resolucion, evidencia_url, tiene_foto,
                     clasificacion, producto, user, ctx, extra=None):
    resolved = state in ('aprobada', 'rechazada')
    visto = state in ('vista', 'aprobada', 'rechazada')
    v_actor, v_rol = _user_info(revision.visto_por, ctx) if (revision and revision.visto_por) else ('', '')
    r_actor, r_rol = _user_info(revision.resuelto_por, ctx) if (revision and revision.resuelto_por) else ('', '')
    fecha_iso = row.fecha.isoformat()
    fecha_texto = row.fecha.strftime('%d/%m/%Y')
    evidencias = [{'url': evidencia_url, 'nombre': 'Evidencia fotográfica'}] if evidencia_url else []
    doc = {
        'tipo': tipo,
        'tipo_label': 'Incidencia' if tipo == 'incidencia' else 'Merma',
        'es_documento': True,
        'origen': tipo,
        'id_solicitud': row.id_incidencia if tipo == 'incidencia' else row.id_merma,
        'id': row.id_incidencia if tipo == 'incidencia' else row.id_merma,
        'codigo': codigo,
        'titulo': titulo,
        'trabajador': people[0]['nombre'] if people else (row.responsable or 'Sin ficha'),
        'cargo': people[0]['cargo'] if people else '',
        'sede': sede,
        'sede_destino': '',
        'fecha': fecha_iso,
        'fecha_texto': fecha_texto,
        'fecha_hora_texto': reg_fecha,
        'fecha_inicio': fecha_iso,
        'fecha_fin': fecha_iso,
        'hora': hora,
        'turno': turno,
        'encargado': reg_actor,
        'registrado_por': reg_actor,
        'registrado_rol': reg_rol,
        'estado': ESTADO_LABELS.get(state, 'Registrada'),
        'estado_key': state,
        'resuelto': resolved,
        'visto': visto,
        'visto_por': revision.visto_por if (revision and revision.visto_por) else '',
        'visto_actor': v_actor,
        'visto_rol': v_rol,
        'visto_en': _iso(revision.visto_en) if revision else '',
        'revisado_por': revision.resuelto_por if (revision and revision.resuelto_por) else '',
        'revisado_rol': r_rol,
        'revisado_en': _iso(revision.resuelto_en) if revision else '',
        'motivo': motivo_card,
        'motivo_resolucion': motivo_resolucion,
        'descripcion': descripcion,
        'observaciones': descripcion,
        'pasos': _timeline(state, reg_fecha=reg_fecha, reg_actor=reg_actor, reg_rol=reg_rol,
                           revision=revision, motivo=motivo_resolucion, ctx=ctx),
        'involucrados': people,
        'personas': len(people),
        'descuento': bool(descuento),
        'monto': round(float(monto_total or 0), 2),
        'monto_texto': f'S/ {float(monto_total or 0):.2f}',
        'monto_por_persona': _per_person_text(monto_total, people, descuento),
        'clasificacion': clasificacion,
        'producto': producto,
        'evidencia_url': evidencia_url,
        'evidencias': evidencias,
        'tiene_foto': bool(tiene_foto),
        'puede_resolver': bool(user and user.rol_nombre in HR_ROLES and not resolved),
    }
    if extra:
        doc.update(extra)
    return doc


def _build_incidencia(row, detail, revision, user=None, ctx=None):
    ctx = ctx or _ctx()
    state = _state_for('incidencia', row, revision)
    area = _cached(ctx, 'areas', Area, detail.id_area if detail else None)
    subarea = _cached(ctx, 'subareas', Subarea, detail.id_subarea if detail else None)
    raw_people = _parse_people(detail.responsables_json if detail else None, row.responsable)
    descuento = bool(row.descuento)
    monto_total = float(row.monto or 0) if descuento else 0.0
    people = _build_people(raw_people, monto_total, descuento)
    reg_actor, reg_rol = _user_info(row.id_usuario, ctx)
    reg_actor = row.encargado or reg_actor
    hora = detail.hora if detail else ''
    turno = _turno_name(detail.turno, ctx) if detail else ''
    reg_fecha = f"{row.fecha.strftime('%d/%m/%Y')}{' ' + hora if hora else ''}"
    tiene_foto = bool(detail and detail.foto)
    evidencia_url = f'/incidencias/{row.id_incidencia}/evidencia' if tiene_foto else ''
    clasificacion = {
        'tipo': row.incidencia or '',
        'gravedad': (detail.gravedad if detail else '') or 'No especificada',
        'area': area.nombre_area if area else '',
        'subarea': subarea.nombre_subarea if subarea else '',
    }
    return _common_document(
        'incidencia', row, state=state,
        codigo=_codigo('incidencia', row.id_incidencia),
        titulo=row.incidencia or 'Incidencia',
        people=people, descuento=descuento, monto_total=monto_total,
        descripcion=row.descripcion or '', motivo_card=row.incidencia or '',
        reg_fecha=reg_fecha, reg_actor=reg_actor, reg_rol=reg_rol,
        turno=turno, hora=hora, sede=_site_name(row.id_sede, ctx),
        revision=revision, motivo_resolucion=(revision.motivo if revision else '') or '',
        evidencia_url=evidencia_url, tiene_foto=tiene_foto,
        clasificacion=clasificacion, producto=None, user=user, ctx=ctx,
    )


def _build_merma(row, detail, revision, user=None, ctx=None):
    ctx = ctx or _ctx()
    state = _state_for('merma', row, revision)
    area = _cached(ctx, 'areas', Area, detail.id_area if detail else None)
    subarea = _cached(ctx, 'subareas', Subarea, detail.id_subarea if detail else None)
    raw_people = _parse_people(detail.responsables_json if detail else None, row.responsable)
    descuento = bool(detail.descuento) if detail else False
    monto_total = float(detail.monto or 0) if (detail and descuento) else 0.0
    people = _build_people(raw_people, monto_total, descuento)
    reg_actor, reg_rol = _user_info(row.id_usuario, ctx)
    product = _cached(ctx, 'productos', Producto, row.id_producto)
    producto_nombre = product.nombre_producto if product else (row.id_producto or 'Producto')
    hora = detail.hora if detail else ''
    turno = _turno_name(row.turno, ctx)
    reg_fecha = f"{row.fecha.strftime('%d/%m/%Y')}{' ' + hora if hora else ''}"
    tiene_foto = bool(detail and detail.foto)
    evidencia_url = f'/mermas/{row.id_merma}/evidencia' if tiene_foto else ''
    producto = {
        'nombre': producto_nombre,
        'cantidad': float(row.cantidad or 0),
        'unidad': row.unidad or 'unidad',
        'costo_unitario': float(row.costo_unitario or 0),
        'costo_total': float(row.costo_total or 0),
        'costo_unitario_texto': f'S/ {float(row.costo_unitario or 0):.2f}',
        'costo_total_texto': f'S/ {float(row.costo_total or 0):.2f}',
        'tipo_merma': row.tipo_merma or '',
    }
    clasificacion = {
        'tipo': row.tipo_merma or '',
        'gravedad': '',
        'area': area.nombre_area if area else (row.area or ''),
        'subarea': subarea.nombre_subarea if subarea else '',
    }
    return _common_document(
        'merma', row, state=state,
        codigo=_codigo('merma', row.id_merma),
        titulo=row.tipo_merma or 'Merma',
        people=people, descuento=descuento, monto_total=monto_total,
        descripcion=row.observaciones or '',
        motivo_card=f'{row.tipo_merma or "Merma"} · {producto_nombre}',
        reg_fecha=reg_fecha, reg_actor=reg_actor, reg_rol=reg_rol,
        turno=turno, hora=hora, sede=_site_name(row.id_sede, ctx),
        revision=revision, motivo_resolucion=(revision.motivo if revision else '') or '',
        evidencia_url=evidencia_url, tiene_foto=tiene_foto,
        clasificacion=clasificacion, producto=producto, user=user, ctx=ctx,
    )


def documentos_incidencia(rows, user=None):
    rows = list(rows or [])
    ids = [row.id_incidencia for row in rows]
    if not ids:
        return {}
    details = {d.id_incidencia: d for d in IncidenciaDetalle.query.filter(IncidenciaDetalle.id_incidencia.in_(ids)).all()}
    revisions = {r.id_referencia: r for r in RevisionAprobacion.query.filter(
        RevisionAprobacion.tipo == 'incidencia', RevisionAprobacion.id_referencia.in_(ids)).all()}
    ctx = _ctx()
    return {
        row.id_incidencia: _build_incidencia(row, details.get(row.id_incidencia),
                                              revisions.get(row.id_incidencia), user, ctx)
        for row in rows
    }


def documentos_merma(rows, user=None):
    rows = list(rows or [])
    ids = [row.id_merma for row in rows]
    if not ids:
        return {}
    details = {d.id_merma: d for d in MermaDetalle.query.filter(MermaDetalle.id_merma.in_(ids)).all()}
    revisions = {r.id_referencia: r for r in RevisionAprobacion.query.filter(
        RevisionAprobacion.tipo == 'merma', RevisionAprobacion.id_referencia.in_(ids)).all()}
    ctx = _ctx()
    return {
        row.id_merma: _build_merma(row, details.get(row.id_merma), revisions.get(row.id_merma), user, ctx)
        for row in rows
    }


def _can_access(row, tipo, user):
    if not user or not getattr(user, 'rol_nombre', None):
        return False
    if user.rol_nombre in HR_ROLES:
        return True
    same_site = row.id_sede == user.id_sede
    if not same_site:
        return False
    if user.rol_nombre in {'admin_sala', 'admin_almacen'}:
        return True
    can_view = getattr(user, 'can_view', None)
    return bool(can_view(tipo)) if callable(can_view) else False


def _load(tipo, ref_id):
    if tipo == 'incidencia':
        row = db.session.get(Incidencia, ref_id)
        detail = db.session.get(IncidenciaDetalle, ref_id) if row else None
    elif tipo == 'merma':
        row = db.session.get(Merma, ref_id)
        detail = db.session.get(MermaDetalle, ref_id) if row else None
    else:
        return None, None, None
    if not row:
        return None, None, None
    revision = RevisionAprobacion.query.filter_by(tipo=tipo, id_referencia=ref_id).first()
    return row, detail, revision


def _build(tipo, row, detail, revision, user):
    ctx = _ctx()
    if tipo == 'incidencia':
        return _build_incidencia(row, detail, revision, user, ctx)
    return _build_merma(row, detail, revision, user, ctx)


def obtener_documento(tipo, ref_id, user):
    if tipo not in TIPOS_DOCUMENTO:
        raise DocumentoError(404, 'not_found', 'Documento no encontrado.')
    row, detail, revision = _load(tipo, ref_id)
    if not row:
        raise DocumentoError(404, 'not_found', 'El documento ya no existe.')
    if not _can_access(row, tipo, user):
        raise DocumentoError(403, 'forbidden', 'No tienes permiso para ver este documento.')
    return _build(tipo, row, detail, revision, user)


def listar_documentos_bandeja(user):
    inc_query = Incidencia.query
    merma_query = Merma.query
    if user.rol_nombre not in HR_ROLES:
        inc_query = inc_query.filter_by(id_sede=user.id_sede)
        merma_query = merma_query.filter_by(id_sede=user.id_sede)
    docs = list(documentos_incidencia(inc_query.all(), user).values())
    docs.extend(documentos_merma(merma_query.all(), user).values())
    docs.sort(key=lambda doc: (doc.get('fecha') or '', doc.get('hora') or '', doc.get('id_solicitud') or 0), reverse=True)
    return docs


def marcar_vista(tipo, ref_id, user):
    if tipo not in TIPOS_DOCUMENTO:
        raise DocumentoError(404, 'not_found', 'Documento no encontrado.')
    row, detail, revision = _load(tipo, ref_id)
    if not row:
        raise DocumentoError(404, 'not_found', 'El documento ya no existe.')
    if not _can_access(row, tipo, user):
        raise DocumentoError(403, 'forbidden', 'No tienes permiso para ver este documento.')
    state = _state_for(tipo, row, revision)
    if state in ('aprobada', 'rechazada'):
        return _build(tipo, row, detail, revision, user), True
    if state == 'vista' and revision and revision.estado == 'vista' and revision.visto_por:
        return _build(tipo, row, detail, revision, user), True
    now = datetime.utcnow()
    if revision is None:
        revision = RevisionAprobacion(tipo=tipo, id_referencia=ref_id, estado='vista',
                                      visto_por=user.id_usuario, visto_en=now,
                                      creado_en=now, actualizado_en=now)
        db.session.add(revision)
    else:
        revision.estado = 'vista'
        revision.visto_por = user.id_usuario
        revision.visto_en = now
        revision.actualizado_en = now
    if tipo == 'incidencia' and str(row.proceso or '').lower() in ('', 'evaluacion'):
        row.proceso = 'visto'
    db.session.add(AgendaAuditoria(
        id_usuario=user.id_usuario, accion=('marcar_vista_' + tipo)[:40], entidad=tipo,
        detalle_json=json.dumps({'id': ref_id, 'codigo': _codigo(tipo, ref_id)}, ensure_ascii=False),
    ))
    db.session.commit()
    return _build(tipo, row, detail, revision, user), False


def resolver_documento(tipo, ref_id, accion, motivo, user):
    if not user or user.rol_nombre not in HR_ROLES:
        raise DocumentoError(403, 'forbidden', 'Solo RR. HH. o Administración General puede resolver.')
    if tipo not in TIPOS_DOCUMENTO:
        raise DocumentoError(404, 'not_found', 'Documento no encontrado.')
    if accion not in ('aprobar', 'rechazar'):
        raise DocumentoError(400, 'invalid_action', 'Acción inválida.')
    motivo_text = str(motivo or '').strip()
    if accion == 'rechazar' and not motivo_text:
        raise DocumentoError(400, 'reason_required', 'Indica el motivo de rechazo.')
    if len(motivo_text) > 1000:
        raise DocumentoError(400, 'invalid_reason', 'El motivo no puede superar 1000 caracteres.')
    if accion == 'aprobar' and not motivo_text:
        motivo_text = 'Aprobado por RR. HH. / Admin General.'
    row, detail, revision = _load(tipo, ref_id)
    if not row:
        raise DocumentoError(404, 'not_found', 'El documento ya no existe.')
    if not _can_access(row, tipo, user):
        raise DocumentoError(403, 'forbidden', 'No tienes permiso para resolver este documento.')
    state = _state_for(tipo, row, revision)
    if state in ('aprobada', 'rechazada'):
        raise DocumentoError(409, 'invalid_state', 'El documento ya fue resuelto.')
    if state != 'vista':
        raise DocumentoError(409, 'not_viewed', 'Abre el documento y márcalo como Vista antes de resolverlo.')
    now = datetime.utcnow()
    if revision is None:
        revision = RevisionAprobacion(tipo=tipo, id_referencia=ref_id, estado='registrada',
                                      creado_en=now, actualizado_en=now)
        db.session.add(revision)
    revision.estado = 'aprobada' if accion == 'aprobar' else 'rechazada'
    revision.resuelto_por = user.id_usuario
    revision.resuelto_en = now
    revision.motivo = motivo_text
    revision.actualizado_en = now
    if tipo == 'incidencia':
        row.proceso = 'aprobado' if accion == 'aprobar' else 'desaprobada'
    db.session.add(AgendaAuditoria(
        id_usuario=user.id_usuario,
        accion=(('aprobar_' if accion == 'aprobar' else 'rechazar_') + tipo)[:40],
        entidad=tipo,
        detalle_json=json.dumps({'id': ref_id, 'codigo': _codigo(tipo, ref_id), 'motivo': motivo_text}, ensure_ascii=False),
    ))
    db.session.commit()
    return _build(tipo, row, detail, revision, user)
