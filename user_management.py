"""User administration, with validation shared by new and legacy entry points."""
import re
from urllib.parse import urlsplit

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from database import db, Usuario, Rol, Sede, Turno

ROLE_LABELS = {
    'admin_general': 'Administrador General',
    'admin_sala': 'Administrador de Sede',
    'rrhh': 'RR. HH.',
    'cajera': 'Cajera',
    'bartender': 'Bartender',
    'cocinero': 'Cocinero',
    'personal_prod': 'Personal de Producción',
    'admin_almacen': 'Administrador de Producción',
}
COOK_AREAS = {
    'cocina_caliente': 'Cocinero de Caliente',
    'cocina_fria': 'Cocinero de Frío',
    'cocina_general': 'Cocinero General',
}


def can_change_site(user):
    return user.rol_nombre in {'admin_sala', 'cajera'} and bool(user.puede_cambiar_sede)


def can_change_shift(user):
    return user.rol_nombre in {'admin_sala', 'cajera'} and bool(user.puede_cambiar_turno)


def can_rotate(user):
    return can_change_site(user) or can_change_shift(user)


SHIFT_OPTIONS = (('MANANA', 'Mañana'), ('NOCHE', 'Noche'), ('NA', 'N/A'))


def canonical_shifts():
    rows = {row.id_turno: row for row in Turno.query.filter(Turno.id_turno.in_([key for key, _ in SHIFT_OPTIONS])).all()}
    return [rows[key] for key, _ in SHIFT_OPTIONS if key in rows]


def migrate_user_settings():
    """Idempotent migration; keep historical shift IDs to avoid merging unique scopes."""
    import unicodedata
    def normalized(value):
        value = ''.join(c for c in unicodedata.normalize('NFD', value or '') if not unicodedata.combining(c))
        return value.strip().casefold().removeprefix('turno ').strip()
    aliases = {'manana': 'MANANA', 'noche': 'NOCHE', 'n/a': 'NA', 'na': 'NA'}
    labels = dict(SHIFT_OPTIONS)
    mapping = {}
    for shift in Turno.query.all():
        key = shift.id_turno if shift.id_turno in labels else aliases.get(normalized(shift.nombre_turno)) or aliases.get(normalized(shift.id_turno))
        if key:
            mapping[shift.id_turno] = key
            shift.nombre_turno = labels[key]
    for key, label in SHIFT_OPTIONS:
        row = db.session.get(Turno, key)
        if not row:
            db.session.add(Turno(id_turno=key, nombre_turno=label))
        else:
            row.nombre_turno = label
    db.session.flush()
    for old, key in mapping.items():
        if old != key:
            Usuario.query.filter_by(id_turno=old).update({'id_turno': key}, synchronize_session=False)
    # Consume the deprecated flag after copying it. Later restarts cannot undo
    # independent revocations made by an administrator.
    Usuario.query.filter(Usuario.puede_cambiar_turno_sede.is_(True)).update({
        'puede_cambiar_sede': True, 'puede_cambiar_turno': True,
        'puede_cambiar_turno_sede': False,
    }, synchronize_session=False)
    db.session.flush()


class SessionUser:
    """Expose session scope without changing the mapped assignment or its history."""
    def __init__(self, user, site, shift):
        object.__setattr__(self, '_user', user)
        object.__setattr__(self, '_scope', dict(id_sede=site.id_sede, id_turno=shift.id_turno, sede=site, turno=shift))

    def __getattr__(self, name):
        if name in self._scope:
            return self._scope[name]
        return getattr(self._user, name)

    def __setattr__(self, name, value):
        setattr(self._user, name, value)

    @property
    def turno_nombre(self):
        return self.turno.nombre_turno

    def can_view(self, vista):
        return Usuario.can_view(self, vista)

    def can_write(self, modulo, action='insert'):
        return Usuario.can_write(self, modulo, action)


def apply_session_scope(user):
    """Apply only to this request; never write session choices to the user's assignment."""
    scope = session.get('user_scope')
    assignment = [user.id_sede, user.id_turno, user.id_rol] if user else []
    if scope and user and can_rotate(user) and scope.get('user') == user.id_usuario and scope.get('assignment') == assignment:
        site_id = scope.get('site') if can_change_site(user) else user.id_sede
        shift_id = scope.get('shift') if can_change_shift(user) else user.id_turno
        site = db.session.get(Sede, site_id)
        shift = db.session.get(Turno, shift_id)
        if site and shift:
            session['user_scope'] = {**scope, 'site': site_id, 'shift': shift_id}
            return SessionUser(user, site, shift)
    session.pop('user_scope', None)
    return user


def role_label(value):
    return ROLE_LABELS.get(value, (value or 'Sin rol').replace('_', ' ').title())


def valid_password(value):
    return len(value) >= 8 and bool(re.search(r'[a-zA-Z]', value)) and bool(re.search(r'[0-9]', value))


def register_users(app, rename_user, allowed_views):
    app.jinja_env.filters['role_label'] = role_label

    @app.before_request
    def check_operation_scope():
        if request.method != 'POST' or not current_user.is_authenticated:
            return
        site = request.headers.get('X-Operation-Site', request.form.get('_operation_site'))
        shift = request.headers.get('X-Operation-Shift', request.form.get('_operation_shift'))
        if (site is not None and site != str(current_user.id_sede or '')) or (shift is not None and shift != str(current_user.id_turno or '')):
            return jsonify(ok=False, message='La sede o el turno de esta operación cambió. Vuelve a su ubicación original para sincronizar.'), 409

    @app.context_processor
    def rotation_context():
        enabled = current_user.is_authenticated and can_rotate(current_user)
        return dict(can_rotate_session=enabled,
                    can_change_session_site=enabled and can_change_site(current_user),
                    can_change_session_shift=enabled and can_change_shift(current_user),
                    rotation_sites=Sede.query.order_by(Sede.nombre_sede).all() if enabled else [],
                    rotation_shifts=canonical_shifts() if enabled else [])

    @app.post('/sesion/ubicacion')
    @login_required
    def cambiar_ubicacion():
        if not can_rotate(current_user):
            abort(403)
        site_id = request.form.get('id_sede', current_user.id_sede, type=int)
        shift_id = request.form.get('id_turno', current_user.id_turno)
        if (site_id != current_user.id_sede and not can_change_site(current_user)) or (shift_id != current_user.id_turno and not can_change_shift(current_user)):
            abort(403)
        site = db.session.get(Sede, site_id)
        shift = db.session.get(Turno, shift_id)
        if not site or not shift:
            abort(400)
        if shift_id not in dict(SHIFT_OPTIONS):
            abort(400)
        assignment = db.session.execute(db.select(Usuario.id_sede, Usuario.id_turno, Usuario.id_rol).where(Usuario.id_usuario == current_user.id_usuario)).one()
        session['user_scope'] = dict(user=current_user.id_usuario, site=site.id_sede, shift=shift.id_turno, assignment=list(assignment))
        flash('Sede y turno activos actualizados para esta sesión.', 'ok')
        destination = request.form.get('next', '')
        parsed_destination = urlsplit(destination)
        if (destination.startswith('/') and not destination.startswith('//')
                and not parsed_destination.scheme and not parsed_destination.netloc
                and '\\' not in destination):
            return redirect(destination)
        return redirect(url_for('dashboard'))

    @app.route('/admin/usuarios', methods=['GET', 'POST'])
    @login_required
    def usuarios():
        if current_user.rol_nombre != 'admin_general':
            abort(403)
        error = None
        if request.method == 'POST':
            try:
                action = request.form.get('tipo_form')
                old_id = request.form.get('old_id_usuario', '').strip()
                new_id = request.form.get('id_usuario', '')
                user = db.session.get(Usuario, old_id) if old_id else None
                if action == 'toggle_usuario_estado':
                    user = db.session.get(Usuario, new_id)
                    state = request.form.get('activo')
                    if not user or state not in {'0', '1'}:
                        raise ValueError('El usuario o su estado no es válido.')
                    user.activo = state == '1'
                elif action in {'usuario', 'update_usuario'}:
                    if action == 'update_usuario' and not user:
                        raise ValueError('No se encontró el usuario.')
                    if not re.fullmatch(r'[0-9]{8}', new_id):
                        raise ValueError('El DNI debe contener exactamente 8 números.')
                    username = request.form.get('username', '').strip()
                    nombres = request.form.get('nombres', '').strip()
                    apellidos = request.form.get('apellidos', '').strip()
                    email = request.form.get('email', '').strip()
                    password = request.form.get('password', '')
                    if not username or len(username) > 50:
                        raise ValueError('El nombre de usuario es obligatorio y admite hasta 50 caracteres.')
                    if not nombres or not apellidos or len(nombres + ' ' + apellidos) > 120:
                        raise ValueError('Nombres y apellidos son obligatorios y juntos admiten hasta 120 caracteres.')
                    if email and (len(email) > 120 or not re.fullmatch(r'[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+', email)):
                        raise ValueError('Escribe un correo válido, con @ y un dominio con punto.')
                    if (not user or password) and not valid_password(password):
                        raise ValueError('La contraseña debe tener al menos 8 caracteres e incluir letras y números.')
                    others = Usuario.query
                    if user:
                        others = others.filter(Usuario.id_usuario != old_id)
                    if others.filter(or_(Usuario.id_usuario == new_id, Usuario.dni == new_id)).first():
                        raise ValueError('El DNI ya está registrado.')
                    if others.filter(db.func.lower(Usuario.username) == username.lower()).first():
                        raise ValueError('El nombre de usuario ya está registrado.')
                    role = db.session.get(Rol, request.form.get('id_rol', type=int))
                    site = db.session.get(Sede, request.form.get('id_sede', type=int))
                    shift = db.session.get(Turno, request.form.get('id_turno', ''))
                    if not role or not site or not shift or shift.id_turno not in dict(SHIFT_OPTIONS):
                        raise ValueError('Selecciona un rol, una sede y un turno válidos.')
                    subarea = request.form.get('subarea', '')
                    if role.nombre_rol == 'cocinero' and subarea not in COOK_AREAS:
                        raise ValueError('Selecciona la subárea del cocinero.')
                    if not user:
                        user = Usuario(id_usuario=new_id)
                        db.session.add(user)
                    user.username = username
                    user.nombres, user.apellidos = nombres, apellidos
                    user.nombre_completo = nombres + ' ' + apellidos
                    user.dni, user.email = new_id, email or None
                    user.id_rol, user.id_sede, user.id_turno = role.id_rol, site.id_sede, shift.id_turno
                    user.subarea = subarea if role.nombre_rol == 'cocinero' else None
                    user.activo = request.form.get('activo', '1') == '1'
                    eligible = role.nombre_rol in {'admin_sala', 'cajera'}
                    user.puede_cambiar_sede = eligible and request.form.get('puede_cambiar_sede') == 'on'
                    user.puede_cambiar_turno = eligible and request.form.get('puede_cambiar_turno') == 'on'
                    user.puede_cambiar_turno_sede = False
                    if password:
                        user.password_hash = generate_password_hash(password)
                    if old_id and old_id != new_id:
                        user = rename_user(user, new_id)
                else:
                    raise ValueError('Acción no válida. Desactiva el usuario para conservar su historial.')
                editing_self = (old_id or new_id) == current_user.id_usuario
                db.session.commit()
                if editing_self:
                    login_user(user, remember=True, fresh=session.get('_fresh', False))
                flash('Usuario guardado correctamente.', 'ok')
                return redirect(url_for('usuarios'))
            except ValueError as exc:
                db.session.rollback()
                error = str(exc)
            except IntegrityError:
                db.session.rollback()
                app.logger.exception('No se pudo guardar el usuario')
                error = 'No se pudo guardar: hay datos duplicados o referencias en conflicto.'
        return render_template(
            'admin/usuarios.html', usuarios=Usuario.query.order_by(Usuario.username).all(),
            roles=Rol.query.order_by(Rol.nombre_rol).all(), sedes=Sede.query.order_by(Sede.nombre_sede).all(),
            turnos=canonical_shifts(), cook_areas=COOK_AREAS,
            error=error, allowed_views=allowed_views(current_user),
            form_values={k: v for k, v in request.form.items() if k not in {'password', 'csrf_token'}} if error else {},
        ), 422 if error else 200
