from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from flask import g, has_request_context
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import UniqueConstraint, event, select

db = SQLAlchemy()
LIMA_TZ = ZoneInfo('America/Lima')


def _lima_today():
	return datetime.now(LIMA_TZ).date()


# --- TABLAS MAESTRAS (Configuracion) ---

class Sede(db.Model):
	__tablename__ = 'sedes'
	id_sede = db.Column(db.Integer, primary_key=True)
	nombre_sede = db.Column(db.String(50), nullable=False)  # Almacen, Sede_17, Sede_20
	# Monto inicial base esperado por esta sede, definido por Admin General
	monto_inicial_base_esperado = db.Column(db.Float, default=0.0)


class Rol(db.Model):
	__tablename__ = 'roles'
	id_rol = db.Column(db.Integer, primary_key=True)
	nombre_rol = db.Column(db.String(50), nullable=False)  # admin_general, cocinero, etc.


class PermisoRol(db.Model):
	__tablename__ = 'permisos_rol'
	id_rol = db.Column(db.Integer, db.ForeignKey('roles.id_rol'), primary_key=True)
	modulo = db.Column(db.String(40), primary_key=True)
	lectura = db.Column(db.Boolean, nullable=False, default=False)
	escritura = db.Column(db.Boolean, nullable=False, default=False)


class CuponConsumo(db.Model):
	__tablename__ = 'cupones_consumo'
	id_cupon = db.Column(db.Integer, primary_key=True)
	codigo = db.Column(db.String(100), unique=True, nullable=False, index=True)
	monto = db.Column(db.Integer, nullable=False)
	fecha_vencimiento = db.Column(db.Date, nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='disponible')
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	utilizado_en = db.Column(db.DateTime)
	utilizado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))


class AuditoriaCupon(db.Model):
	__tablename__ = 'auditoria_cupones'
	id_auditoria = db.Column(db.Integer, primary_key=True)
	codigo = db.Column(db.String(100), nullable=False, index=True)
	accion = db.Column(db.String(20), nullable=False)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	fecha_hora = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AreaSedeRol(db.Model):
	__tablename__ = 'areas_sede_roles'
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), primary_key=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), primary_key=True)
	# A row without role is represented by a separate AreaSede record.
	id_rol = db.Column(db.Integer, db.ForeignKey('roles.id_rol'), primary_key=True)


class AreaSede(db.Model):
	__tablename__ = 'areas_sede'
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), primary_key=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), primary_key=True)


class OperacionLocal(db.Model):
	__tablename__ = 'operaciones_locales'
	id = db.Column(db.String(80), primary_key=True)
	id_usuario = db.Column(db.String(50), nullable=False)
	huella = db.Column(db.String(64), nullable=False)
	resultado_id = db.Column(db.Integer)
	creado_en = db.Column(db.DateTime, default=datetime.utcnow)


class EventoSistema(db.Model):
	__tablename__ = 'eventos_sistema'
	id = db.Column(db.Integer, primary_key=True)
	modulo = db.Column(db.String(40), nullable=False)
	id_sede = db.Column(db.Integer)
	id_usuario = db.Column(db.String(50))
	origen = db.Column(db.String(80))
	creado_en = db.Column(db.DateTime, default=datetime.utcnow)


class Turno(db.Model):
	__tablename__ = 'turnos'
	id_turno = db.Column(db.String(20), primary_key=True)  # MANANA, NOCHE, NA; legacy IDs retained for history.
	nombre_turno = db.Column(db.String(50), nullable=False)


class RecordatorioCierre(db.Model):
	__tablename__ = 'recordatorios_cierre'
	id_recordatorio = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'), nullable=False)
	hora_cierre = db.Column(db.String(5), nullable=False, default='23:00')
	activo = db.Column(db.Boolean, default=True)
	actualizado_en = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_sede', 'id_turno', name='uq_recordatorio_sede_turno'),)


class Categoria(db.Model):
	__tablename__ = 'categorias'
	id_categoria = db.Column(db.Integer, primary_key=True)
	nombre_categoria = db.Column(db.String(80), unique=True, nullable=False)


class Unidad(db.Model):
	__tablename__ = 'unidades'
	id_unidad = db.Column(db.Integer, primary_key=True)
	nombre_unidad = db.Column(db.String(50), unique=True, nullable=False)


class Area(db.Model):
	__tablename__ = 'areas'
	id_area = db.Column(db.Integer, primary_key=True)
	nombre_area = db.Column(db.String(50), unique=True, nullable=False)


class Subarea(db.Model):
	__tablename__ = 'subareas'
	id_subarea = db.Column(db.Integer, primary_key=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), nullable=False)
	nombre_subarea = db.Column(db.String(80), nullable=False)

	area = db.relationship('Area', backref='subareas')


# --- USUARIOS Y PERMISOS ---

class Usuario(UserMixin, db.Model):
	__tablename__ = 'usuarios'
	id_usuario = db.Column(db.String(50), primary_key=True)
	username = db.Column(db.String(50), unique=True, nullable=False)
	password_hash = db.Column(db.Text, nullable=False)
	nombre_completo = db.Column(db.String(120))
	nombres = db.Column(db.String(120))
	apellidos = db.Column(db.String(120))
	subarea = db.Column(db.String(40))
	# Deprecated migration input; never used to authorize session changes.
	puede_cambiar_turno_sede = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
	dni = db.Column(db.String(20))
	fecha_nacimiento = db.Column(db.Date)
	email = db.Column(db.String(120))
	telefono = db.Column(db.String(30))
	direccion = db.Column(db.String(180))
	bio = db.Column(db.String(240))
	foto_perfil_url = db.Column(db.String(500))
	activo = db.Column(db.Boolean, nullable=False, default=True)
	id_rol = db.Column(db.Integer, db.ForeignKey('roles.id_rol'))
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	puede_cambiar_turno = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
	puede_cambiar_sede = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())

	# Relaciones para acceder facil a los nombres
	rol = db.relationship('Rol', backref='usuarios')
	sede = db.relationship('Sede', backref='usuarios')
	turno = db.relationship('Turno', backref='usuarios')

	def get_id(self):
		return str(self.id_usuario)

	@property
	def rol_nombre(self):
		return self.rol.nombre_rol if self.rol else ''

	@property
	def turno_nombre(self):
		return self.turno.nombre_turno if self.turno else ''

	def _custom_permission(self, modulo):
		if not self.id_rol:
			return None
		if not has_request_context():
			return db.session.get(PermisoRol, (self.id_rol, modulo))
		# Negative results must also be cached; legacy roles have no override rows.
		cache = g.setdefault('role_permissions', {})
		if self.id_rol not in cache:
			cache[self.id_rol] = {p.modulo: p for p in PermisoRol.query.filter_by(id_rol=self.id_rol).all()}
		return cache[self.id_rol].get(modulo)

	def can_view(self, vista):
		if vista == 'usuarios':
			return self.rol_nombre == 'admin_general'
		if vista == 'arqueo' and self.rol_nombre != 'admin_general' and self.sede and self.sede.nombre_sede.strip().casefold() in {'almacen', 'almacén'}:
			return False
		if self.rol_nombre == 'admin_general':
			return True
		custom = self._custom_permission(vista)
		if custom is not None:
			return custom.lectura
		permissions = {
			'admin_general': {'inventario', 'movimientos', 'pedidos', 'checklist', 'arqueo', 'mermas', 'incidencias', 'horarios', 'ajustes', 'cupones', 'dashboard'},
			'admin_almacen': {'inventario', 'movimientos', 'pedidos', 'horarios', 'dashboard'},
			'personal_prod': {'inventario', 'movimientos', 'pedidos', 'dashboard'},
			'admin_sala': {'checklist', 'arqueo', 'mermas', 'incidencias', 'horarios', 'cupones', 'dashboard'},
			'cajera': {'arqueo', 'mermas', 'incidencias', 'dashboard'},
			'bartender': {'checklist', 'dashboard'},
			'cocinero': {'checklist', 'dashboard'},
		}
		return vista in permissions.get(self.rol_nombre, set())

	def can_write(self, modulo, action='insert'):
		if not self.can_view(modulo):
			return False
		if self.rol_nombre == 'admin_general':
			return True
		custom = self._custom_permission(modulo)
		if custom is not None:
			return custom.escritura and action in {'insert', 'update', 'delete'}
		full = {'insert', 'update', 'delete'}
		write_rules = {
			'cajera': {'arqueo': full},
			'bartender': {'checklist': {'insert'}},
			'admin_general': {
				'inventario': full,
				'movimientos': full,
				'pedidos': full,
				'checklist': full,
				'arqueo': full,
				'ajustes': full,
				'mermas': full,
				'incidencias': full,
				'horarios': full,
				'cupones': full,
			},
			'admin_almacen': {
				'inventario': full,
				'movimientos': full,
				'pedidos': full,
				'horarios': {'insert', 'update'},
			},
			'personal_prod': {
				'movimientos': {'insert'},
				'pedidos': {'insert', 'update'},
			},
			'admin_sala': {
				'checklist': full,
				'arqueo': full,
				'mermas': {'insert'},
				'incidencias': {'insert'},
				'horarios': {'insert', 'update'},
				'cupones': full,
			},
			'cocinero': {
				'checklist': {'insert'},
			},
		}
		return action in write_rules.get(self.rol_nombre, {}).get(modulo, set())


# --- INVENTARIO Y PRODUCTOS ---

class Proveedor(db.Model):
	__tablename__ = 'proveedores'
	id_proveedor = db.Column(db.Integer, primary_key=True)
	nombre_razon_social = db.Column(db.String(160), nullable=False, index=True)
	doc_numero = db.Column(db.String(11), unique=True, index=True)
	tipo_comprobante_habitual = db.Column(db.String(30))
	activo = db.Column(db.Boolean, nullable=False, default=True)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	accesos_rapidos = db.relationship(
		'ProveedorAccesoRapido',
		back_populates='proveedor',
		cascade='all, delete-orphan',
	)


class ProveedorAccesoRapido(db.Model):
	__tablename__ = 'proveedores_accesos_rapidos'
	id_acceso = db.Column(db.Integer, primary_key=True)
	id_proveedor = db.Column(
		db.Integer,
		db.ForeignKey('proveedores.id_proveedor', ondelete='CASCADE'),
		nullable=False,
		index=True,
	)
	atajo = db.Column(db.String(100), nullable=False)
	clave_normalizada = db.Column(db.String(100), nullable=False, unique=True, index=True)
	proveedor = db.relationship('Proveedor', back_populates='accesos_rapidos')


class CatalogoConceptoEgreso(db.Model):
	__tablename__ = 'catalogo_conceptos_egreso'
	id_concepto = db.Column(db.Integer, primary_key=True)
	nombre = db.Column(db.String(160), nullable=False, unique=True)
	clave_normalizada = db.Column(db.String(160), nullable=False, unique=True, index=True)
	activo = db.Column(db.Boolean, nullable=False, default=True)


class CatalogoConceptoIngreso(db.Model):
	__tablename__ = 'catalogo_conceptos_ingreso'
	id_concepto_ingreso = db.Column(db.Integer, primary_key=True)
	nombre = db.Column(db.String(160), nullable=False, unique=True)
	clave_normalizada = db.Column(db.String(160), nullable=False, unique=True, index=True)
	activo = db.Column(db.Boolean, nullable=False, default=True)


class CatalogoDestinoEgreso(db.Model):
	__tablename__ = 'catalogo_destinos_egreso'
	id_destino = db.Column(db.Integer, primary_key=True)
	nombre = db.Column(db.String(100), nullable=False, unique=True)
	clave_normalizada = db.Column(db.String(100), nullable=False, unique=True, index=True)
	activo = db.Column(db.Boolean, nullable=False, default=True)


class Producto(db.Model):
	__tablename__ = 'productos'
	id_producto = db.Column(db.String(50), primary_key=True)
	nombre_producto = db.Column(db.String(100), nullable=False)
	id_area = db.Column(db.String(50))  # Categoria de producto: Carnes, Pollos, Condimentos, etc.
	area = db.Column(db.String(20))  # Cocina o Sala
	subarea = db.Column(db.String(50))
	unidad = db.Column(db.String(50))
	costo_unitario = db.Column(db.Float, default=0.0)
	proveedor_id = db.Column(db.Integer, db.ForeignKey('proveedores.id_proveedor'))
	estado = db.Column(db.String(20), default='Activo')
	proveedor = db.relationship('Proveedor')


class InventarioSede(db.Model):
	__tablename__ = 'inventario_sedes'
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), primary_key=True)
	id_producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'), primary_key=True)
	stock_actual = db.Column(db.Float, default=0.0)
	punto_minimo = db.Column(db.Float, default=0.0)
	estado_stock = db.Column(db.String(20), nullable=False, default='normal')
	ultimo_costo = db.Column(db.Numeric(12, 4), nullable=False, default=0)
	costo_promedio = db.Column(db.Numeric(12, 4), nullable=False, default=0)

	__table_args__ = (
		UniqueConstraint('id_sede', 'id_producto', name='uq_inventario_sede_producto'),
	)


# --- OPERACIONES (Checklist, Pedidos, Movimientos, Caja) ---

class ChecklistPedido(db.Model):
	__tablename__ = 'checklist_pedidos'
	bloqueado_almacen_en = db.Column(db.DateTime)
	id_pedido = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	fecha = db.Column(db.DateTime, default=datetime.utcnow)
	creado_en = db.Column(db.DateTime, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime)
	id_ultimo_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	estado_general = db.Column(db.String(20), default='Pendiente')  # Pendiente, Enviado, Recibido


class DetallePedido(db.Model):
	__tablename__ = 'detalle_pedido'
	id_detalle = db.Column(db.Integer, primary_key=True)
	id_pedido = db.Column(db.Integer, db.ForeignKey('checklist_pedidos.id_pedido'))
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	id_producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'))
	cantidad_pedida = db.Column(db.Float, nullable=False)
	cantidad_entregada = db.Column(db.Float, default=0.0)
	estado_sede = db.Column(db.String(20), default='Pendiente')
	area_destino = db.Column(db.String(50))
	rol_solicitante = db.Column(db.String(50))


@event.listens_for(DetallePedido, 'before_insert')
def _snapshot_request_metadata(mapper, connection, detail):
	if not detail.area_destino:
		detail.area_destino = connection.execute(select(Producto.area).where(Producto.id_producto == detail.id_producto)).scalar() or ''
	if not detail.rol_solicitante:
		owner_id = detail.id_usuario
		if not owner_id:
			owner_id = connection.execute(select(ChecklistPedido.id_usuario).where(ChecklistPedido.id_pedido == detail.id_pedido)).scalar()
		detail.rol_solicitante = connection.execute(select(Rol.nombre_rol).join(Usuario, Usuario.id_rol == Rol.id_rol).where(Usuario.id_usuario == owner_id)).scalar() or ''


class PlantillaChecklistItem(db.Model):
	__tablename__ = 'plantilla_checklist_items'
	id_item = db.Column(db.Integer, primary_key=True)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'), nullable=False)
	area = db.Column(db.String(20), nullable=False, default='')
	id_producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'), nullable=False)
	creado_en = db.Column(db.DateTime, default=datetime.utcnow)

	__table_args__ = (
		UniqueConstraint('id_usuario', 'id_sede', 'id_turno', 'area', 'id_producto', name='uq_plantilla_checklist_scope_producto'),
	)


class MovimientoInventario(db.Model):
	__tablename__ = 'movimientos'
	id_movimiento = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'))
	cantidad = db.Column(db.Float, nullable=False)
	tipo = db.Column(db.String(20))  # ENTRADA / SALIDA
	motivo = db.Column(db.String(100))  # Envio a Sede 17, Ajuste Almacen
	fecha = db.Column(db.DateTime, default=datetime.utcnow)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))


class ArqueoCaja(db.Model):
	__tablename__ = 'arqueo_caja'
	id_arqueo = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	fecha = db.Column(db.Date, default=_lima_today)
	monto_inicial = db.Column(db.Float, default=0.0)
	monto_final = db.Column(db.Float, default=0.0)
	pos_tarjetas = db.Column(db.Float, default=0.0)
	yape = db.Column(db.Float, default=0.0)
	plin = db.Column(db.Float, default=0.0)
	efectivo = db.Column(db.Float, default=0.0)
	efectivo_a_entregar = db.Column(db.Float, default=0.0)
	# Efectivo realmente entregado por el administrador de sede (entrada manual)
	efectivo_entregado = db.Column(db.Float, default=0.0)
	efectivo_dejado_caja_recomendado = db.Column(db.Float, default=0.0)
	efectivo_dejado_caja_real = db.Column(db.Float, default=0.0)
	diferencia_efectivo_dejado = db.Column(db.Float, default=0.0)
	seccion_1_guardada = db.Column(db.Boolean, default=False)
	egresos_detallados_confirmados = db.Column(db.Boolean, default=False)
	ingresos_detallados_confirmados = db.Column(db.Boolean, default=False)
	efectivo_entregado_guardado = db.Column(db.Boolean, default=False)
	efectivo_dejado_guardado = db.Column(db.Boolean, default=False)
	campos_bloqueados_json = db.Column(db.Text, default='[]')
	venta_sistema_guardada = db.Column(db.Boolean, default=False)
	venta_sistema = db.Column(db.Float, default=0.0)
	gastos_json = db.Column(db.Text, default='[]')
	observaciones = db.Column(db.Text)
	cerrado_en = db.Column(db.DateTime)
	cerrado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	apertura_confirmada_en = db.Column(db.DateTime)
	apertura_confirmada_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	etapa_edicion = db.Column(db.Integer)

	__table_args__ = (
		UniqueConstraint('id_sede', 'id_turno', 'fecha', name='uq_arqueo_caja_sede_turno_fecha'),
	)


class ArqueoPropina(db.Model):
	__tablename__ = 'arqueo_propinas'
	id_propina = db.Column(db.Integer, primary_key=True)
	id_arqueo = db.Column(db.Integer, db.ForeignKey('arqueo_caja.id_arqueo'), nullable=False, index=True)
	tipo = db.Column(db.String(10), nullable=False, default='PROPINA')
	client_uuid = db.Column(db.String(36), nullable=False, unique=True)
	monto = db.Column(db.Numeric(12, 2), nullable=False)
	medio_pago = db.Column(db.String(10), nullable=False)
	mesero = db.Column(db.String(120), nullable=False)
	comprobante = db.Column(db.String(80), nullable=False)
	entregada = db.Column(db.Boolean, nullable=False, default=False)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	entregado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	entregado_en = db.Column(db.DateTime)
	__table_args__ = (
		db.CheckConstraint("tipo = 'PROPINA'", name='ck_propina_tipo'),
		db.CheckConstraint('monto > 0', name='ck_propina_monto'),
		db.CheckConstraint("medio_pago IN ('tarjeta', 'yape', 'plin')", name='ck_propina_medio'),
	)


class ArqueoCajaHistorial(db.Model):
	__tablename__ = 'arqueo_caja_historial'
	id_historial = db.Column(db.Integer, primary_key=True)
	id_arqueo = db.Column(db.Integer, db.ForeignKey('arqueo_caja.id_arqueo'), nullable=False)
	usuario_id = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	accion = db.Column(db.String(50), nullable=False)
	tipo_evento = db.Column(db.String(30), default='GUARDADO_MANUAL')
	campo_o_seccion_afectada = db.Column(db.String(120))
	fecha_hora = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
	valor_anterior = db.Column(db.Text)
	valor_nuevo = db.Column(db.Text)


class ArqueoComprobante(db.Model):
	__tablename__ = 'arqueo_comprobantes'
	id_comprobante = db.Column(db.Integer, primary_key=True)
	id_arqueo = db.Column(db.Integer, db.ForeignKey('arqueo_caja.id_arqueo'), nullable=False, index=True)
	tipo_movimiento = db.Column(db.String(10), nullable=False, index=True)
	fecha_operacion = db.Column(db.Date, nullable=False, index=True)
	tipo_comprobante = db.Column(db.String(30))
	serie_correlativo = db.Column(db.String(80))
	concepto = db.Column(db.String(160), nullable=False)
	id_concepto = db.Column(db.Integer, db.ForeignKey('catalogo_conceptos_egreso.id_concepto'))
	id_concepto_ingreso = db.Column(
		db.Integer, db.ForeignKey('catalogo_conceptos_ingreso.id_concepto_ingreso'),
	)
	proveedor_id = db.Column(db.Integer, db.ForeignKey('proveedores.id_proveedor'))
	proveedor_nombre = db.Column(db.String(160))
	proveedor_doc = db.Column(db.String(11))
	cliente_doc = db.Column(db.String(11))
	destino_id = db.Column(db.Integer, db.ForeignKey('catalogo_destinos_egreso.id_destino'))
	destino_nombre = db.Column(db.String(100))
	medio_pago = db.Column(db.String(20), nullable=False)
	numero_operacion = db.Column(db.String(80))
	importe = db.Column(db.Numeric(12, 2), nullable=False)
	sumado_a_cierre = db.Column(db.Boolean, nullable=False, default=False)
	estado = db.Column(db.String(12), nullable=False, default='activo')
	comprobante_url = db.Column(db.String(1000))
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	proveedor = db.relationship('Proveedor')
	concepto_catalogo = db.relationship('CatalogoConceptoEgreso')
	concepto_ingreso_catalogo = db.relationship('CatalogoConceptoIngreso')
	destino = db.relationship('CatalogoDestinoEgreso')
	usuario = db.relationship('Usuario')
	lineas = db.relationship(
		'ArqueoComprobanteLinea',
		back_populates='comprobante',
		cascade='all, delete-orphan',
		order_by='ArqueoComprobanteLinea.id_linea',
	)


class ArqueoComprobanteLinea(db.Model):
	__tablename__ = 'arqueo_comprobante_lineas'
	id_linea = db.Column(db.Integer, primary_key=True)
	id_comprobante = db.Column(
		db.Integer, db.ForeignKey('arqueo_comprobantes.id_comprobante', ondelete='CASCADE'),
		nullable=False, index=True,
	)
	concepto = db.Column(db.String(160), nullable=False)
	cantidad_medida = db.Column(db.String(60))
	destino_nombre = db.Column(db.String(60))
	importe = db.Column(db.Numeric(12, 2), nullable=False)
	comprobante = db.relationship('ArqueoComprobante', back_populates='lineas')


class ArqueoComprobanteHistorial(db.Model):
	__tablename__ = 'arqueo_comprobante_historial'
	id_historial = db.Column(db.Integer, primary_key=True)
	id_comprobante = db.Column(
		db.Integer, db.ForeignKey('arqueo_comprobantes.id_comprobante'), nullable=False, index=True,
	)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	accion = db.Column(db.String(30), nullable=False)
	cambios_json = db.Column(db.Text, nullable=False, default='{}')
	fecha_hora = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class ArqueoCamaraVinculo(db.Model):
	__tablename__ = 'arqueo_camara_vinculos'
	pc_nombre = db.Column(db.String(100))
	movil_nombre = db.Column(db.String(100))
	pc_visto_en = db.Column(db.DateTime)
	movil_visto_en = db.Column(db.DateTime)
	id_vinculo = db.Column(db.Integer, primary_key=True)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False, index=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'), nullable=False)
	fecha_operacion = db.Column(db.Date, nullable=False)
	codigo = db.Column(db.String(8), nullable=False, unique=True, index=True)
	token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	expira_en = db.Column(db.DateTime, nullable=False, index=True)
	sesion_pc = db.Column(db.String(64))
	invitacion_hash = db.Column(db.String(64))
	token_movil_hash = db.Column(db.String(64), index=True)
	captura_id = db.Column(db.String(36))
	fila_id = db.Column(db.String(64))
	entregada_en = db.Column(db.DateTime)
	foto_data = db.Column(db.LargeBinary)
	foto_nombre = db.Column(db.String(120))
	foto_mime = db.Column(db.String(40))


class Merma(db.Model):
	__tablename__ = 'mermas'
	id_merma = db.Column(db.Integer, primary_key=True)
	fecha = db.Column(db.Date, nullable=False, default=_lima_today)
	mes = db.Column(db.String(7), nullable=False)
	turno = db.Column(db.String(20), nullable=False)
	area = db.Column(db.String(80), nullable=False)
	id_producto = db.Column(db.String(50), db.ForeignKey('productos.id_producto'), nullable=False)
	tipo_merma = db.Column(db.String(80), nullable=False)
	cantidad = db.Column(db.Float, nullable=False)
	unidad = db.Column(db.String(50), nullable=False)
	costo_unitario = db.Column(db.Float, nullable=False, default=0.0)
	costo_total = db.Column(db.Float, nullable=False, default=0.0)
	responsable = db.Column(db.String(100), nullable=False)
	observaciones = db.Column(db.Text)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	bloqueada = db.Column(db.Boolean, default=False, nullable=False)
	producto = db.relationship('Producto')
	sede = db.relationship('Sede')


class Incidencia(db.Model):
	__tablename__ = 'incidencias'
	id_incidencia = db.Column(db.Integer, primary_key=True)
	fecha = db.Column(db.Date, nullable=False, default=_lima_today)
	mes = db.Column(db.String(7), nullable=False)
	incidencia = db.Column(db.String(120), nullable=False)
	descripcion = db.Column(db.Text)
	responsable = db.Column(db.String(100), nullable=False)
	encargado = db.Column(db.String(100), nullable=False)
	descuento = db.Column(db.Boolean, default=False, nullable=False)
	monto = db.Column(db.Float, default=0.0, nullable=False)
	proceso = db.Column(db.String(30), default='evaluacion', nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	bloqueada = db.Column(db.Boolean, default=False, nullable=False)
	sede = db.relationship('Sede')


class CatalogoMerma(db.Model):
	__tablename__ = 'catalogos_merma'
	id_catalogo = db.Column(db.Integer, primary_key=True)
	categoria = db.Column(db.String(30), nullable=False)
	nombre = db.Column(db.String(100), nullable=False)
	activo = db.Column(db.Boolean, default=True, nullable=False)

	__table_args__ = (UniqueConstraint('categoria', 'nombre', name='uq_catalogo_merma_categoria_nombre'),)


class AgendaAuditoria(db.Model):
	__tablename__ = 'agenda_auditoria'
	id_auditoria = db.Column(db.Integer, primary_key=True)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	accion = db.Column(db.String(40), nullable=False)
	entidad = db.Column(db.String(40), nullable=False)
	detalle_json = db.Column(db.Text)
	fecha_hora = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

	usuario = db.relationship('Usuario')


class AgendaPersistencia(db.Model):
	__tablename__ = 'agenda_persistencia'
	id_agenda = db.Column(db.Integer, primary_key=True, default=1)
	datos_json = db.Column(db.Text, nullable=False, default='{}')
	actualizado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	actualizado_en = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

	usuario = db.relationship('Usuario')
