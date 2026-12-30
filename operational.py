"""Additive administration and synchronization for the existing Flask modules."""
import hashlib
import json

from flask import abort, g, jsonify, render_template, request, session, Response
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from database import db, Rol, Usuario, Sede, Area, Subarea, AreaSede, AreaSedeRol, SubareaSede, PermisoRol, OperacionLocal, EventoSistema, ArqueoCamaraVinculo

def begin_local_operation():
    # SQLite legacy transaction mode otherwise commits an outermost SAVEPOINT.
    connection = db.session.connection()
    if connection.dialect.name == 'sqlite' and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql('BEGIN')


def reserve_client_operation(client_uuid, payload):
    begin_local_operation()
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    prior = db.session.get(OperacionLocal, client_uuid)
    if not prior:
        try:
            with db.session.begin_nested():
                receipt = OperacionLocal(id=client_uuid, id_usuario=current_user.id_usuario, huella=fingerprint)
                db.session.add(receipt)
                db.session.flush()
            return receipt, False
        except IntegrityError:
            prior = db.session.get(OperacionLocal, client_uuid)
            if not prior:
                raise
    if prior.id_usuario != current_user.id_usuario or prior.huella != fingerprint:
        abort(409, description='La operación cambió. Revisa los datos pendientes.')
    return prior, True


MODULES = ('dashboard', 'productos', 'inventario', 'movimientos', 'pedidos', 'checklist', 'arqueo', 'mermas', 'incidencias', 'cupones', 'horarios', 'ajustes')


def is_warehouse(sede):
    return bool(sede and sede.nombre_sede.strip().casefold() in {'almacen', 'almacén'})


def revoke_camera_pairing(user_id, session_key):
    if user_id and session_key:
        ArqueoCamaraVinculo.query.filter_by(id_usuario=user_id, sesion_pc=session_key).delete()
        db.session.commit()


def register_operations(app, csrf_token):
    @app.get('/api/session/csrf')
    @login_required
    def session_csrf():
        return jsonify(token=csrf_token(), user=current_user.id_usuario)

    @app.before_request
    def reserve_operation():
        if request.method == 'POST':
            g.flash_start = len(session.get('_flashes', []))
        # CSRF has already run. Receipt and business changes commit together.
        if request.method != 'POST' or request.path not in {'/checklist', '/pedidos', '/arqueo'}:
            return
        if not current_user.is_authenticated:
            return
        g.flash_start = len(session.get('_flashes', []))
        operation_id = request.headers.get('X-Operation-ID')
        if not operation_id:
            return
        if len(operation_id) > 80:
            abort(400)
        body = request.get_json(silent=True) if request.is_json else {k: request.form.getlist(k) for k in request.form if k != 'csrf_token'}
        fingerprint = hashlib.sha256(json.dumps([request.full_path, request.headers.get('X-Operation-Date'), body], sort_keys=True).encode()).hexdigest()
        prior = db.session.get(OperacionLocal, operation_id)
        if prior:
            if prior.id_usuario != current_user.id_usuario or prior.huella != fingerprint:
                return jsonify(ok=False, message='La operación cambió. Revisa los datos pendientes.'), 409
            g.replayed = True
            return jsonify(ok=True, duplicate=True) if request.path == '/arqueo' else ('', 204)
        if request.path == '/checklist' and request.form.get('action') == 'qty_set' and 'expected_qty' in request.form:
            from database import DetallePedido
            detail = DetallePedido.query.filter_by(id_detalle=request.form.get('id_detalle', type=int)).with_for_update().first()
            try:
                expected_qty = float(request.form['expected_qty'])
            except ValueError:
                abort(400)
            if detail and abs(float(detail.cantidad_pedida or 0) - expected_qty) > .0001:
                return jsonify(ok=False, message='La cantidad cambió en otro dispositivo. Revisa la lista antes de sincronizar.'), 409
        db.session.add(OperacionLocal(id=operation_id, id_usuario=current_user.id_usuario, huella=fingerprint))
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            return jsonify(ok=False, message='Operación en curso. Reintenta la sincronización.'), 409

    @app.after_request
    def operation_feedback(response):
        if getattr(g, 'replayed', False):
            return response
        if request.method != 'POST' or request.path not in {'/checklist', '/pedidos', '/arqueo', '/inventario', '/inventario/import', '/admin/ajustes', '/admin/permisos', '/admin/usuarios'}:
            return response
        if not current_user.is_authenticated:
            return response
        errors = [message for category, message in session.get('_flashes', [])[getattr(g, 'flash_start', 0):] if category == 'error']
        if errors and request.headers.get('X-Operation-ID'):
            db.session.rollback()
            OperacionLocal.query.filter_by(id=request.headers['X-Operation-ID'], id_usuario=current_user.id_usuario).delete()
            db.session.commit()
            return jsonify(ok=False, message=errors[-1]), 422
        if response.status_code < 400 and not errors:
            module = {'/admin/ajustes': 'ajustes', '/admin/permisos': 'ajustes', '/admin/usuarios': 'ajustes', '/inventario/import': 'inventario'}.get(request.path, request.path[1:])
            source = (request.headers.get('X-Client-ID') or request.form.get('_client_id') or '')[:80]
            db.session.add(EventoSistema(modulo=module, id_sede=current_user.id_sede, id_usuario=current_user.id_usuario, origen=source))
            db.session.commit()
        else:
            db.session.rollback()
        return response

    @app.get('/api/events')
    @login_required
    def events():
        raw = request.headers.get('Last-Event-ID', request.args.get('after', ''))
        last = int(raw) if raw.isdigit() else (db.session.query(db.func.max(EventoSistema.id)).scalar() or 0)
        # A short SSE response releases the HTTP connection and Gunicorn thread.
        # EventSource resumes at the cursor after the retry interval, including
        # when no visible events exist. No sleepers or long-held DB sessions.
        frames = ['retry: 2000\n\n']
        rows = EventoSistema.query.filter(EventoSistema.id > last).order_by(EventoSistema.id).limit(100).all()
        for row in rows:
            last = row.id
            if current_user.can_view(row.modulo) and (row.modulo in {'inventario', 'ajustes'} or current_user.rol_nombre in {'admin_general', 'admin_almacen', 'personal_prod'} or row.id_sede == current_user.id_sede):
                payload = {'module': row.modulo, 'actor': row.id_usuario, 'source': row.origen}
                frames.append(f'id: {row.id}\ndata: {json.dumps(payload)}\n\n')
        frames.append(f'id: {last}\nevent: cursor\ndata: {last}\n\n')
        return Response(''.join(frames), mimetype='text/event-stream', headers={'X-Accel-Buffering': 'no', 'Cache-Control': 'no-store'})

    @app.route('/admin/permisos', methods=['GET', 'POST'])
    @login_required
    def permisos():
        if current_user.rol_nombre != 'admin_general':
            abort(403)
        error = None
        if request.method == 'POST':
            action = request.form.get('action')
            name = request.form.get('nombre', '').strip().lower()
            if action == 'role':
                from catalog_sync_service import save_role_cargo, RoleCargoConflictError
                try:
                    save_role_cargo(db.session, {
                        'nombre': request.form.get('nombre_mostrar', '').strip() or request.form.get('nombre', '').strip(),
                        'nombre_rol': request.form.get('nombre', '').strip(),
                        'areaId': request.form.get('id_area', type=int),
                        'subareaId': request.form.get('id_subarea', type=int),
                        'descripcion': request.form.get('descripcion', '').strip(),
                        'activo': request.form.get('activo', '1') == '1',
                    }, role_id=None, can_edit_permissions=True)
                except (RoleCargoConflictError, ValueError) as exc:
                    db.session.rollback()
                    error = str(exc)
            elif action == 'role_update':
                from catalog_sync_service import save_role_cargo, RoleCargoConflictError
                try:
                    update_payload = {
                        'nombre': request.form.get('nombre_mostrar', '').strip(),
                        'areaId': request.form.get('id_area', type=int),
                        'subareaId': request.form.get('id_subarea', type=int),
                    }
                    if 'descripcion' in request.form:
                        update_payload['descripcion'] = request.form.get('descripcion', '').strip()
                    if 'activo' in request.form:
                        update_payload['activo'] = request.form.get('activo', '1') == '1'
                    save_role_cargo(db.session, update_payload, role_id=request.form.get('id_rol', type=int), can_edit_permissions=True)
                except (RoleCargoConflictError, ValueError) as exc:
                    db.session.rollback()
                    error = str(exc)
            elif action == 'subarea':
                area = db.session.get(Area, request.form.get('id_area', type=int))
                subarea_name = name
                from catalog_sync_service import catalog_key
                subarea_key = catalog_key(subarea_name)
                if not area or not subarea_name or len(subarea_name) > 80:
                    error = 'Selecciona un área y escribe una subárea válida.'
                elif any((row.nombre_normalizado or catalog_key(row.nombre_subarea)) == subarea_key
                         for row in Subarea.query.filter_by(id_area=area.id_area).all()):
                    error = 'La subárea ya existe en esa área.'
                else:
                    db.session.add(Subarea(id_area=area.id_area, nombre_subarea=subarea_name,
                                           nombre_normalizado=subarea_key,
                                           tipo_subarea=request.form.get('tipo_subarea', 'ambos').strip() or 'ambos',
                                           activo=True))
            elif action == 'area_update':
                area = db.session.get(Area, request.form.get('id_area', type=int))
                display = request.form.get('nombre', '').strip()
                if not area or not display:
                    error = 'Datos de área inválidos.'
                else:
                    from catalog_sync_service import catalog_key
                    area.nombre_area = display
                    area.nombre_normalizado = catalog_key(display)
                    area.activo = request.form.get('activo', '1') == '1'
            elif action == 'subarea_update':
                subarea = db.session.get(Subarea, request.form.get('id_subarea', type=int))
                area = db.session.get(Area, request.form.get('id_area', type=int))
                display = request.form.get('nombre', '').strip()
                if not subarea or not area or not display:
                    error = 'Datos de subárea inválidos.'
                else:
                    from catalog_sync_service import catalog_key
                    subarea.nombre_subarea = display
                    subarea.nombre_normalizado = catalog_key(display)
                    subarea.id_area = area.id_area
                    if 'tipo_subarea' in request.form and request.form.get('tipo_subarea') in {'fisica', 'puesto', 'ambos'}:
                        subarea.tipo_subarea = request.form.get('tipo_subarea')
                    subarea.activo = request.form.get('activo', '1') == '1'
            elif action in {'area', 'area_roles'}:
                sede = db.session.get(Sede, request.form.get('id_sede', type=int))
                if not sede:
                    abort(400)
                if action == 'area':
                    if not name or len(name) > 50:
                        abort(400)
                    from catalog_sync_service import catalog_key
                    area_key = catalog_key(name)
                    area = next((row for row in Area.query.all()
                                 if (row.nombre_normalizado or catalog_key(row.nombre_area)) == area_key), None)
                    if not area:
                        area = Area(nombre_area=name, nombre_normalizado=area_key, activo=True)
                        db.session.add(area)
                        db.session.flush()
                    subarea_name = request.form.get('nombre_subarea', '').strip().lower()
                    if subarea_name and not Subarea.query.filter_by(id_area=area.id_area, nombre_subarea=subarea_name).first():
                        from catalog_sync_service import catalog_key
                        db.session.add(Subarea(id_area=area.id_area, nombre_subarea=subarea_name,
                                               nombre_normalizado=catalog_key(subarea_name), activo=True))
                    if not db.session.get(AreaSede, (sede.id_sede, area.id_area)):
                        db.session.add(AreaSede(id_sede=sede.id_sede, id_area=area.id_area))
                else:
                    area_id = request.form.get('id_area', type=int)
                    if not db.session.get(AreaSede, (sede.id_sede, area_id)):
                        abort(400)
                    ids = request.form.getlist('roles', type=int)
                    if any(not db.session.get(Rol, rid) for rid in ids):
                        abort(400)
                    AreaSedeRol.query.filter_by(id_sede=sede.id_sede, id_area=area_id).delete()
                    for rid in set(ids):
                        db.session.add(AreaSedeRol(id_sede=sede.id_sede, id_area=area_id, id_rol=rid))
            elif action == 'matrix':
                role = db.session.get(Rol, request.form.get('id_rol', type=int))
                if not role or role.nombre_rol == 'admin_general':
                    abort(400)
                for module in MODULES:
                    read = request.form.get(f'{module}_read') == 'on'
                    write = request.form.get(f'{module}_write') == 'on'
                    permission = db.session.get(PermisoRol, (role.id_rol, module))
                    if not permission:
                        permission = PermisoRol(id_rol=role.id_rol, modulo=module)
                        db.session.add(permission)
                    permission.lectura, permission.escritura = read or write, write
            else:
                abort(400)
            if not error:
                db.session.commit()
                from catalog_sync_service import (
                    ensure_role_catalog,
                    propagate_catalog_names,
                    sync_subareas_sede_to_agenda_assignments,
                )
                if action in {'area_update', 'subarea_update'}:
                    propagate_catalog_names(db.session)
                if action == 'area' and request.form.get('id_sede', type=int):
                    sync_subareas_sede_to_agenda_assignments(db.session, request.form.get('id_sede', type=int))
                ensure_role_catalog(db.session)
                db.session.commit()
        roles = Rol.query.order_by(Rol.nombre_rol).all()
        selected_id = request.values.get('id_rol', type=int)
        selected = db.session.get(Rol, selected_id) if selected_id else None
        if not selected:
            selected = next((r for r in roles if r.nombre_rol != 'admin_general'), roles[0])
        scopes = db.session.query(AreaSede, Sede, Area).join(Sede, Sede.id_sede == AreaSede.id_sede).join(Area, Area.id_area == AreaSede.id_area).filter(Area.activo.is_(True)).all()
        assigned = {(r.id_sede, r.id_area, r.id_rol) for r in AreaSedeRol.query.all()}
        subarea_links = {(r.id_sede, r.id_area, r.id_subarea) for r in SubareaSede.query.filter_by(activo=True).all()}
        sample = Usuario(id_rol=selected.id_rol)
        # Detached sample evaluates legacy defaults without adding a user to the role.
        from sqlalchemy.orm.attributes import set_committed_value
        set_committed_value(sample, 'rol', selected)
        from catalog_sync_service import serialize_role_cargo
        role_cargo_items = [serialize_role_cargo(role, db.session) for role in roles]
        return render_template('admin/permisos.html', roles=roles, role_cargo_items=role_cargo_items,
                               selected=selected, modules=MODULES, sample=sample,
                               sedes=Sede.query.order_by(Sede.nombre_sede).all(),
                               areas=Area.query.filter_by(activo=True).order_by(Area.nombre_area).all(),
                               subareas=Subarea.query.filter_by(activo=True).order_by(Subarea.nombre_subarea).all(),
                               scopes=scopes, assigned=assigned, subarea_links=subarea_links,
                               error=error, saved=request.method == 'POST' and not error)
