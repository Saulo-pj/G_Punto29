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
	nombre_mostrar = db.Column(db.String(50))
	nombre_normalizado = db.Column(db.String(80))
	descripcion = db.Column(db.String(255))
	activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
	id_cargo = db.Column(db.Integer, unique=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))

	area = db.relationship('Area', foreign_keys=[id_area])
	subarea = db.relationship('Subarea', foreign_keys=[id_subarea])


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


class SubareaSede(db.Model):
	__tablename__ = 'subareas_sede'
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), primary_key=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), primary_key=True)
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'), primary_key=True)
	activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())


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
	nombre_normalizado = db.Column(db.String(50), unique=True)
	activo = db.Column(db.Boolean, nullable=False, default=True)


class Subarea(db.Model):
	__tablename__ = 'subareas'
	id_subarea = db.Column(db.Integer, primary_key=True)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), nullable=False)
	nombre_subarea = db.Column(db.String(80), nullable=False)
	nombre_normalizado = db.Column(db.String(80))
	tipo_subarea = db.Column(db.String(20), nullable=False, default='ambos', server_default='ambos')
	activo = db.Column(db.Boolean, nullable=False, default=True)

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
	def rol_mostrar(self):
		return (self.rol.nombre_mostrar or self.rol.nombre_rol) if self.rol else ''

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
			'admin_general': {'productos', 'inventario', 'movimientos', 'pedidos', 'checklist', 'arqueo', 'mermas', 'incidencias', 'horarios', 'ajustes', 'cupones', 'relevo', 'dashboard'},
			'rrhh': {'horarios', 'dashboard'},
			'personal_rrhh': {'horarios', 'dashboard'},
			'recursos_humanos': {'horarios', 'dashboard'},
			'admin_almacen': {'inventario', 'movimientos', 'pedidos', 'horarios', 'dashboard'},
			'admin_produccion': {'inventario', 'movimientos', 'pedidos', 'dashboard'},
			'personal_prod': {'inventario', 'movimientos', 'pedidos', 'dashboard'},
			'admin_sala': {'checklist', 'arqueo', 'mermas', 'incidencias', 'horarios', 'cupones', 'relevo', 'dashboard'},
			'cajera': {'arqueo', 'mermas', 'incidencias', 'cupones', 'dashboard'},
			'bartender': {'dashboard'},
			'cocinero': {'dashboard'},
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
			'admin_general': {
				'productos': full,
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
				'relevo': full,
			},
			'rrhh': {'horarios': full},
			'personal_rrhh': {'horarios': full},
			'recursos_humanos': {'horarios': full},
			'admin_almacen': {
				'inventario': full,
				'movimientos': full,
				'pedidos': full,
				'horarios': {'insert', 'update'},
			},
			'admin_produccion': {'inventario': full, 'movimientos': full, 'pedidos': full},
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
				'relevo': full,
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
	area = db.Column(db.String(50))
	subarea = db.Column(db.String(80))
	id_area_sede = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea_sede = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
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


class MermaDetalle(db.Model):
	"""Datos adicionales sin alterar registros históricos de mermas."""
	__tablename__ = 'merma_detalles'
	id_merma = db.Column(db.Integer, db.ForeignKey('mermas.id_merma'), primary_key=True)
	clave_envio = db.Column(db.String(64), unique=True, nullable=False)
	hora = db.Column(db.String(5), nullable=False)
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), nullable=False)
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'), nullable=False)
	responsables_json = db.Column(db.Text, nullable=False)
	descuento = db.Column(db.Boolean, nullable=False, default=False)
	monto = db.Column(db.Numeric(12, 2), nullable=False, default=0)
	foto = db.Column(db.LargeBinary)
	foto_tipo = db.Column(db.String(30))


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


class IncidenciaDetalle(db.Model):
	"""Datos estructurados de incidencias sin alterar registros historicos."""
	__tablename__ = 'incidencia_detalles'
	id_incidencia = db.Column(db.Integer, db.ForeignKey('incidencias.id_incidencia'), primary_key=True)
	clave_envio = db.Column(db.String(64), unique=True, nullable=False)
	hora = db.Column(db.String(5), nullable=False)
	turno = db.Column(db.String(20))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'), nullable=False)
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'), nullable=False)
	responsables_json = db.Column(db.Text, nullable=False)
	gravedad = db.Column(db.String(20), nullable=False, default='Media')
	foto = db.Column(db.LargeBinary)
	foto_tipo = db.Column(db.String(30))
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class RevisionAprobacion(db.Model):
	"""Estado de revision y aprobacion de incidencias y mermas en Solicitudes."""
	__tablename__ = 'revisiones_aprobacion'
	id_revision = db.Column(db.Integer, primary_key=True)
	tipo = db.Column(db.String(20), nullable=False)
	id_referencia = db.Column(db.Integer, nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='registrada')
	visto_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	visto_en = db.Column(db.DateTime)
	resuelto_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	resuelto_en = db.Column(db.DateTime)
	motivo = db.Column(db.Text)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

	__table_args__ = (UniqueConstraint('tipo', 'id_referencia', name='uq_revision_tipo_referencia'),)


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


# --- RR. HH. / Jornada laboral (separado de inventario y operaciones) ---

class FichaTrabajador(db.Model):
	__tablename__ = 'fichas_trabajador'
	id_ficha = db.Column(db.Integer, primary_key=True)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), unique=True)
	dni = db.Column(db.String(20), unique=True)
	nombres = db.Column(db.String(120), nullable=False)
	apellidos = db.Column(db.String(120), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
	estado = db.Column(db.String(20), nullable=False, default='activo')
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class HorarioPlanificado(db.Model):
	__tablename__ = 'horarios_planificados'
	id_horario = db.Column(db.Integer, primary_key=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False, index=True)
	fecha = db.Column(db.Date, nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'), nullable=False)
	hora_entrada = db.Column(db.String(5), nullable=False)
	hora_salida = db.Column(db.String(5), nullable=False)
	refrigerio_minutos = db.Column(db.Integer, nullable=False, default=45)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='trabaja')
	id_solicitud = db.Column(db.Integer, db.ForeignKey('solicitudes_laborales.id_solicitud'))
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_ficha', 'fecha', name='uq_horario_ficha_fecha'),)


class ProgramacionHorario(db.Model):
	__tablename__ = 'programaciones_horario'
	id_programacion = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
	fecha_inicio = db.Column(db.Date, nullable=False)
	fecha_fin = db.Column(db.Date, nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='Borrador')
	version = db.Column(db.Integer, nullable=False, default=1)
	publicado_en = db.Column(db.DateTime)
	publicado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	cerrado_en = db.Column(db.DateTime)
	cerrado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class AsignacionHorario(db.Model):
	__tablename__ = 'asignaciones_horario'
	id_asignacion = db.Column(db.Integer, primary_key=True)
	id_programacion = db.Column(db.Integer, db.ForeignKey('programaciones_horario.id_programacion'), nullable=False, index=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'))
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
	fecha = db.Column(db.Date, nullable=False)
	hora_entrada = db.Column(db.String(5), nullable=False)
	hora_salida = db.Column(db.String(5), nullable=False)
	es_turno_abierto = db.Column(db.Boolean, nullable=False, default=False)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class PlantillaHorario(db.Model):
	__tablename__ = 'plantillas_horario'
	id_plantilla = db.Column(db.Integer, primary_key=True)
	nombre = db.Column(db.String(120), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_turno = db.Column(db.String(20), db.ForeignKey('turnos.id_turno'))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	id_subarea = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
	descripcion = db.Column(db.Text)
	datos_json = db.Column(db.Text, nullable=False, default='[]')
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class ExcepcionHorario(db.Model):
	__tablename__ = 'excepciones_horario'
	id_excepcion = db.Column(db.Integer, primary_key=True)
	id_programacion = db.Column(db.Integer, db.ForeignKey('programaciones_horario.id_programacion'), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	propuesto_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	tipo = db.Column(db.String(40), nullable=False)
	motivo = db.Column(db.Text, nullable=False)
	bloqueos_json = db.Column(db.Text, nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='pendiente')
	revisado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	revisado_en = db.Column(db.DateTime)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AvisoHorarioPublicacion(db.Model):
	__tablename__ = 'avisos_horario_publicacion'
	id_aviso = db.Column(db.Integer, primary_key=True)
	id_programacion = db.Column(db.Integer, db.ForeignKey('programaciones_horario.id_programacion'), nullable=False)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	confirmado_en = db.Column(db.DateTime)


class MarcacionAsistencia(db.Model):
	__tablename__ = 'marcaciones_asistencia'
	id_marcacion = db.Column(db.Integer, primary_key=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False, index=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_sede_destino = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_tramo = db.Column(db.Integer, nullable=False, default=1)
	es_doblete = db.Column(db.Boolean, nullable=False, default=False)
	es_apoyo = db.Column(db.Boolean, nullable=False, default=False)
	fecha = db.Column(db.Date, nullable=False)
	tipo = db.Column(db.String(30), nullable=False)  # entrada, refrigerio_salida, refrigerio_retorno, salida
	marca_timestamp = db.Column(db.DateTime, nullable=False)
	origen = db.Column(db.String(20), nullable=False, default='manual')
	id_dispositivo = db.Column(db.String(100))
	codigo_externo = db.Column(db.String(100))
	timestamp_dispositivo = db.Column(db.DateTime)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('origen', 'codigo_externo', name='uq_marcacion_codigo_externo'),)


class SolicitudCorreccionMarcacion(db.Model):
	__tablename__ = 'solicitudes_correccion_marcacion'
	id_solicitud = db.Column(db.Integer, primary_key=True)
	id_marcacion = db.Column(db.Integer, db.ForeignKey('marcaciones_asistencia.id_marcacion'), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	propuesto_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	motivo = db.Column(db.Text, nullable=False)
	evidencia_nombre = db.Column(db.String(255))
	evidencia_ruta = db.Column(db.String(500))
	valor_propuesto_json = db.Column(db.Text, nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='pendiente')  # pendiente, aprobada, rechazada
	revisado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	revisado_en = db.Column(db.DateTime)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class CorreccionMarcacion(db.Model):
	__tablename__ = 'correcciones_marcacion'
	id_correccion = db.Column(db.Integer, primary_key=True)
	id_marcacion = db.Column(db.Integer, db.ForeignKey('marcaciones_asistencia.id_marcacion'), nullable=False)
	id_solicitud = db.Column(db.Integer, db.ForeignKey('solicitudes_correccion_marcacion.id_solicitud'))
	version = db.Column(db.Integer, nullable=False)
	valor_anterior_json = db.Column(db.Text, nullable=False)
	valor_nuevo_json = db.Column(db.Text, nullable=False)
	motivo = db.Column(db.Text, nullable=False)
	aprobado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_marcacion', 'version', name='uq_correccion_marcacion_version'),)


class ParametrosLaboralesSede(db.Model):
	__tablename__ = 'parametros_laborales_sede'
	id_parametro = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	vigente_desde = db.Column(db.Date, nullable=False)
	razon_social = db.Column(db.String(200), nullable=False)
	regimen_laboral = db.Column(db.String(20), nullable=False)  # General, MYPE
	compensa_tardanza_exceso = db.Column(db.Boolean, nullable=False, default=False)
	politica_vacaciones = db.Column(db.Text, nullable=False, default='')
	politica_descanso_feriado = db.Column(db.Text, nullable=False, default='')
	politica_redondeo = db.Column(db.Text, nullable=False, default='exacto')
	refrigerio_minutos = db.Column(db.Integer, nullable=False, default=45)
	tolerancia_entrada_minutos = db.Column(db.Integer, nullable=False, default=10)
	tolerancia_retorno_minutos = db.Column(db.Integer, nullable=False, default=5)
	tolerancia_salida_anticipada_minutos = db.Column(db.Integer, nullable=False, default=0)
	tolerancia_exceso_salida_minutos = db.Column(db.Integer, nullable=False, default=15)
	regla_sobretiempo_json = db.Column(db.Text, nullable=False, default='{"primeras_horas":2,"porcentaje_inicial":25,"porcentaje_siguiente":35}')
	tipo_cierre = db.Column(db.String(20), nullable=False, default='mensual')
	actualizado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_sede', 'vigente_desde', name='uq_parametros_sede_vigencia'),)


class FeriadoLaboral(db.Model):
	__tablename__ = 'feriados_laborales'
	id_feriado = db.Column(db.Integer, primary_key=True)
	fecha = db.Column(db.Date, nullable=False)
	nombre = db.Column(db.String(100), nullable=False)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	id_area = db.Column(db.Integer, db.ForeignKey('areas.id_area'))
	descanso_aplica = db.Column(db.Boolean, nullable=False, default=True)
	activo = db.Column(db.Boolean, nullable=False, default=True)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class DocumentoTrabajador(db.Model):
	__tablename__ = 'documentos_trabajador'
	id_documento = db.Column(db.Integer, primary_key=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	tipo = db.Column(db.String(40), nullable=False)  # sanidad, contrato, dni, anexo
	nombre_archivo = db.Column(db.String(255), nullable=False)
	ruta_privada = db.Column(db.String(500), nullable=False)
	fecha_vencimiento = db.Column(db.Date)
	mime = db.Column(db.String(100), nullable=False)
	tamano_bytes = db.Column(db.Integer, nullable=False)
	activo = db.Column(db.Boolean, nullable=False, default=True)
	subido_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	subido_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class IncidenciaLaboral(db.Model):
	__tablename__ = 'incidencias_laborales'
	id_incidencia = db.Column(db.Integer, primary_key=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False, index=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	fecha = db.Column(db.Date, nullable=False)
	tipo = db.Column(db.String(40), nullable=False)
	motivo = db.Column(db.Text)
	responsable = db.Column(db.String(120), nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='pendiente')
	es_sensible = db.Column(db.Boolean, nullable=False, default=False)
	nombre_archivo = db.Column(db.String(255))
	ruta_privada = db.Column(db.String(500))
	mime = db.Column(db.String(100))
	tamano_bytes = db.Column(db.Integer)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class SolicitudLaboral(db.Model):
	__tablename__ = 'solicitudes_laborales'
	id_solicitud = db.Column(db.Integer, primary_key=True)
	tipo = db.Column(db.String(30), nullable=False)  # vacaciones, apoyo, intercambio
	id_ficha_solicitante = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	id_ficha_candidato = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'))
	id_sede_origen = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_sede_destino = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	fecha_inicio = db.Column(db.Date, nullable=False)
	fecha_fin = db.Column(db.Date, nullable=False)
	hora_entrada = db.Column(db.String(5))
	hora_salida = db.Column(db.String(5))
	id_puesto = db.Column(db.Integer, db.ForeignKey('subareas.id_subarea'))
	payload_json = db.Column(db.Text, nullable=False, default='{}')
	estado = db.Column(db.String(30), nullable=False, default='Borrador')
	opinion_sede = db.Column(db.Text)
	motivo = db.Column(db.Text)
	plazo_respuesta = db.Column(db.DateTime)
	aprobador_titular = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	aprobador_suplente = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	solicitado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	revisado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	revisado_en = db.Column(db.DateTime)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class HistorialSolicitudLaboral(db.Model):
	__tablename__ = 'historial_solicitudes_laborales'
	id_historial = db.Column(db.Integer, primary_key=True)
	id_solicitud = db.Column(db.Integer, db.ForeignKey('solicitudes_laborales.id_solicitud'), nullable=False)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	estado_anterior = db.Column(db.String(30))
	estado_nuevo = db.Column(db.String(30), nullable=False)
	motivo = db.Column(db.Text)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class ReservaCobertura(db.Model):
	__tablename__ = 'reservas_cobertura'
	id_reserva = db.Column(db.Integer, primary_key=True)
	id_solicitud = db.Column(db.Integer, db.ForeignKey('solicitudes_laborales.id_solicitud'))
	id_ficha_candidato = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	id_sede_origen = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	id_sede_destino = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'))
	fecha = db.Column(db.Date, nullable=False)
	hora_entrada = db.Column(db.String(5), nullable=False)
	hora_salida = db.Column(db.String(5), nullable=False)
	estado = db.Column(db.String(20), nullable=False, default='activa')
	reservado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	expira_en = db.Column(db.DateTime, nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_ficha_candidato', 'fecha', 'hora_entrada', 'hora_salida', name='uq_reserva_candidato_horario'),)


class SaldoVacacional(db.Model):
	__tablename__ = 'saldos_vacacionales'
	id_saldo = db.Column(db.Integer, primary_key=True)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	anio = db.Column(db.Integer, nullable=False)
	dias_disponibles = db.Column(db.Integer, nullable=False, default=0)
	dias_gozados = db.Column(db.Integer, nullable=False, default=0)
	dias_pendientes_aprobacion = db.Column(db.Integer, nullable=False, default=0)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_ficha', 'anio', name='uq_saldo_vacacional_ficha_anio'),)


class NotificacionSolicitud(db.Model):
	__tablename__ = 'notificaciones_solicitudes'
	id_notificacion = db.Column(db.Integer, primary_key=True)
	id_solicitud = db.Column(db.Integer, db.ForeignKey('solicitudes_laborales.id_solicitud'), nullable=False)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	destino = db.Column(db.String(30), nullable=False)
	leida_en = db.Column(db.DateTime)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class PeriodoCierre(db.Model):
	__tablename__ = 'periodos_cierre'
	id_periodo = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	tipo = db.Column(db.String(20), nullable=False)  # quincenal, mensual
	fecha_inicio = db.Column(db.Date, nullable=False)
	fecha_fin = db.Column(db.Date, nullable=False)
	estado = db.Column(db.String(30), nullable=False, default='Abierto')
	version = db.Column(db.Integer, nullable=False, default=1)
	enviado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	enviado_en = db.Column(db.DateTime)
	cerrado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	cerrado_en = db.Column(db.DateTime)
	reabierto_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	reabierto_en = db.Column(db.DateTime)
	motivo_reapertura = db.Column(db.Text)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_sede', 'tipo', 'fecha_inicio', 'fecha_fin', 'version', name='uq_periodo_sede_corte_version'),)


class SnapshotPeriodo(db.Model):
	__tablename__ = 'snapshots_periodo'
	id_snapshot = db.Column(db.Integer, primary_key=True)
	id_periodo = db.Column(db.Integer, db.ForeignKey('periodos_cierre.id_periodo'), nullable=False)
	version = db.Column(db.Integer, nullable=False)
	datos_json = db.Column(db.Text, nullable=False)
	parametros_json = db.Column(db.Text, nullable=False)
	creado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	creado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_periodo', 'version', name='uq_snapshot_periodo_version'),)


class ConformidadPeriodo(db.Model):
	__tablename__ = 'conformidades_periodo'
	id_conformidad = db.Column(db.Integer, primary_key=True)
	id_periodo = db.Column(db.Integer, db.ForeignKey('periodos_cierre.id_periodo'), nullable=False)
	id_ficha = db.Column(db.Integer, db.ForeignKey('fichas_trabajador.id_ficha'), nullable=False)
	estado = db.Column(db.String(20), nullable=False)  # conforme, observado
	observacion = db.Column(db.Text)
	confirmado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	confirmado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)

	__table_args__ = (UniqueConstraint('id_periodo', 'id_ficha', name='uq_conformidad_periodo_ficha'),)


class ConfirmacionAsistencia(db.Model):
	__tablename__ = 'confirmaciones_asistencia'
	id_confirmacion = db.Column(db.Integer, primary_key=True)
	id_sede = db.Column(db.Integer, db.ForeignKey('sedes.id_sede'), nullable=False)
	fecha = db.Column(db.Date, nullable=False)
	id_turno = db.Column(db.String(40), nullable=False, default='ALL')
	estado = db.Column(db.String(20), nullable=False, default='confirmada')  # confirmada, desbloqueada
	version = db.Column(db.Integer, nullable=False, default=1)
	confirmado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	confirmado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	desbloqueado_por = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'))
	desbloqueado_en = db.Column(db.DateTime)
	motivo = db.Column(db.Text)
	actualizado_en = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

	__table_args__ = (UniqueConstraint('id_sede', 'fecha', 'id_turno', name='uq_confirmacion_asistencia_scope'),)


class AuditoriaRRHH(db.Model):
	__tablename__ = 'auditoria_rrhh'
	id_auditoria = db.Column(db.Integer, primary_key=True)
	id_usuario = db.Column(db.String(50), db.ForeignKey('usuarios.id_usuario'), nullable=False)
	accion = db.Column(db.String(60), nullable=False)
	entidad = db.Column(db.String(60), nullable=False)
	entidad_id = db.Column(db.String(100))
	valor_anterior_json = db.Column(db.Text)
	valor_nuevo_json = db.Column(db.Text)
	motivo = db.Column(db.Text)
	fecha_hora = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
	inmutable = db.Column(db.Boolean, nullable=False, default=True)
