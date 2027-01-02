"""HTTP/RBAC del MÃ³dulo B. Los formularios histÃ³ricos conservan sus endpoints."""
from datetime import date, timedelta
from flask import request, jsonify, abort, render_template, send_file
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from werkzeug.exceptions import HTTPException
from database import db, Sede, ChecklistPedido, Producto, InventarioSede
import pedidos_service as service


def register_pedidos(app):
    @app.cli.command('sanear-pedido-maestro-bar-salon')
    def sanear_pedido_maestro_bar_salon():
        """Railway: flask sanear-pedido-maestro-bar-salon."""
        import click
        result = service.sanear_vinculos_bar_salon()
        db.session.commit()
        click.echo(result)

    @app.before_request
    def pedidos_rbac():
        if not request.path.startswith(('/checklist', '/api/checklist', '/pedidos', '/productos', '/api/productos', '/admin/ajustes', '/admin/permisos', '/api/admin/sede-subareas', '/api/pedido-maestro')):
            return
        if not current_user.is_authenticated:
            return
        role = current_user.rol_nombre
        if request.path.startswith(('/checklist','/api/checklist')) and role not in {'admin_general', 'admin_sala'}:
            abort(403)
        if request.path.startswith('/api/pedido-maestro') and role not in (service.WAREHOUSE | {'admin_general','admin_sala'}):
            abort(403)
        if role in {'admin_almacen', 'admin_produccion'} and request.path.startswith(('/productos', '/api/productos', '/admin/ajustes', '/admin/permisos', '/api/admin/sede-subareas')):
            abort(403)
        if request.path.startswith(('/checklist', '/api/checklist')):
            if role not in {'admin_general', 'admin_sala'}:
                abort(403)
            for key in ('sede', 'f_sede', 'id_sede'):
                value = request.values.get(key, type=int)
                if value and role != 'admin_general' and value != current_user.id_sede:
                    abort(403)
            pid = request.values.get('pedido_id', type=int)
            order = db.session.get(ChecklistPedido, pid) if pid else None
            if order and role != 'admin_general' and order.id_sede != current_user.id_sede:
                abort(403)
            if request.form.get('action') == 'send_list' and role not in {'admin_general', 'admin_sala'}:
                abort(403)
        if request.path.startswith('/pedidos') and role not in service.WAREHOUSE:
            abort(403)

    @app.get('/api/pedido-maestro')
    @login_required
    def maestro_data():
        warehouse = request.args.get('vista') == 'almacen'
        role = current_user.rol_nombre
        if role not in (service.WAREHOUSE if warehouse else {'admin_general', 'admin_sala'}):
            abort(403)
        sites = Sede.query.order_by(Sede.nombre_sede).all()
        if not warehouse and role != 'admin_general':
            sites = [s for s in sites if s.id_sede == current_user.id_sede]
        sede = request.args.get('sede', type=int) or (sites[0].id_sede if sites else None)
        if sede:
            service.assert_site(current_user, sede, warehouse=warehouse)
        fechas = service.getFechaOperativa()
        entrega_default = service.fecha_entrega_default(warehouse)
        day = request.args.get('entrega')
        try:
            delivery = date.fromisoformat(day) if day else entrega_default
        except ValueError:
            return jsonify(message='Fecha invÃ¡lida.'), 400
        query = service.PedidoMaestro.query.filter_by(entrega=delivery)
        if not warehouse:
            query = query.filter_by(sede=sede)
        else:
            query = query.filter(service.PedidoMaestro.estado != 'Borrador')
        orders = query.order_by(service.PedidoMaestro.tardio, service.PedidoMaestro.enviado, service.PedidoMaestro.id).all()
        turno = request.args.get('turno') or service.turno_inicial(current_user)
        active_order = next((o for o in orders if o.turno == turno), None)
        jornada = active_order.jornada if active_order else delivery - timedelta(days=1)
        return jsonify(sedes=[{'id': s.id_sede, 'nombre': s.nombre_sede} for s in sites], sede=sede,
                       fechas={**fechas, 'jornada': fechas['jornada'].isoformat(), 'entrega': fechas['entrega'].isoformat()},
                       entrega_default=entrega_default.isoformat(),
                       turno_inicial=service.turno_inicial(current_user),
                       perfil=service.profile(delivery, sede)[0] if sede else 'normal',
                       entrega_eventos=service.delivery_event(delivery, sede) if sede else [],
                       areas=service.enabled_areas(sede) if sede and not warehouse else [],
                       area_options=service.site_area_options(sede) if sede and not warehouse else [],
                       incrementos=service.site_increments(sede) if sede and not warehouse else {},
                       listas_personalizadas=service.custom_lists(sede) if sede and not warehouse else [],
                       ventana=service.ventana_pedido(sede, jornada, turno) if sede else None,
                       inventario=service.inventory(sede) if sede and not warehouse else [],
                       catalogo=service.inventory_catalog(sede) if sede and not warehouse else [],
                       pedidos=[service.serialize(o, current_user, warehouse) for o in orders], role=role)

    @app.get('/api/pedido-maestro/inventario')
    @login_required
    def maestro_inventory_search():
        if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
            abort(403)
        site = request.args.get('sede', type=int) or current_user.id_sede
        service.assert_site(current_user, site)
        query = request.args.get('q', '')[:100]
        products = service.search_inventory(site, query)
        message = service.missing_inventory_message(site, query) if query and not products and any(
            service.normalize(row.id_producto) == service.normalize(query) for row in Producto.query.all()) else None
        return jsonify(productos=products, message=message)

    @app.post('/api/pedido-maestro/sanear-vinculos-bar-salon')
    @login_required
    def maestro_sanear_vinculos_bar_salon():
        """Ejecución manual idempotente para Sede 17 y Sede 20 en Railway."""
        if current_user.rol_nombre != 'admin_general':
            abort(403)
        result = service.sanear_vinculos_bar_salon()
        db.session.commit()
        return jsonify(result)

    @app.post('/api/pedido-maestro/listas')
    @login_required
    def maestro_create_list():
        payload = request.get_json(silent=True) or {}
        try:
            site = int(payload.get('sede') or current_user.id_sede)
            row = service.create_custom_list(current_user, site, payload.get('nombre'))
            db.session.commit()
            return jsonify(ok=True, lista={'id': row.id, 'nombre': row.nombre, 'es_personalizada': row.es_personalizada})
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            return jsonify(message=str(exc)), 400

    @app.post('/api/pedido-maestro/prorroga')
    @login_required
    def maestro_extend():
        payload=request.get_json(silent=True) or {}
        if current_user.rol_nombre!='admin_general': abort(403)
        try:
            jornada=date.fromisoformat(payload['jornada'])
            result=service.extend_deadline(current_user,int(payload['sede']),jornada,payload['turno'],payload['horas'],payload.get('corte'))
            db.session.commit()
            return jsonify(ok=True,ventana=result)
        except (ValueError,KeyError,TypeError) as exc:
            db.session.rollback();return jsonify(message=str(exc)),400

    @app.post('/api/pedido-maestro')
    @login_required
    def maestro_write():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(message='Solicitud invÃ¡lida.'), 400
        order=None
        try:
            action = payload.get('action')
            if action == 'extender' and current_user.rol_nombre != 'admin_general':
                abort(403)
            if action in {'crear', 'agregar', 'guardar', 'emitir', 'reemplazar', 'importar', 'par', 'quitar'} and current_user.rol_nombre not in {'admin_general','admin_sala'}:
                abort(403)
            if action == 'importar':
                site = int(payload.get('sede') or current_user.id_sede)
                if payload.get('pedido'):
                    order = db.session.get(service.PedidoMaestro, int(payload['pedido']), with_for_update=True)
                    if not order:
                        abort(404)
                    service.assert_site(current_user, order.sede)
                    if order.sede != site or payload.get('revision') != order.revision:
                        abort(409, 'La lista cambió en otra sesión. Recarga e inténtalo otra vez.')
                else:
                    jornada = date.fromisoformat(payload['jornada']) if payload.get('jornada') else None
                    order = service.create_order(current_user, site, payload.get('turno'), jornada, allow_late=True)
                records = payload.get('lineas') or []
                service.replace_lines(order, current_user, records, allow_late=True)
            elif action == 'crear':
                jornada = date.fromisoformat(payload['jornada']) if payload.get('jornada') else None
                order = service.create_order(current_user, int(payload.get('sede')), payload.get('turno'), jornada)
                if current_user.rol_nombre == 'admin_general' and payload.get('emitir'):
                    service.emit(order,current_user)
            else:
                order = db.session.get(service.PedidoMaestro, int(payload.get('pedido')), with_for_update=True)
                if not order:
                    abort(404)
                service.assert_site(current_user, order.sede, warehouse=action in {'picking', 'reabrir_picking'})
                if payload.get('revision') != order.revision:
                    abort(409, 'Otro usuario actualizÃ³ el pedido. Recarga antes de guardar.')
                if action == 'agregar':
                    service.configured_destination(order.sede, payload.get('area'), payload.get('subarea'))
                    service.add_line(order, current_user, payload)
                elif action == 'guardar':
                    line = db.session.get(service.PedidoMaestroLinea, int(payload.get('linea')))
                    if not line or line.pedido != order.id:
                        abort(404)
                    service.save_line(order, line, current_user, payload)
                elif action == 'par':
                    line = db.session.get(service.PedidoMaestroLinea, int(payload.get('linea')))
                    if not line or line.pedido != order.id:
                        abort(404)
                    service.save_par(order, line, current_user, payload)
                elif action == 'quitar':
                    line = db.session.get(service.PedidoMaestroLinea, int(payload.get('linea')))
                    if not line or line.pedido != order.id:
                        abort(404)
                    service.remove_line(order, line, current_user)
                elif action == 'emitir':
                    service.emit(order, current_user)
                elif action == 'reemplazar':
                    records = payload.get('lineas') or []
                    service.replace_lines(order,current_user,records)
                elif action == 'relevo':
                    service.save_relay(order, current_user, payload.get('stocks', {}))
                elif action == 'picking':
                    service.dispatch(order, current_user, payload)
                elif action == 'reabrir_picking':
                    service.reopen_dispatch(order, current_user)
                elif action == 'extender':
                    jornada=date.fromisoformat(payload['jornada']) if payload.get('jornada') else order.jornada
                    turno=payload.get('turno') or order.turno
                    result = service.extend_deadline(current_user, order.sede, jornada, turno, payload.get('horas'), payload.get('corte'))
                    db.session.commit()
                    return jsonify(ok=True, ventana=result, pedido=service.serialize(order,current_user))
                else:
                    raise ValueError('AcciÃ³n invÃ¡lida.')
            db.session.commit()
            return jsonify(ok=True, pedido=service.serialize(order, current_user))
        except HTTPException:
            db.session.rollback()
            raise
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            return jsonify(message=str(exc)), 400
        except (IntegrityError, StaleDataError):
            db.session.rollback()
            return jsonify(message='Otro usuario actualizÃ³ esta lista. Recarga e intÃ©ntalo de nuevo.'), 409

    @app.post('/api/pedido-maestro/importar-excel')
    @login_required
    def importar_maestro_excel():
        if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
            abort(403)
        from openpyxl import load_workbook
        upload = request.files.get('archivo')
        if not upload or not upload.filename.lower().endswith('.xlsx'):
            return jsonify(message='Selecciona un archivo .xlsx.'), 400
        try:
            wb = load_workbook(upload.stream, read_only=True, data_only=True)
            ws = wb.active
            headers = {service.normalize(cell.value).replace(' ', '_'): i for i, cell in enumerate(ws[1]) if cell.value}
            required = ('ID_PRODUCTO', 'PRODUCTO', 'AREA', 'SUBAREA')
            if not all(key in headers for key in required):
                raise ValueError('La hoja requiere ID_PRODUCTO, PRODUCTO, AREA y SUBAREA.')
            site = int(request.form.get('sede') or current_user.id_sede)
            service.assert_site(current_user, site)
            order_id = request.form.get('pedido', type=int)
            order = db.session.get(service.PedidoMaestro, order_id) if order_id else None
            # El Administrador General puede importar sobre una lista ya emitida; el resto
            # de roles solo mientras la lista siga en Borrador.
            if order and (order.sede != site or (order.estado != 'Borrador' and current_user.rol_nombre != 'admin_general')):
                raise ValueError('La sede o la lista abierta no coinciden.')
            # La importación entre sedes valida cada producto contra el INVENTARIO de la
            # sede destino (no solo contra el catálogo global de Productos).
            disponible = {row.id_producto for row in InventarioSede.query.filter_by(id_sede=site).all()}
            validas, no_encontradas, errores = [], [], []
            for row_num, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
                if not any(value is not None and str(value).strip() for value in row):
                    continue
                product_id = ''
                product_name = ''
                area = subarea = ''
                try:
                    get = lambda key: row[headers[key]] if headers[key] < len(row) else None
                    product_id = str(get('ID_PRODUCTO') or '').strip()
                    product = db.session.get(Producto, product_id)
                    if not product:
                        raise ValueError('ID_PRODUCTO no existe en Productos.')
                    product_name = product.nombre_producto
                    area, subarea = str(get('AREA') or '').strip(), str(get('SUBAREA') or '').strip()
                    if product_id not in disponible:
                        no_encontradas.append({'fila': row_num, 'producto': product_id, 'nombre': product_name,
                                               'area': area, 'subarea': subarea,
                                               'mensaje': 'No está en el inventario de la sede destino.'})
                        continue
                    area, subarea = service.resolve_destination(site, area, subarea)
                    validas.append({'producto': product_id, 'nombre': product_name, 'fila': row_num, 'area': area, 'subarea': subarea, 'lista': request.form.get('lista', '')})
                except (ValueError, TypeError) as exc:
                    errores.append({'fila': row_num, 'mensaje': str(exc), 'producto': product_id, 'nombre': product_name, 'area': area, 'subarea': subarea})
            return jsonify(ok=True, validas=validas, no_encontradas=no_encontradas, errores=errores)
        except HTTPException:
            raise
        except Exception as exc:
            return jsonify(message=f'No se pudo leer el Excel: {exc}'), 400
        finally:
            if 'wb' in locals():
                wb.close()

    @app.get('/pedido-maestro/lista.xlsx')
    @login_required
    def maestro_lista_excel():
        sede = request.args.get('sede', type=int) or current_user.id_sede
        service.assert_site(current_user, sede, warehouse=current_user.rol_nombre in service.WAREHOUSE)
        pedido = request.args.get('pedido', type=int)
        output = service.build_list_excel(db.session.get(service.PedidoMaestro, pedido) if pedido else None, sede)
        return send_file(output, as_attachment=True, download_name='Lista_Pedido_Maestro.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    @app.get('/pedido-maestro/plantilla.xlsx')
    @login_required
    def maestro_excel():
        sede = request.args.get('sede', type=int) or current_user.id_sede
        service.assert_site(current_user, sede, warehouse=current_user.rol_nombre in service.WAREHOUSE)
        return send_file(service.build_excel(sede, db.session.get(service.PedidoMaestro, request.args.get('pedido', type=int)) if request.args.get('pedido', type=int) else None), as_attachment=True, download_name='Pedido_Maestro_Punto29.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @app.get('/pedido-maestro/stock.xlsx')
    @login_required
    def maestro_stock_excel():
        sede = request.args.get('sede', type=int) or current_user.id_sede
        service.assert_site(current_user, sede, warehouse=current_user.rol_nombre in service.WAREHOUSE)
        return send_file(service.build_stock_excel(sede), as_attachment=True, download_name='Stock_Sede.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @app.get('/pedido-maestro/stock-par.xlsx')
    @login_required
    def maestro_par_excel():
        if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
            abort(403)
        order = db.session.get(service.PedidoMaestro, request.args.get('pedido', type=int))
        if not order:
            abort(404)
        service.assert_site(current_user, order.sede)
        return send_file(service.build_par_excel(order), as_attachment=True,
                         download_name='Stock_Par_Pedido_Maestro.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @app.post('/api/pedido-maestro/stock-par/preview')
    @login_required
    def maestro_par_preview():
        from openpyxl import load_workbook
        if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
            abort(403)
        order = db.session.get(service.PedidoMaestro, request.form.get('pedido', type=int))
        if not order:
            abort(404)
        service.assert_par_importable(current_user, order)
        upload = request.files.get('archivo')
        if not upload or not upload.filename.lower().endswith('.xlsx'):
            return jsonify(message='Selecciona un archivo .xlsx.'), 400
        try:
            wb = load_workbook(upload.stream, read_only=True, data_only=True)
            ws = wb.active
            expected = ['ID', 'Insumo', 'Categoría', 'Área', 'Unidad', *service.PAR_COLUMNS]
            if [cell.value for cell in ws[1]][:9] != expected:
                raise ValueError('La hoja debe tener las columnas de la plantilla de Stock par.')
            rows = [(i, {'id': row[0], 'area': row[3], **dict(zip(service.PAR_FIELDS, row[5:9]))})
                    for i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2)
                    if any(value is not None for value in row)]
            valid, errors = service.validate_par_rows(order, rows)
            return jsonify(validas=valid, errores=errors, revision=order.revision)
        except Exception as exc:
            return jsonify(message=f'No se pudo leer el Excel: {exc}'), 400
        finally:
            if 'wb' in locals():
                wb.close()

    @app.post('/api/pedido-maestro/stock-par/apply')
    @login_required
    def maestro_par_apply():
        if current_user.rol_nombre not in {'admin_general', 'admin_sala'}:
            abort(403)
        payload = request.get_json(silent=True) or {}
        order = db.session.get(service.PedidoMaestro, payload.get('pedido'), with_for_update=True)
        if not order:
            abort(404)
        service.assert_par_importable(current_user, order)
        if payload.get('revision') != order.revision:
            abort(409, 'La lista cambió. Vuelve a validar el Excel.')
        try:
            service.apply_par_rows(order, payload.get('filas') or [])
            db.session.commit()
            return jsonify(pedido=service.serialize(order, current_user))
        except ValueError as exc:
            db.session.rollback()
            return jsonify(message=str(exc)), 400

    @app.get('/pedido-maestro/<int:pid>/guia')
    @login_required
    def maestro_guia(pid):
        order = db.session.get(service.PedidoMaestro, pid)
        if not order:
            abort(404)
        service.assert_site(current_user, order.sede, warehouse=current_user.rol_nombre in service.WAREHOUSE)
        modo = request.args.get('modo', 'picking')
        if modo not in {'picking', 'entrega'}:
            abort(400)
        data = service.serialize(order, current_user)
        categories = {}
        for line in sorted(data['lineas'], key=lambda row: (service.normalize(row['categoria']),
                                                          service.normalize(row['nombre']), row['producto'])):
            if (line['pedido'] or 0) <= 0:
                continue
            categories.setdefault(line['categoria'], []).append(line)
        return render_template('dashboard/pedido_maestro_guia.html', pedido=data,
                               categories=categories, modo=modo,
                               formato='80mm' if request.args.get('formato') == '80mm' else 'A4')

