from datetime import datetime
from io import BytesIO
import os
import unittest
from unittest.mock import patch

import openpyxl
from database import (
	db,
	Area,
	AreaSede,
	Categoria,
	InventarioSede,
	MovimientoInventario,
	Producto,
	Rol,
	Sede,
	Subarea,
	SubareaSede,
	Turno,
	Unidad,
	Usuario,
)


class ProductosInventarioTestCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		with patch.dict(os.environ, {'DATABASE_URL': 'sqlite:///:memory:', 'SECRET_KEY': 'prod-inv-tests'}):
			from app import create_app
			cls.app = create_app()
		cls.app.config['TESTING'] = True

	def setUp(self):
		with self.app.app_context():
			db.drop_all()
			db.create_all()
			roles = [
				Rol(id_rol=1, nombre_rol='admin_general'),
				Rol(id_rol=2, nombre_rol='admin_almacen'),
				Rol(id_rol=3, nombre_rol='admin_sala'),
				Rol(id_rol=4, nombre_rol='cocinero'),
				Rol(id_rol=5, nombre_rol='cajera'),
			]
			sedes = [
				Sede(id_sede=1, nombre_sede='Almacén Central'),
				Sede(id_sede=2, nombre_sede='Sede 17'),
				Sede(id_sede=3, nombre_sede='Sede 20'),
			]
			turno = Turno(id_turno='MANANA', nombre_turno='Mañana')
			cats = [Categoria(nombre_categoria='Abarrotes'), Categoria(nombre_categoria='Verduras')]
			units = [Unidad(nombre_unidad='kg'), Unidad(nombre_unidad='Litro')]
			cocina = Area(nombre_area='Cocina', nombre_normalizado='cocina', activo=True)
			bar = Area(nombre_area='Bar', nombre_normalizado='bar', activo=True)
			db.session.add_all(roles + sedes + [turno] + cats + units + [cocina, bar])
			db.session.flush()

			sub_cal = Subarea(id_area=cocina.id_area, nombre_subarea='cocina_caliente', nombre_normalizado='cocina_caliente', tipo_subarea='fisica', activo=True)
			sub_fria = Subarea(id_area=cocina.id_area, nombre_subarea='cocina_fria', nombre_normalizado='cocina_fria', tipo_subarea='fisica', activo=True)
			sub_barra = Subarea(id_area=bar.id_area, nombre_subarea='barra', nombre_normalizado='barra', tipo_subarea='fisica', activo=True)
			sub_mesero = Subarea(id_area=bar.id_area, nombre_subarea='mesero', nombre_normalizado='mesero', tipo_subarea='puesto', activo=True)
			db.session.add_all([sub_cal, sub_fria, sub_barra, sub_mesero])
			db.session.flush()

			# Sede 17: solo Cocina (sin Bar/barra)
			# Sede 20: Cocina + Bar (con barra)
			db.session.add_all([
				AreaSede(id_sede=2, id_area=cocina.id_area),
				SubareaSede(id_sede=2, id_area=cocina.id_area, id_subarea=sub_cal.id_subarea, activo=True),
				AreaSede(id_sede=3, id_area=cocina.id_area),
				AreaSede(id_sede=3, id_area=bar.id_area),
				SubareaSede(id_sede=3, id_area=cocina.id_area, id_subarea=sub_cal.id_subarea, activo=True),
				SubareaSede(id_sede=3, id_area=cocina.id_area, id_subarea=sub_fria.id_subarea, activo=True),
				SubareaSede(id_sede=3, id_area=bar.id_area, id_subarea=sub_barra.id_subarea, activo=True),
			])

			users = [
				Usuario(id_usuario='admin', username='admin', password_hash='x', id_rol=1, id_sede=1, id_turno='MANANA'),
				Usuario(id_usuario='almacen', username='almacen', password_hash='x', id_rol=2, id_sede=1, id_turno='MANANA'),
				Usuario(id_usuario='sala', username='sala', password_hash='x', id_rol=3, id_sede=2, id_turno='MANANA'),
				Usuario(id_usuario='chef', username='chef', password_hash='x', id_rol=4, id_sede=2, id_turno='MANANA'),
				Usuario(id_usuario='cajera', username='cajera', password_hash='x', id_rol=5, id_sede=2, id_turno='MANANA'),
			]
			p1 = Producto(id_producto='P001', nombre_producto='AJÍ AMARILLO', id_area='Verduras', unidad='kg', area='Cocina', subarea='cocina_caliente', estado='Activo')
			p2 = Producto(id_producto='P002', nombre_producto='Arroz Extra', id_area='Abarrotes', unidad='kg', area='Cocina', subarea='cocina_caliente', estado='Activo')
			db.session.add_all(users + [p1, p2])
			db.session.flush()
			db.session.add_all([
				InventarioSede(id_sede=2, id_producto='P001', area='Cocina', subarea='cocina_caliente', stock_actual=5, punto_minimo=2),
				InventarioSede(id_sede=3, id_producto='P001', area='Cocina', subarea='cocina_caliente', stock_actual=8, punto_minimo=3),
			])
			db.session.commit()

			self.cocina_id = cocina.id_area
			self.bar_id = bar.id_area

	def client(self, user_id):
		c = self.app.test_client()
		with c.session_transaction() as sess:
			sess.update(_user_id=user_id, _fresh=True, _csrf_token='tok', app_date='2026-12-29')
		return c

	def test_rbac_separation(self):
		admin = self.client('admin')
		almacen = self.client('almacen')
		cajera = self.client('cajera')
		self.assertEqual(admin.get('/productos').status_code, 200)
		self.assertEqual(admin.get('/inventario').status_code, 200)
		self.assertEqual(almacen.get('/productos').status_code, 403)  # sin acceso por rol
		self.assertEqual(almacen.get('/inventario').status_code, 200)
		with self.app.app_context():
			cajera_user = db.session.get(Usuario, 'cajera')
			self.assertTrue(cajera_user.can_view('cupones'))
			self.assertFalse(cajera_user.can_view('productos'))

	def test_category_and_unit_rename_propagates_across_all_products_and_sites(self):
		admin = self.client('admin')
		with self.app.app_context():
			cat = Categoria.query.filter_by(nombre_categoria='Verduras').one()
			unit = Unidad.query.filter_by(nombre_unidad='kg').one()
			cat_id, unit_id = cat.id_categoria, unit.id_unidad

		res_cat = admin.post('/api/productos/categorias', json={
			'action': 'rename', 'id_categoria': cat_id, 'nombre': 'Ajíes y Verduras',
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(res_cat.status_code, 200)
		self.assertEqual(res_cat.json['affected'], 1)

		res_unit = admin.post('/api/productos/unidades', json={
			'action': 'rename', 'id_unidad': unit_id, 'nombre': 'Kilogramo',
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(res_unit.status_code, 200)
		self.assertEqual(res_unit.json['affected'], 2)

		inv_sede17 = admin.get('/inventario?id_sede=2').get_data(as_text=True)
		inv_sede20 = admin.get('/inventario?id_sede=3').get_data(as_text=True)
		self.assertIn('Ajíes y Verduras', inv_sede17)
		self.assertIn('Kilogramo', inv_sede17)
		self.assertIn('Ajíes y Verduras', inv_sede20)
		self.assertIn('Kilogramo', inv_sede20)

	def test_sede_area_subarea_cascade_blocks_bar_in_sede_17(self):
		admin = self.client('admin')
		tree17 = admin.get('/api/ubicaciones/cascada?id_sede=2').json['tree']['2']
		tree20 = admin.get('/api/ubicaciones/cascada?id_sede=3').json['tree']['3']
		self.assertNotIn('Bar', tree17['areas'])
		self.assertIn('Bar', tree20['areas'])
		self.assertEqual(tree20['areas']['Bar'], ['barra'])
		# Subárea de tipo 'puesto' (mesero) NO se mezcla en las ubicaciones físicas
		self.assertNotIn('mesero', tree20['areas']['Bar'])

		# Validación de cascada: Bar/barra no está habilitada en Sede 17 -> rechazada
		from inventario_service import validate_sede_area_subarea
		with self.app.app_context():
			area, subarea, error = validate_sede_area_subarea(2, 'Bar', 'barra')
			self.assertEqual((area, subarea), ('', ''))
			self.assertIn('no está habilitada', error)

			# Bar/barra habilitada en Sede 20 -> aceptada y canonicalizada
			area, subarea, error = validate_sede_area_subarea(3, 'Bar', 'barra')
			self.assertIsNone(error)
			self.assertEqual((area, subarea), ('Bar', 'barra'))

	def test_productos_excel_template_styling_and_full_import(self):
		admin = self.client('admin')
		resp = admin.get('/productos/plantilla')
		self.assertEqual(resp.status_code, 200)
		wb = openpyxl.load_workbook(BytesIO(resp.data))
		ws = wb.active
		self.assertEqual(ws['A1'].fill.start_color.rgb[-6:], '333333')
		self.assertEqual(ws['A1'].font.color.rgb[-6:], 'E5C77F')
		self.assertTrue(ws['A1'].font.bold)
		self.assertEqual(ws['A1'].border.bottom.color.rgb[-6:], 'E5C77F')
		self.assertGreaterEqual(ws.column_dimensions['B'].width, len('EJEMPLO - Arroz Extra') + 4)
		all_text = '\n'.join(str(cell.value or '') for row in ws.iter_rows() for cell in row)
		self.assertIn('LEYENDA DE REFERENCIA', all_text)
		self.assertIn('Verduras', all_text)
		self.assertIn('Activo, Inactivo', all_text)

		# Subir actualización completa de Productos
		up = openpyxl.Workbook()
		uws = up.active
		uws.append(['ID', 'Producto', 'Categoría', 'Unidad', 'Estado'])
		uws.append(['P001', 'Ají amarillo fresco', 'Verduras', 'kg', 'Activo'])
		uws.append(['P003', 'Limón sutil', 'Verduras', 'kg', 'Activo'])
		buf = BytesIO()
		up.save(buf)
		buf.seek(0)
		imp = admin.post('/productos/import', data={'excel_file': (buf, 'productos.xlsx')},
		                 headers={'X-CSRFToken': 'tok', 'X-Requested-With': 'XMLHttpRequest'})
		self.assertEqual(imp.status_code, 200, imp.get_data(as_text=True))
		self.assertEqual(imp.json['created'], 1)
		self.assertEqual(imp.json['updated'], 1)
		with self.app.app_context():
			self.assertEqual(db.session.get(Producto, 'P001').nombre_producto, 'Ají amarillo fresco')
			self.assertIsNotNone(db.session.get(Producto, 'P003'))
			self.assertIsNotNone(db.session.get(InventarioSede, (1, 'P003')))
			self.assertIsNone(db.session.get(InventarioSede, (2, 'P003')))
			self.assertIsNone(db.session.get(InventarioSede, (3, 'P003')))

	def test_inventario_excel_strict_validation_preview_and_apply(self):
		admin = self.client('admin')

		# 1. Archivo con inconsistencias (nombre alterado + ID inexistente)
		bad_wb = openpyxl.Workbook()
		bws = bad_wb.active
		bws.append(['ID', 'Producto', 'Categoría', 'Unidad', 'Punto mínimo', 'Stock'])
		bws.append(['P001', 'NOMBRE EQUIVOCADO', 'Verduras', 'kg', 2, 10])
		bws.append(['P999', 'Fantasma', 'Verduras', 'kg', 1, 5])
		buf = BytesIO()
		bad_wb.save(buf)
		buf.seek(0)
		prev = admin.post('/inventario/import/preview', data={'id_sede': '2', 'excel_file': (buf, 'inv_bad.xlsx')},
		                  headers={'X-CSRFToken': 'tok', 'X-Requested-With': 'XMLHttpRequest'})
		self.assertEqual(prev.status_code, 200)
		self.assertFalse(prev.json['ok'])
		self.assertEqual(prev.json['error_count'], 2)
		self.assertTrue(any(e['field'] == 'Producto' and e['row'] == 2 for e in prev.json['errors']))
		self.assertTrue(any(e['field'] == 'ID' and e['row'] == 3 for e in prev.json['errors']))

		# Confirmar archivo con errores debe bloquearse
		blocked = admin.post('/inventario/import/confirm', json={'token': prev.json['token']},
		                     headers={'X-CSRFToken': 'tok'})
		self.assertEqual(blocked.status_code, 400)

		# 2. Archivo válido (actualiza P001 y agrega P002 a Sede 17)
		ok_wb = openpyxl.Workbook()
		ows = ok_wb.active
		ows.append(['ID', 'Producto', 'Categoría', 'Unidad', 'Punto mínimo', 'Stock'])
		ows.append(['P001', 'AJÍ AMARILLO', 'Verduras', 'kg', 6, 15])
		ows.append(['P002', 'Arroz Extra', 'Abarrotes', 'kg', 4, 20])
		obuf = BytesIO()
		ok_wb.save(obuf)
		obuf.seek(0)
		prev_ok = admin.post('/inventario/import/preview', data={'id_sede': '2', 'excel_file': (obuf, 'inv_ok.xlsx')},
		                     headers={'X-CSRFToken': 'tok', 'X-Requested-With': 'XMLHttpRequest'})
		self.assertTrue(prev_ok.json['ok'])
		self.assertEqual(prev_ok.json['valid_count'], 2)
		confirm = admin.post('/inventario/import/confirm', json={'token': prev_ok.json['token']},
		                     headers={'X-CSRFToken': 'tok'})
		self.assertEqual(confirm.status_code, 200)
		self.assertEqual(confirm.json['applied'], 2)
		self.assertEqual(confirm.json['added'], 1)
		with self.app.app_context():
			self.assertEqual(db.session.get(InventarioSede, (2, 'P001')).stock_actual, 15)
			self.assertEqual(db.session.get(InventarioSede, (2, 'P001')).punto_minimo, 6)
			self.assertEqual(db.session.get(InventarioSede, (2, 'P002')).stock_actual, 20)

	def test_inline_stock_step_and_fuzzy_search(self):
		admin = self.client('admin')
		res = admin.post('/api/inventario/stock-step', json={
			'id_sede': 2, 'id_producto': 'P001', 'delta': -1,
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(res.status_code, 200)
		self.assertEqual(res.json['stock_actual'], 4)
		with self.app.app_context():
			mov = MovimientoInventario.query.filter_by(id_sede=2, id_producto='P001').first()
			self.assertIsNotNone(mov)
			self.assertEqual(mov.tipo, 'SALIDA')
			self.assertEqual(mov.cantidad, 1)

		from inventario_service import get_site_inventory_rows
		with self.app.app_context():
			hits = get_site_inventory_rows(2, q='aji')
			self.assertEqual([p.id_producto for p, _, _ in hits], ['P001'])

	def test_central_vs_operational_site_default_loading_and_manual_add(self):
		admin = self.client('admin')
		with self.app.app_context():
			# Limpiar filas manuales previas en Sede 17 y Sede 20 para simular sedes operativas nuevas
			InventarioSede.query.filter(InventarioSede.id_sede.in_([2, 3])).delete(synchronize_session=False)
			db.session.commit()
			from inventario_service import sync_master_stock_rows
			sync_master_stock_rows()
			db.session.commit()
			self.assertEqual(InventarioSede.query.filter_by(id_sede=1).count(), 2)
			self.assertEqual(InventarioSede.query.filter_by(id_sede=2).count(), 0)
			self.assertEqual(InventarioSede.query.filter_by(id_sede=3).count(), 0)

		# Crear producto nuevo en Productos -> aparece solo en Almacén Central/Producción (stock 0)
		created = admin.post('/api/productos/save', json={
			'id_producto': 'P010', 'nombre_producto': 'Fondo de pollo',
			'categoria': 'Abarrotes', 'unidad': 'Litro', 'estado': 'Activo',
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(created.status_code, 200)
		with self.app.app_context():
			central_row = db.session.get(InventarioSede, (1, 'P010'))
			self.assertIsNotNone(central_row)
			self.assertEqual(central_row.stock_actual, 0)
			self.assertIsNone(db.session.get(InventarioSede, (2, 'P010')))
			self.assertIsNone(db.session.get(InventarioSede, (3, 'P010')))

		# Empty state exacto en Sede 17
		empty_html = admin.get('/inventario?id_sede=2').get_data(as_text=True)
		self.assertIn('Esta sede aún no tiene productos en inventario. Usa Importar o + Nuevo para agregar solo los productos que necesita.', empty_html)

		# Productos disponibles para agregar manualmente en Sede 17
		avail = admin.get('/api/inventario/productos-disponibles?id_sede=2').json['items']
		self.assertEqual({item['id_producto'] for item in avail}, {'P001', 'P002', 'P010'})

		# Agregar manualmente solo P002 a Sede 17
		added = admin.post('/api/inventario/agregar', json={
			'id_sede': 2, 'id_producto': 'P002', 'area': 'Cocina', 'subarea': 'cocina_caliente',
			'punto_minimo': 3, 'stock_actual': 7,
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(added.status_code, 200)
		with self.app.app_context():
			self.assertEqual(InventarioSede.query.filter_by(id_sede=2).count(), 1)
			self.assertEqual(db.session.get(InventarioSede, (2, 'P002')).stock_actual, 7)
			self.assertEqual(InventarioSede.query.filter_by(id_sede=3).count(), 0)

	def test_table_edit_mode_default_locked_and_stock_set(self):
		admin = self.client('admin')
		html = admin.get('/inventario?id_sede=2').get_data(as_text=True)
		self.assertIn('data-edit-mode="false"', html)
		self.assertIn('id="btn-toggle-table-edit"', html)
		self.assertIn('aria-pressed="false"', html)
		self.assertIn('aria-label="Editar tabla"', html)
		self.assertIn('hd-lock-icon hd-readonly-only', html)
		self.assertIn('data-stock-input value="5" aria-label="Stock de AJÍ AMARILLO" disabled', html)

		# Guardado exacto de stock (usado al presionar Enter)
		res = admin.post('/api/inventario/stock-set', json={
			'id_sede': 2, 'id_producto': 'P001', 'stock_actual': 12.5,
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(res.status_code, 200)
		self.assertEqual(res.json['stock_actual'], 12.5)
		with self.app.app_context():
			self.assertEqual(db.session.get(InventarioSede, (2, 'P001')).stock_actual, 12.5)
			mov = MovimientoInventario.query.filter_by(id_sede=2, id_producto='P001').order_by(MovimientoInventario.id_movimiento.desc()).first()
			self.assertIsNotNone(mov)
			self.assertEqual(mov.tipo, 'ENTRADA')
			self.assertAlmostEqual(mov.cantidad, 7.5)

	def test_bidirectional_sync_permisos_horarios_and_inventario_sede_rename(self):
		from catalog_sync_service import sync_agenda_assignments_to_subareas_sede, propagate_catalog_names
		from database import AgendaPersistencia
		import json

		admin = self.client('admin')
		# 1. Configurar Sede 20 desde /api/admin/sede-subareas -> refleja en asignacionesCatalogo
		with self.app.app_context():
			sub_barra = Subarea.query.filter_by(nombre_subarea='barra').one()
			sub_mesero = Subarea.query.filter_by(nombre_subarea='mesero').one()
			barra_id, mesero_id = sub_barra.id_subarea, sub_mesero.id_subarea
		res = admin.post('/api/admin/sede-subareas', json={
			'id_sede': 3, 'id_area': self.bar_id, 'enable_area': True,
			'subarea_ids': [barra_id, mesero_id],
		}, headers={'X-CSRFToken': 'tok'})
		self.assertEqual(res.status_code, 200)
		cat = admin.get('/api/horarios/catalogos').json
		asig_s3 = [a for a in cat['asignacionesCatalogo'] if int(a['sedeId']) == 3]
		self.assertTrue(asig_s3, 'asignacionesCatalogo debe incluir Sede 3')
		self.assertIn(barra_id, asig_s3[0]['subareaIds'])
		self.assertIn(mesero_id, asig_s3[0]['subareaIds'])
		sub_types = {s['id']: s['tipoSubarea'] for s in cat['subareas']}
		self.assertEqual(sub_types[barra_id], 'fisica')
		self.assertEqual(sub_types[mesero_id], 'puesto')

		# 2. Actualizar asignaciones desde Horarios -> refleja en SQL SubareaSede
		with self.app.app_context():
			sync_agenda_assignments_to_subareas_sede(db.session, {
				'asignacionesCatalogo': [{
					'id': 1, 'sedeId': 2, 'turnoId': 'MANANA',
					'areaIds': [self.cocina_id],
					'subareaIds': [],
					'puestos': [],
				}],
			})
			db.session.commit()
			self.assertEqual(SubareaSede.query.filter_by(id_sede=2).count(), 0)
			self.assertEqual(AreaSede.query.filter_by(id_sede=2, id_area=self.cocina_id).count(), 1)

		# 3. Renombrar Área y Subárea -> propaga a InventarioSede.area y InventarioSede.subarea
		with self.app.app_context():
			inv = db.session.get(InventarioSede, (3, 'P001'))
			inv.id_area_sede = self.cocina_id
			inv.area = 'Cocina'
			sub_cal = Subarea.query.filter_by(nombre_subarea='cocina_caliente').one()
			inv.id_subarea_sede = sub_cal.id_subarea
			inv.subarea = 'cocina_caliente'
			cocina_area = db.session.get(Area, self.cocina_id)
			cocina_area.nombre_area = 'Cocina Central'
			cocina_area.nombre_normalizado = 'cocina_central'
			sub_cal.nombre_subarea = 'Cocina Caliente Principal'
			sub_cal.nombre_normalizado = 'cocina_caliente_principal'
			propagate_catalog_names(db.session)
			db.session.commit()
			updated = db.session.get(InventarioSede, (3, 'P001'))
			self.assertEqual(updated.area, 'Cocina Central')
			self.assertEqual(updated.subarea, 'Cocina Caliente Principal')


if __name__ == '__main__':
	unittest.main()
