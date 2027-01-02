import io
import json
import os
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from openpyxl import load_workbook
from flask import g
from werkzeug.exceptions import Forbidden
from database import db, Rol, Sede, Turno, Usuario, Producto, InventarioSede, AgendaPersistencia, Area, Subarea, AreaSede, SubareaSede
import pedidos_service as s


class PedidosServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, DATABASE_URL='sqlite:///:memory:', SECRET_KEY='pedidos-tests'):
            from app import create_app
            cls.app = create_app()
        cls.app.config['TESTING'] = True

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all(); db.create_all()
        db.session.add_all([Sede(id_sede=1, nombre_sede='Sede 17'), Sede(id_sede=2, nombre_sede='Sede 20'), Turno(id_turno='D', nombre_turno='DÃ­a')])
        roles = ['admin_general','admin_sala','cocinero','admin_almacen','admin_produccion','cajera','bartender']
        for i, role in enumerate(roles, 1):
            db.session.add(Rol(id_rol=i, nombre_rol=role))
        db.session.flush()
        for i, role in enumerate(roles, 1):
            db.session.add(Usuario(id_usuario=role, username=role, password_hash='x', id_rol=i, id_sede=1, id_turno='D', subarea='cocina_caliente' if role=='cocinero' else None))
        db.session.add_all([Producto(id_producto='P1', nombre_producto='AjÃ­', unidad='kg', id_area='Verduras'), Producto(id_producto='P2', nombre_producto='Hielo', unidad='kg', id_area='Bar'), Producto(id_producto='P3', nombre_producto='Solo maestro', unidad='kg')])
        db.session.flush()
        db.session.add_all([InventarioSede(id_sede=1, id_producto='P1', stock_actual=3), InventarioSede(id_sede=1, id_producto='P2', stock_actual=4)])
        db.session.commit()
        self.clock = patch('pedidos_service.now_lima', return_value=datetime(2026,10,15,12,tzinfo=s.LIMA))
        self.clock.start()
        db.session.add_all([Area(id_area=1,nombre_area='Cocina',nombre_normalizado='fixture_cocina',activo=True),Area(id_area=2,nombre_area='Barra',nombre_normalizado='fixture_barra',activo=True),Area(id_area=3,nombre_area='Salón',nombre_normalizado='fixture_salon',activo=True),Area(id_area=4,nombre_area='Cocina Fría',nombre_normalizado='fixture_cocina_fria',activo=True)])
        db.session.flush()
        db.session.add_all([Subarea(id_subarea=i,id_area=i,nombre_subarea=n,nombre_normalizado=n,activo=True,tipo_subarea='fisica') for i,n in [(1,'cocina_caliente'),(2,'barra'),(3,'salon'),(4,'cocina_fria')]])
        db.session.flush()
        db.session.add_all([AreaSede(id_sede=1,id_area=i) for i in range(1,5)]+[SubareaSede(id_sede=1,id_area=i,id_subarea=i,activo=True) for i in range(1,5)])
        db.session.commit()
    def tearDown(self):
        db.session.remove(); self.ctx.pop(); self.clock.stop()

    def user(self, name='admin_sala'):
        return db.session.get(Usuario, name)

    def client(self, role):
        g.pop('_login_user', None)
        c = self.app.test_client()
        with c.session_transaction() as session:
            session.update(_user_id=role, _fresh=True, _csrf_token='test')
        return c

    def post(self, role, data):
        return self.client(role).post('/api/pedido-maestro', json=data, headers={'X-CSRFToken':'test'})

    def order(self, turno='dia', product='P1', area='Cocina Caliente'):
        order = s.create_order(self.user(), 1, turno)
        s.add_line(order, self.user(), dict(producto=product, area=area, normal=10, sabado=12, domingo=15, fija=True))
        db.session.flush()
        line = s.lines(order)[-1]
        s.save_line(order, line, self.user(), {'actual':3})
        db.session.commit()
        return order, line

    def test_operational_midnight_boundary_and_timezone(self):
        samples=[(datetime(2026,12,29,23,55),date(2026,12,29),date(2026,12,30)),(datetime(2026,12,30,0,30),date(2026,12,29),date(2026,12,30)),(datetime(2026,12,30,1,15),date(2026,12,29),date(2026,12,30)),(datetime(2026,12,30,2,0),date(2026,12,30),date(2026,12,31)),(datetime(2026,12,30,4,0),date(2026,12,30),date(2026,12,31))]
        for now,jornada,entrega in samples:
            result=s.getFechaOperativa(now)
            self.assertEqual((result['jornada'],result['entrega']),(jornada,entrega))
        self.assertEqual(s.getFechaOperativa(datetime(2026,12,30,7,tzinfo=timezone.utc))['jornada'],date(2026,12,30))

    def test_default_delivery_date_splits_checklist_and_warehouse(self):
        # Reloj real fijo en Lima (2026-10-15 12:00): la Sede prepara la entrega de mañana.
        checklist = self.client('admin_sala').get('/api/pedido-maestro?vista=checklist').get_json()
        self.assertEqual(checklist['entrega_default'], '2026-10-16')
        # Almacén / Producción abre con la entrega del mismo día real de Lima (hoy).
        warehouse = self.client('admin_almacen').get('/api/pedido-maestro?vista=almacen').get_json()
        self.assertEqual(warehouse['entrega_default'], '2026-10-15')
        # El selector de fecha sigue siendo editable sin alterar el valor por defecto de la vista.
        manual = self.client('admin_sala').get('/api/pedido-maestro?vista=checklist&entrega=2026-10-20').get_json()
        self.assertEqual(manual['entrega_default'], '2026-10-16')
        self.assertEqual(manual['fechas']['entrega'], '2026-10-16')

    def test_cutoffs_exact_and_late(self):
        d=date(2026,10,15)
        self.assertFalse(s.fuera_de_corte(d,'dia',datetime(2026,10,15,17,30)))
        self.assertTrue(s.fuera_de_corte(d,'dia',datetime(2026,10,15,17,30,1)))
        self.assertFalse(s.fuera_de_corte(d,'noche',datetime(2026,10,16,0,59,59)))
        self.assertTrue(s.fuera_de_corte(d,'noche',datetime(2026,10,16,1,0,1)))

    def test_open_extension_block_and_exact_boundaries(self):
        day=date(2026,12,29)
        for turno, samples in [('dia',[(17,29,'abierto'),(17,30,'prorroga'),(17,59,'prorroga'),(18,0,'bloqueado')]),('noche',[(1,0,'prorroga'),(1,15,'prorroga'),(1,30,'bloqueado')])]:
            for hour,minute,expected in samples:
                now=datetime(2026,12,29 if turno=='dia' else 30,hour,minute,tzinfo=s.LIMA)
                self.assertEqual(s.ventana_pedido(1,day,turno,now)['key'],expected)
        with patch('pedidos_service.now_lima',return_value=datetime(2026,12,30,1,15,tzinfo=s.LIMA)):
            ext=s.extend_deadline(self.user('admin_general'),1,day,'noche',1)
            self.assertEqual(ext['key'],'prorroga')
            self.assertEqual(ext['prorroga_hasta'],'2026-12-30T02:30:00')
            with self.assertRaises(Forbidden): s.extend_deadline(self.user(),1,day,'noche',1)
        with patch('pedidos_service.now_lima',return_value=datetime(2026,12,30,1,30,tzinfo=s.LIMA)):
            self.assertEqual(s.ventana_pedido(1,day,'noche')['key'],'prorroga')
        with patch('pedidos_service.now_lima',return_value=datetime(2026,12,30,2,30,tzinfo=s.LIMA)):
            with self.assertRaises(Forbidden): s.assert_window(self.user(),1,day,'noche')

    def test_only_sala_creates_or_edits_checklist(self):
        self.assertEqual(self.client('cocinero').get('/checklist').status_code,403)
        self.assertIn(self.client('bartender').get('/checklist').status_code,(302,403))
        self.assertEqual(self.client('admin_sala').get('/checklist').status_code,200)

    def test_enabled_areas_use_only_explicit_site_assignments(self):
        from database import Area,Subarea,AreaSede,SubareaSede
        db.session.add_all([Area(id_area=10,nombre_area='Cocina test',nombre_normalizado='test_cocina',activo=True),Area(id_area=11,nombre_area='Barra test',nombre_normalizado='test_barra',activo=True)])
        db.session.flush()
        db.session.add_all([Subarea(id_subarea=10,id_area=10,nombre_subarea='cocina_fria',nombre_normalizado='cocina_fria',activo=True,tipo_subarea='fisica'),Subarea(id_subarea=11,id_area=11,nombre_subarea='barra',nombre_normalizado='barra',activo=True,tipo_subarea='fisica')])
        db.session.flush()
        db.session.add_all([AreaSede(id_sede=1,id_area=10),SubareaSede(id_sede=1,id_area=10,id_subarea=10,activo=True)])
        db.session.flush()
        self.assertEqual(s.enabled_areas(1),list(s.AREAS))
        self.assertEqual(s.enabled_areas(2),[])

    def test_barra_salon_aliases_inventory_and_idempotent_repair(self):
        sala = Area(id_area=12, nombre_area='Sala / Salón', nombre_normalizado='sala_salon', activo=True)
        db.session.add(sala)
        db.session.flush()
        barra = Subarea(id_subarea=12, id_area=12, nombre_subarea='Barra', nombre_normalizado='barra', activo=True, tipo_subarea='fisica')
        salon = Subarea(id_subarea=13, id_area=12, nombre_subarea='Salón', nombre_normalizado='salon', activo=True, tipo_subarea='fisica')
        duplicate = Subarea(id_subarea=14, id_area=1, nombre_subarea='Salón', nombre_normalizado='salon_cocina', activo=False, tipo_subarea='fisica')
        db.session.add_all([barra, salon, duplicate])
        db.session.flush()
        db.session.add(SubareaSede(id_sede=1, id_area=1, id_subarea=14, activo=True))
        db.session.add_all([Producto(id_producto='PROD0216', nombre_producto='LIMÓN BAR', area='Sala', subarea='Barra', unidad='kg'),
                            Producto(id_producto='P4', nombre_producto='Insumo Salón', area='Sala', subarea='Salón', unidad='kg'),
                            Producto(id_producto='P5', nombre_producto='Insumo Cocina', area='Cocina', subarea='Salón', unidad='kg')])
        db.session.flush()
        for index in range(61):
            pid = f'A{index:03d}'
            db.session.add(Producto(id_producto=pid, nombre_producto=pid))
            db.session.add(InventarioSede(id_sede=1, id_producto=pid))
        db.session.add_all([InventarioSede(id_sede=1, id_producto='PROD0216', area='sala', subarea='bar'),
                            InventarioSede(id_sede=1, id_producto='P4', area='Sala', subarea='SALON'),
                            InventarioSede(id_sede=1, id_producto='P5', area='Cocina', subarea='Salón'),
                            InventarioSede(id_sede=2, id_producto='P4', area='sala / salon', subarea='salon')])
        db.session.flush()
        first = s.sanear_vinculos_bar_salon()
        db.session.flush()
        self.assertEqual(first['vinculos'], 6)
        agenda = json.loads(db.session.get(AgendaPersistencia, 1).datos_json)
        for site_id in (1, 2):
            assignments = [row for row in agenda['asignacionesCatalogo'] if row['sedeId'] == site_id]
            self.assertTrue(assignments)
            self.assertTrue(all({barra.id_subarea, salon.id_subarea} <= set(row['subareaIds']) for row in assignments))
        self.assertEqual(s.sanear_vinculos_bar_salon()['vinculos'], 0)
        self.assertEqual(s.sanear_vinculos_bar_salon()['inventarios'], 0)
        self.assertEqual(s.sanear_vinculos_bar_salon()['asignaciones'], 0)
        self.assertEqual(self.client('admin_sala').post('/api/pedido-maestro/sanear-vinculos-bar-salon',
                         headers={'X-CSRFToken':'test'}).status_code, 403)
        self.assertEqual(self.client('admin_general').post('/api/pedido-maestro/sanear-vinculos-bar-salon',
                         headers={'X-CSRFToken':'test'}).get_json()['vinculos'], 0)
        options = s.site_area_options(1)
        self.assertIn({'area':'Sala / Salón','subarea':'Barra','tab':'Bar'}, options)
        self.assertIn({'area':'Sala / Salón','subarea':'Salón','tab':'Salón'}, options)
        self.assertNotIn({'area':'Cocina','subarea':'Salón','tab':'Salón'}, options)
        self.assertIn('Bar', s.enabled_areas(1))
        self.assertIn('Salón', s.enabled_areas(1))
        self.assertEqual(s.resolve_destination(1, 'bar', 'BARRA'), ('Bar', 'Barra'))
        self.assertEqual(s.resolve_destination(1, 'Sala / Salón', 'SALON'), ('Salón', 'Salón'))
        order = s.create_order(self.user(), 1, 'dia')
        s.add_line(order, self.user(), {'producto':'prod0216','area':'Bar','subarea':'bar','fija':True})
        s.add_line(order, self.user(), {'producto':'P4','area':'Salón','subarea':'SALON','fija':True})
        db.session.commit()
        self.assertEqual({line.area for line in s.lines(order)}, {'Bar', 'Salón'})
        self.assertEqual(db.session.get(InventarioSede, (1, 'PROD0216')).id_subarea_sede, barra.id_subarea)
        self.assertEqual(db.session.get(InventarioSede, (1, 'PROD0216')).stock_actual, 0)
        self.assertEqual(db.session.get(InventarioSede, (1, 'P4')).id_subarea_sede, salon.id_subarea)
        self.assertEqual(db.session.get(InventarioSede, (2, 'P4')).id_subarea_sede, salon.id_subarea)
        self.assertIsNone(db.session.get(InventarioSede, (1, 'P5')).id_subarea_sede)
        self.assertEqual(s.inventory_product_for_site(2, 'p4'), 'P4')
        self.assertEqual(s.search_inventory(1, 'prod0216')[0]['id'], 'PROD0216')
        self.assertNotIn('PROD0216', {row['id'] for row in s.search_inventory(1, '')})
        data = self.client('admin_sala').get('/api/pedido-maestro?vista=checklist').get_json()
        self.assertIn('Bar', data['areas'])
        self.assertIn('Salón', data['areas'])
        response = self.post('admin_sala', {'action':'agregar', 'pedido':order.id,
                                           'revision':order.revision, 'producto':'P2',
                                           'area':'Barra', 'subarea':'Barra', 'fija':True})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('Sede 20', s.missing_inventory_message(2, 'PROD0216'))
        self.assertIn('InventarioSede', s.missing_inventory_message(2, 'PROD0216'))
        order20 = s.create_order(self.user('admin_general'), 2, 'dia')
        with self.assertRaisesRegex(ValueError, 'InventarioSede de Sede 20'):
            s.add_line(order20, self.user('admin_general'), {'producto':'PROD0216', 'area':'Bar', 'subarea':'Barra'})
        missing = self.client('admin_general').get('/api/pedido-maestro/inventario?sede=2&q=prod0216').get_json()
        self.assertEqual(missing['productos'], [])
        self.assertIn('Sede 20', missing['message'])
    def test_stock_required_and_finite(self):
        for value in [None,'',-1,'nan','inf',True]:
            with self.assertRaises(ValueError): s.stock_sugerido(10,value)
        # El multiplicador se conserva por compatibilidad de firma, pero el Stock Par
        # del día ya viene por perfil: no se vuelve a escalar.
        self.assertEqual(s.stock_sugerido(11,3,1.35),8)
        self.assertEqual(s.stock_sugerido(1,10),0)

    def test_special_dates_site_override_and_seed_deletion(self):
        self.assertEqual(s.profile(date(2027,1,1),1),('feriado',1.2))
        row = db.session.get(AgendaPersistencia, 1)
        if row is None:
            row = AgendaPersistencia(id_agenda=1)
            db.session.add(row)
        row.datos_json=json.dumps({'configuracion':{'fechasEspecialesPeruSeeded':True},'fechasEspeciales':[{'fecha':'2027-01-01','tipo':'rush','sedeId':1},{'fecha':'2027-01-01','tipo':'domingo','sedeId':2}]})
        db.session.flush()
        self.assertEqual(s.profile(date(2027,1,1),1),('rush',1.3))
        self.assertEqual(s.profile(date(2027,1,1),2),('domingo',1.35))
        self.assertEqual(s.profile(date(2027,7,28),1),('normal',1))

    def test_opened_list_persists_and_assigned_shift_is_default(self):
        db.session.add(Turno(id_turno='N', nombre_turno='Noche'))
        user = self.user()
        user.id_turno = 'N'
        db.session.commit()
        client = self.client('admin_sala')
        url = '/api/pedido-maestro?vista=checklist'
        self.assertEqual(client.get(url).get_json()['turno_inicial'], 'noche')
        response = client.post('/api/pedido-maestro', json={'action':'crear','sede':1,'turno':'noche'}, headers={'X-CSRFToken':'test'})
        self.assertEqual(response.status_code, 200)
        first = client.get(url).get_json()
        second = client.get(url).get_json()
        self.assertEqual(first['pedidos'][0]['turno'], 'noche')
        self.assertEqual(first['pedidos'][0]['id'], second['pedidos'][0]['id'])
        self.assertEqual(s.PedidoMaestro.query.count(), 1)
        self.assertEqual(client.get(url + '&turno=dia').get_json()['turno_inicial'], 'noche')

    def test_stock_par_excel_preview_and_apply(self):
        order, line = self.order()
        book = load_workbook(s.build_par_excel(order))
        sheet = book.active
        self.assertEqual(sheet.freeze_panes, 'A2')
        self.assertEqual([cell.value for cell in sheet[1]][5:], list(s.PAR_COLUMNS))
        self.assertEqual(sheet['A2'].value, 'P1')
        self.assertEqual(sheet['F2'].fill.fgColor.rgb[-6:], 'FFF3D6')
        sheet['F2'], sheet['G2'], sheet['H2'], sheet['I2'] = 8, 9, 10, 11
        stream = io.BytesIO(); book.save(stream); stream.seek(0)
        client = self.client('admin_sala')
        preview = client.post('/api/pedido-maestro/stock-par/preview',
                              data={'pedido': str(order.id), 'archivo': (stream, 'par.xlsx')},
                              headers={'X-CSRFToken': 'test'}).get_json()
        self.assertEqual(len(preview['validas']), 1)
        stock_before = db.session.get(InventarioSede, (1, 'P1')).stock_actual
        response = client.post('/api/pedido-maestro/stock-par/apply',
                               json={'pedido': order.id, 'revision': preview['revision'], 'filas': preview['validas']},
                               headers={'X-CSRFToken': 'test'})
        self.assertEqual(response.status_code, 200)
        par = s.PedidoPar.query.filter_by(sede=1, turno='dia', producto='P1', area=line.area).one()
        self.assertEqual((par.normal, par.feriado, par.rush, par.domingo), (8, 9, 10, 11))
        self.assertEqual(line.actual, 3)
        self.assertEqual(db.session.get(InventarioSede, (1, 'P1')).stock_actual, stock_before)
        self.assertGreaterEqual(line.sugerido, 0)
        bad, errors = s.validate_par_rows(order, [(2, {'id':'P1','area':line.area,'normal':float('inf'),'feriado':0,'rush':0,'domingo':0}),
                                                  (3, {'id':'P2','area':line.area,'normal':0,'feriado':0,'rush':0,'domingo':0})])
        self.assertFalse(bad)
        self.assertEqual(len(errors), 2)
        order.estado = 'Pendiente'
        db.session.commit()
        blocked = client.post('/api/pedido-maestro/stock-par/apply',
                              json={'pedido': order.id, 'revision': order.revision, 'filas': preview['validas']},
                              headers={'X-CSRFToken': 'test'})
        self.assertEqual(blocked.status_code, 409)

    def test_admin_general_imports_par_on_sent_list(self):
        order, line = self.order()
        order.estado = 'Pendiente'
        db.session.commit()
        filas = [{'fila': 2, 'id': line.producto, 'area': line.area, 'normal': 8, 'feriado': 9, 'rush': 10, 'domingo': 11}]
        # Administrador de Sede: la lista ya fue enviada, así que previsualizar y aplicar quedan bloqueados.
        sala = self.client('admin_sala')
        self.assertEqual(sala.post('/api/pedido-maestro/stock-par/preview', data={'pedido': str(order.id)},
                                   headers={'X-CSRFToken': 'test'}).status_code, 409)
        self.assertEqual(sala.post('/api/pedido-maestro/stock-par/apply',
                                   json={'pedido': order.id, 'revision': order.revision, 'filas': filas},
                                   headers={'X-CSRFToken': 'test'}).status_code, 409)
        # Administrador General: importa Stock par sobre la lista ya enviada y recalcula la fila.
        response = self.client('admin_general').post('/api/pedido-maestro/stock-par/apply',
                                                     json={'pedido': order.id, 'revision': order.revision, 'filas': filas},
                                                     headers={'X-CSRFToken': 'test'})
        self.assertEqual(response.status_code, 200)
        db.session.expire_all()
        line = db.session.get(s.PedidoMaestroLinea, line.id)
        par = s.PedidoPar.query.filter_by(sede=1, turno='dia', producto='P1', area=line.area).one()
        self.assertEqual((par.normal, par.feriado, par.rush, par.domingo), (8, 9, 10, 11))
        self.assertEqual((line.normal, line.feriado, line.rush, line.domingo), (8, 9, 10, 11))
        imported = dict(normal=8, feriado=9, rush=10, domingo=11)
        kind, factor = s.profile(order.entrega, order.sede)
        self.assertEqual((line.perfil, line.actual), (kind, 3))
        self.assertEqual(s.par_perfil(line, order.entrega, order.sede), imported[kind])
        self.assertEqual(line.sugerido, s.stock_sugerido(imported[kind], line.actual, factor))
        self.assertEqual(line.objetivo, s.target_stock(imported[kind], factor))

    def test_one_master_and_inventory_only_no_duplicates(self):
        order,line=self.order()
        with self.assertRaises(Forbidden): s.create_order(self.user('cocinero'),1,'dia')
        for product in ['P1','P3','inventado']:
            with self.assertRaises(ValueError): s.add_line(order,self.user(),dict(producto=product,area='Bar',normal=1,sabado=1,domingo=1))
        self.assertEqual(s.PedidoPar.query.count(),1)
        self.assertEqual(s.PedidoMaestro.query.count(),1)

    def test_emit_only_manager_and_extension_can_bypass_block(self):
        order,line=self.order()
        with self.assertRaises(Forbidden): s.emit(order,self.user('cocinero'))
        with patch('pedidos_service.now_lima',return_value=datetime(2026,10,15,17,45,tzinfo=s.LIMA)):
            s.emit(order,self.user())
        self.assertTrue(order.tardio)
        self.assertEqual(order.estado,'Pendiente')
        self.assertEqual(order.emisor,'admin_sala')


    def test_blocked_submission_requires_extension_for_sala(self):
        order,line=self.order()
        with patch('pedidos_service.now_lima',return_value=datetime(2026,10,15,18,tzinfo=s.LIMA)):
            with self.assertRaises(Forbidden): s.emit(order,self.user())
            s.extend_deadline(self.user('admin_general'),1,order.jornada,'dia',1)
            s.emit(order,self.user())
        self.assertTrue(order.tardio)

    def test_missing_stock_prevents_emit_and_other_site_forbidden(self):
        order=s.create_order(self.user(),1,'noche')
        s.add_line(order,self.user(),dict(producto='P1',area='Bar',normal=1,sabado=1,domingo=1))
        with self.assertRaises(ValueError): s.emit(order,self.user())
        with self.assertRaises(Forbidden): s.create_order(self.user(),2,'dia')
        with self.assertRaises(Forbidden): s.assert_area(self.user('cocinero'),'Bar')
        with self.assertRaises(Forbidden): s.assert_area(self.user('cocinero'),'Cocina FrÃ­a')

    def test_relay_intersection_date_window_and_actual_impact(self):
        day,_=self.order('dia')
        night,line=self.order('noche')
        s.add_line(night,self.user(),dict(producto='P2',area='Bar',normal=5,sabado=5,domingo=5))
        db.session.flush(); s.save_line(night,s.lines(night)[1],self.user(),{'actual':1});s.emit(night,self.user());db.session.commit()
        self.assertEqual([x.producto for x in s.shared_relay(night)],['P1'])
        with self.assertRaises(ValueError): s.save_relay(night,self.user(),{'P1':5})
        with patch('pedidos_service.now_lima',return_value=datetime(2026,10,16,15,45,tzinfo=s.LIMA)):
            s.save_relay(night,self.user(),{'P1':5})
            self.assertEqual(s.requested(line),5)
            self.assertEqual(s.requested(line)-line.pedido_preliminar,-2)
            s.save_relay(night,self.user(),{'P1':1})
            self.assertEqual(s.requested(line)-line.pedido_preliminar,2)
            with self.assertRaises(ValueError): s.save_relay(night,self.user(),{'P2':1})

    def test_picking_rolls_back_bad_batch_and_revisions(self):
        order,line=self.order();s.emit(order,self.user());db.session.commit()
        bad=self.post('admin_almacen',{'action':'picking','pedido':order.id,'revision':order.revision,'lineas':[{'id':line.id,'entregado':-1,'picking':True}]})
        self.assertEqual(bad.status_code,400)
        db.session.expire_all();self.assertEqual(line.entregado,0)
        stale=self.post('admin_almacen',{'action':'picking','pedido':order.id,'revision':0,'lineas':[]})
        self.assertEqual(stale.status_code,409)
        ok=self.post('admin_produccion',{'action':'picking','pedido':order.id,'revision':order.revision,'lineas':[{'id':line.id,'entregado':8,'picking':True}], 'cerrar':True})
        self.assertEqual(ok.status_code,200,ok.data)
        self.assertEqual(ok.json['pedido']['estado'],'Despachado')

    def test_only_general_admin_reopens_locked_picking(self):
        order,line=self.order();s.emit(order,self.user());db.session.commit()
        closed=self.post('admin_almacen',{'action':'picking','pedido':order.id,'revision':order.revision,'lineas':[{'id':line.id,'entregado':8,'picking':True}], 'cerrar':True})
        self.assertEqual(closed.status_code,200)
        revision=closed.json['pedido']['revision']
        denied=self.post('admin_almacen',{'action':'reabrir_picking','pedido':order.id,'revision':revision})
        self.assertEqual(denied.status_code,403)
        reopened=self.post('admin_general',{'action':'reabrir_picking','pedido':order.id,'revision':revision})
        self.assertEqual(reopened.status_code,200)
        self.assertEqual(reopened.json['pedido']['estado'],'Reabierto')
        correction={'action':'picking','pedido':order.id,'revision':reopened.json['pedido']['revision'],'lineas':[{'id':line.id,'entregado':7,'picking':True}], 'cerrar':True}
        self.assertEqual(self.post('admin_almacen',correction).status_code,403)
        corrected=self.post('admin_general',correction)
        self.assertEqual(corrected.status_code,200)
        self.assertEqual(corrected.json['pedido']['lineas'][0]['entregado'],7)

    def test_dispatch_guide_shows_category_destination_and_print_boxes(self):
        order,line=self.order()
        s.add_line(order, self.user(), dict(producto='P2', area='Bar', normal=0, sabado=0, domingo=0, fija=True))
        s.emit(order,self.user());db.session.commit()
        for fmt in ['80mm','A4']:
            response=self.client('admin_almacen').get(f'/pedido-maestro/{order.id}/guia?formato={fmt}')
            self.assertEqual(response.status_code,200)
            html=response.get_data(as_text=True)
            self.assertIn('Verduras',html)
            self.assertNotIn('Hielo',html)
            self.assertNotIn('Bar</h2>',html)
            if fmt=='80mm':
                # Ticket térmico compacto de una sola línea por ítem.
                for value in ['PICKING #','Preparó:']:
                    self.assertIn(value,html)
            else:
                # Guía A4 detallada con destino y casillas de impresión.
                for value in ['Guía #','Destino:','Casilla para marcar','Preparó:','Recibió:']:
                    self.assertIn(value,html)
        delivery=self.client('admin_almacen').get(f'/pedido-maestro/{order.id}/guia?formato=80mm&modo=entrega')
        self.assertEqual(delivery.status_code,200)
        delivery_html=delivery.get_data(as_text=True)
        self.assertIn('Verduras',delivery_html)
        self.assertNotIn('Hielo',delivery_html)
        self.assertNotIn('Bar</h2>',delivery_html)

    def test_rbac_all_entry_points(self):
        for role in ['admin_almacen','admin_produccion','cajera','bartender']:
            self.assertEqual(self.client(role).get('/checklist').status_code,403)
            self.assertEqual(self.client(role).get('/api/pedido-maestro').status_code,403)
        for role in ['admin_sala','cocinero','cajera']:
            self.assertEqual(self.client(role).get('/api/pedido-maestro?vista=almacen').status_code,403)
        self.assertEqual(self.client('admin_sala').get('/api/pedido-maestro?sede=2').status_code,403)
        self.assertEqual(self.client('admin_general').get('/api/pedido-maestro?sede=2').status_code,200)
        self.assertEqual(self.client('admin_produccion').get('/pedidos').status_code,200)
        self.assertEqual(self.client('admin_produccion').get('/productos').status_code,403)

    def test_excel_and_print_contract(self):
        order,line=self.order();s.emit(order,self.user());db.session.commit()
        wb=load_workbook(s.build_excel(1),data_only=False)
        ws=wb['LISTA_PEDIDO']
        self.assertEqual(ws.max_row, 1)
        self.assertEqual([cell.value for cell in ws[1]], ['ID_PRODUCTO','PRODUCTO','AREA','SUBAREA'])
        self.assertEqual(wb.sheetnames, ['LISTA_PEDIDO', 'GUIA_NOMBRES', 'CATALOGO_SEDE'])
        self.assertEqual([cell.value for cell in wb['CATALOGO_SEDE'][1]], ['ID_PRODUCTO','PRODUCTO'])
        self.assertEqual(wb['CATALOGO_SEDE'].max_row, len(s.inventory_catalog(1)) + 1)
        self.assertEqual(ws['A1'].fill.fgColor.rgb[-6:],'333333')
        self.assertEqual(ws['A1'].font.color.rgb[-6:],'E5C77F')
        self.assertEqual(ws.freeze_panes,'A2')
        for fmt in ['80mm','A4']:
            r=self.client('admin_almacen').get(f'/pedido-maestro/{order.id}/guia?formato={fmt}')
            self.assertEqual(r.status_code,200)
            html=r.get_data(as_text=True)
            if fmt=='80mm':
                for text in ['PICKING #','Preparó:']: self.assertIn(text,html)
            else:
                for text in ['Guía #','Destino:','Casilla para marcar','Preparó:','Recibió:']: self.assertIn(text,html)

    def test_empty_order_template_import_replaces_area_defaults_exactly(self):
        from openpyxl import Workbook
        order = s.create_order(self.user(), 1, 'dia')
        for pid, name in [('P4','Catalog 4'),('P5','Catalog 5'),('P6','Catalog 6')]:
            db.session.add(Producto(id_producto=pid, nombre_producto=name, unidad='kg'))
            db.session.flush()
            db.session.add(InventarioSede(id_sede=1, id_producto=pid, stock_actual=0))
        db.session.add(InventarioSede(id_sede=1, id_producto='P3', stock_actual=0))
        # Stock Par por defecto heredado (no debe colarse como línea del pedido importado)
        db.session.add(s.PedidoPar(sede=1, turno='dia', producto='P6', area=s.AREAS[0], normal=99, sabado=99, domingo=99))
        db.session.commit()
        template = load_workbook(s.build_excel(1), data_only=True)
        self.assertEqual(template['LISTA_PEDIDO'].max_row, 1)
        self.assertEqual(template.sheetnames, ['LISTA_PEDIDO', 'GUIA_NOMBRES', 'CATALOGO_SEDE'])
        self.assertEqual(template['CATALOGO_SEDE'].max_row, len(s.inventory_catalog(1)) + 1)

        book = Workbook()
        sheet = book.active
        sheet.title = 'LISTA_PEDIDO'
        sheet.append(['ID_PRODUCTO','PRODUCTO','AREA','SUBAREA'])
        for pid in ['P1','P2','P3','P4','P5']:
            sheet.append([pid, db.session.get(Producto, pid).nombre_producto, 'Cocina Caliente', 'cocina_caliente'])
        stream = io.BytesIO()
        book.save(stream)
        stream.seek(0)
        response = self.client('admin_sala').post(
            '/api/pedido-maestro/importar-excel',
            data={'sede':'1','turno':'dia','pedido':str(order.id),'archivo':(stream,'lista.xlsx')},
            headers={'X-CSRFToken':'test'}, content_type='multipart/form-data'
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json['errores'], [])
        self.assertEqual(response.json['no_encontradas'], [])
        self.assertEqual(len(response.json['validas']), 5)
        applied = self.client('admin_sala').post(
            '/api/pedido-maestro',
            json={'action':'reemplazar','pedido':order.id,'revision':order.revision,'lineas':response.json['validas']},
            headers={'X-CSRFToken':'test'}
        )
        self.assertEqual(applied.status_code, 200, applied.data)
        db.session.expire_all()
        order = db.session.get(s.PedidoMaestro, order.id)
        self.assertEqual({line.producto for line in s.lines(order)}, {'P1','P2','P3','P4','P5'})
        self.assertEqual({line.area for line in s.lines(order)}, {s.AREAS[0]})

    def test_duplicate_aliases_preserve_inventory_and_master_rows(self):
        for product,name,stock in [('F1','PESCADO FILETE 180G',2),('F2','PESCADO FILETE 180G',3),('Z1','ZUKO DE NARANJA',4),('Z2','ZUKO DE NARANJA',5)]:
            db.session.add(Producto(id_producto=product,nombre_producto=name,unidad='und'));db.session.flush()
            db.session.add(InventarioSede(id_sede=1,id_producto=product,stock_actual=stock))
        db.session.commit()
        data={p['id']:p for p in s.inventory(1)}
        self.assertEqual(data['F1']['stock'],5);self.assertEqual(data['Z1']['stock'],9)
        self.assertNotIn('F2',data);self.assertNotIn('Z2',data)
        self.assertEqual(Producto.query.count(),7);self.assertEqual(InventarioSede.query.count(),6)
        db.create_all();self.assertEqual(InventarioSede.query.count(),6)

    def test_four_areas_are_visible_to_warehouse_and_calendar_freezes_at_emit(self):
        order,line=self.order()
        line.rush=15
        for i,area in enumerate(s.AREAS[1:],4):
            product=f'A{i}'
            db.session.add(Producto(id_producto=product,nombre_producto=area,unidad='und'));db.session.flush()
            db.session.add(InventarioSede(id_sede=1,id_producto=product,stock_actual=0));db.session.flush()
            s.add_line(order,self.user(),dict(producto=product,area=area,normal=10,sabado=20,domingo=30));db.session.flush()
            s.save_line(order,s.lines(order)[-1],self.user(),{'actual':0})
        row=db.session.get(AgendaPersistencia,1)
        row.datos_json=json.dumps({'configuracion':{'fechasEspecialesPeruSeeded':True},'fechasEspeciales':[{'fecha':order.entrega.isoformat(),'tipo':'rush','sedeId':1}]})
        s.emit(order,self.user());db.session.commit()
        data=s.serialize(order,self.user('admin_almacen'))
        self.assertEqual({x['area'] for x in data['lineas']},set(s.AREAS))
        # Sugerido Auto = max(0, Stock Par del día (rush=15) − Stock Actual (3)) = 12.
        self.assertEqual(line.sugerido,12)
        self.assertEqual(line.perfil,'rush')

    def test_manual_zero_profile_is_preserved(self):
        order, line = self.order()
        s.save_par(order, line, self.user(), dict(area=line.area, subarea=line.subarea,
                   normal=10, feriado=14, rush=0, domingo=13, manual_rush=True))
        db.session.flush()
        par = s.PedidoPar.query.filter_by(sede=1, turno='dia', producto=line.producto, area=line.area).one()
        self.assertEqual(par.rush, 0)
        self.assertTrue(par.manual_rush)
        s.save_par(order, line, self.user(), dict(normal=12, feriado=14, rush=0, domingo=13))
        self.assertEqual(line.rush, 0)

    def test_normal_auto_derives_unset_profiles(self):
        order, line = self.order()
        s.save_par(order, line, self.user(), dict(normal=12, feriado=0, rush=0, domingo=0))
        self.assertEqual((line.feriado, line.rush, line.domingo), (16, 14, 15))

    def test_site_increment_settings_enforce_site_role(self):
        payload = {'id_sede': 1, 'incrementos': {'feriado': 4, 'rush': 2, 'domingo': 3}}
        headers = {'X-CSRFToken': 'test'}
        self.assertEqual(self.client('cocinero').post('/api/admin/sede-subareas', json=payload, headers=headers).status_code, 403)
        self.assertEqual(self.client('admin_sala').post('/api/admin/sede-subareas',
                         json={**payload, 'id_sede': 2}, headers=headers).status_code, 403)
        response = self.client('admin_sala').post('/api/admin/sede-subareas', json=payload, headers=headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(s.site_increments(1), payload['incrementos'])

    def test_duplicate_subarea_links_consolidate_without_deleting_rows(self):
        historical_order, historical_line = self.order()
        historical_line.subarea = 'cocina_caliente'
        historical_order.estado = 'Pendiente'
        duplicate = Subarea(id_area=1, nombre_subarea='Cocina Caliente', tipo_subarea='fisica', activo=True)
        db.session.add(duplicate)
        db.session.flush()
        db.session.add(SubareaSede(id_sede=2, id_area=1, id_subarea=duplicate.id_subarea, activo=True))
        db.session.flush()
        s.consolidate_subareas()
        db.session.flush()
        self.assertFalse(duplicate.activo)
        self.assertTrue(db.session.get(SubareaSede, (2, 1, 1)).activo)
        self.assertEqual(s.enabled_areas(2), [s.AREAS[0]])
        self.assertEqual(historical_line.subarea, 'cocina_caliente')

    def test_order_template_is_empty_for_any_calendar_profile(self):
        with patch('pedidos_service.now_lima',return_value=datetime(2026,10,16,12,tzinfo=s.LIMA)):
            weekday = load_workbook(s.build_excel(1), data_only=False)
        with patch('pedidos_service.now_lima',return_value=datetime(2026,10,17,12,tzinfo=s.LIMA)):
            weekend = load_workbook(s.build_excel(1), data_only=False)
        for wb in (weekday, weekend):
            self.assertEqual(wb.sheetnames, ['LISTA_PEDIDO', 'GUIA_NOMBRES', 'CATALOGO_SEDE'])
            self.assertEqual(wb['LISTA_PEDIDO'].max_row, 1)
            self.assertEqual([c.value for c in wb['LISTA_PEDIDO'][1]],
                             ['ID_PRODUCTO','PRODUCTO','AREA','SUBAREA'])


if __name__ == '__main__':
    unittest.main()
