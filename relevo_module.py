"""HTTP/RBAC del módulo Relevo (Día -> Noche). Aislado de Pedidos Almacén."""
from datetime import date

from flask import request, jsonify, render_template, abort
from flask_login import current_user, login_required
from werkzeug.exceptions import HTTPException

from database import db, Sede
import relevo_service as service
import pedidos_service as pedidos


def register_relevo(app, _allowed_views, _forbidden_redirect):
    @app.get('/relevo')
    @login_required
    def relevo():
        if not current_user.can_view('relevo'):
            return _forbidden_redirect()
        sites = Sede.query.order_by(Sede.nombre_sede).all()
        if current_user.rol_nombre != 'admin_general':
            sites = [s for s in sites if s.id_sede == current_user.id_sede]
        target = request.args.get('sede', type=int) or (sites[0].id_sede if sites else current_user.id_sede)
        entrega = request.args.get('entrega') or pedidos.now_lima().date().isoformat()
        return render_template(
            'dashboard/relevo_panel.html',
            allowed_views=_allowed_views(current_user),
            sedes=[{'id': s.id_sede, 'nombre': s.nombre_sede} for s in sites],
            target_sede=target,
            target_entrega=entrega,
        )

    @app.get('/api/relevo')
    @login_required
    def relevo_data():
        if not current_user.can_view('relevo'):
            abort(403)
        sede = request.args.get('sede', type=int) or current_user.id_sede
        raw = request.args.get('entrega')
        try:
            entrega = date.fromisoformat(raw) if raw else pedidos.now_lima().date()
        except ValueError:
            return jsonify(message='Fecha de entrega inválida.'), 400
        data = service.build(current_user, sede, entrega)
        data['permisos'] = {'escribir': current_user.can_write('relevo', 'update')}
        return jsonify(data)

    @app.post('/api/relevo')
    @login_required
    def relevo_save():
        if not current_user.can_write('relevo', 'update'):
            abort(403)
        payload = request.get_json(silent=True) or {}
        try:
            sede = int(payload.get('sede') or current_user.id_sede)
            entrega = date.fromisoformat(payload['entrega'])
        except (KeyError, TypeError, ValueError):
            return jsonify(message='Sede o fecha de entrega inválida.'), 400
        try:
            applied = service.save(current_user, sede, entrega, payload.get('stocks') or {})
            db.session.commit()
            panel = service.build(current_user, sede, entrega)
            panel['permisos'] = {'escribir': current_user.can_write('relevo', 'update')}
            return jsonify(ok=True, aplicados=applied, panel=panel)
        except HTTPException:
            db.session.rollback()
            raise
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            return jsonify(message=str(exc)), 400
