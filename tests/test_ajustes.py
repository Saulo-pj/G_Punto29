import os
import unittest
import io
import tempfile
from datetime import date
from unittest.mock import patch

from sqlalchemy import text
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    db, Sede, Rol, Turno, Usuario, Producto, ChecklistPedido, DetallePedido,
    PlantillaChecklistItem, MovimientoInventario, ArqueoCaja, ArqueoCajaHistorial,
    Merma, Incidencia, AgendaAuditoria, AgendaPersistencia, Proveedor,
    ProveedorAccesoRapido,
)


class TestAjustes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # La URL se fija antes de importar app: el modulo inicializa la BD al importar.
        with patch.dict(os.environ, DATABASE_URL='sqlite:///:memory:', SECRET_KEY='test-ajustes'):
            from app import create_app
            cls.app = create_app()
        cls.app.config['TESTING'] = True
        with cls.app.app_context():
            db.session.execute(text('PRAGMA foreign_keys=ON'))
            db.session.commit()

    def setUp(self):
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            db.session.add_all([
                Rol(id_rol=1, nombre_rol='admin_general'),
                Rol(id_rol=2, nombre_rol='admin_sala'),
                Sede(id_sede=1, nombre_sede='Sede real'),
                Sede(id_sede=2, nombre_sede='Otra sede'),
                Turno(id_turno='NA', nombre_turno='N/A'),
                Turno(id_turno='NOCHE', nombre_turno='Noche'),
            ])
            db.session.flush()
            self.password_hash = generate_password_hash('original')
            db.session.add_all([
                Usuario(id_usuario='admin', username='admin', password_hash='unused',
                        id_rol=1, id_sede=1, id_turno='NA'),
                Usuario(id_usuario='12345678', username='12345678', password_hash=self.password_hash,
                        id_rol=2, id_sede=1, id_turno='NA', dni='12345678', nombres='Ana', apellidos='Pérez', nombre_completo='Ana Pérez',
                        fecha_nacimiento=date(1990, 1, 2), email='ejemplo@example.test',
                        telefono='999999999', direccion='Direccion de prueba', bio='Perfil de prueba'),
            ])
            db.session.commit()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['_user_id'] = 'admin'
            session['_fresh'] = True
            session['_csrf_token'] = 'test-token'

    def post_update(self, **overrides):
        data = dict(tipo_form='update_usuario', old_id_usuario='12345678',
                    id_usuario='12345678', username='12345678', password='',
                    id_rol='2', id_sede='1', id_turno='NA', nombres='Ana', apellidos='Pérez', email='ejemplo@example.test', csrf_token='test-token')
        data.update(overrides)
        return self.client.post('/admin/ajustes', data=data)

    def test_update_without_changing_id(self):
        response = self.post_update(username='editado', id_rol='1', id_sede='2', id_turno='NOCHE')
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            self.assertEqual((user.username, user.id_rol, user.id_sede, user.id_turno),
                             ('editado', 1, 2, 'NOCHE'))
            self.assertEqual(user.password_hash, self.password_hash)

    def test_change_password(self):
        self.post_update(password='nueva-password123')
        with self.app.app_context():
            self.assertTrue(check_password_hash(db.session.get(Usuario, '12345678').password_hash,
                                                'nueva-password123'))

    def test_rename_preserves_profile_and_all_foreign_keys(self):
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            before = {c.name: getattr(user, c.name) for c in Usuario.__table__.columns}
            db.session.add(Producto(id_producto='P1', nombre_producto='Producto'))
            db.session.flush()
            pedido = ChecklistPedido(id_usuario='12345678', id_sede=1, id_turno='NA')
            arqueo = ArqueoCaja(
                id_usuario='12345678', id_sede=1, id_turno='NA',
                cerrado_por='12345678', apertura_confirmada_por='12345678',
            )
            db.session.add_all([pedido, arqueo])
            db.session.flush()
            db.session.add_all([
                DetallePedido(id_pedido=pedido.id_pedido, id_usuario='12345678', id_producto='P1', cantidad_pedida=1),
                PlantillaChecklistItem(id_usuario='12345678', id_sede=1, id_turno='NA', id_producto='P1'),
                MovimientoInventario(id_usuario='12345678', id_sede=1, id_producto='P1', cantidad=1),
                ArqueoCajaHistorial(id_arqueo=arqueo.id_arqueo, usuario_id='12345678', accion='prueba'),
                Merma(id_usuario='12345678', id_sede=1, id_producto='P1', mes='2026-09', turno='NA',
                      area='cocina', tipo_merma='prueba', cantidad=1, unidad='kg', responsable='12345678'),
                Incidencia(id_usuario='12345678', id_sede=1, mes='2026-09', incidencia='prueba',
                           responsable='12345678', encargado='admin'),
                AgendaAuditoria(id_usuario='12345678', accion='prueba', entidad='prueba'),
            ])
            agenda = db.session.get(AgendaPersistencia, 1)
            if agenda is None:
                agenda = AgendaPersistencia(id_agenda=1)
                db.session.add(agenda)
            agenda.actualizado_por = '12345678'
            db.session.commit()
        response = self.post_update(id_usuario='23456789')
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Usuario, '12345678'))
            user = db.session.get(Usuario, '23456789')
            before['id_usuario'] = '23456789'
            before['dni'] = '23456789'
            self.assertEqual({c.name: getattr(user, c.name) for c in Usuario.__table__.columns}, before)
            for table in db.metadata.sorted_tables:
                for fk in table.foreign_keys:
                    if fk.target_fullname == 'usuarios.id_usuario':
                        values = db.session.execute(db.select(fk.parent)).scalars().all()
                        self.assertNotIn('12345678', values, table.name)

    def test_rename_current_admin_keeps_session(self):
        self.post_update(old_id_usuario='admin', id_usuario='87654321', username='admin', id_rol='1')
        with self.client.session_transaction() as session:
            self.assertEqual(session['_user_id'], '87654321')
        self.assertEqual(self.client.get('/admin/ajustes').status_code, 200)

    def test_duplicate_id_or_username_does_not_modify_user(self):
        for changes in ({'id_usuario': 'admin'}, {'username': 'ADMIN'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.post_update(**changes).status_code, 422)
                with self.app.app_context():
                    self.assertEqual(db.session.get(Usuario, '12345678').username, '12345678')

    def test_invalid_assignments_do_not_modify_user(self):
        for changes in ({'id_rol': ''}, {'id_sede': '999'}, {'id_turno': 'missing'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.post_update(username='editado', **changes).status_code, 422)
                with self.app.app_context():
                    self.assertEqual(db.session.get(Usuario, '12345678').username, '12345678')

    def test_failed_rename_rolls_back_every_change(self):
        with self.app.app_context():
            db.session.execute(text("""CREATE TRIGGER reject_user_delete BEFORE DELETE ON usuarios
                BEGIN SELECT RAISE(ABORT, 'forced failure'); END"""))
            db.session.commit()
        with self.assertLogs(self.app.logger, level='ERROR'):
            response = self.post_update(id_usuario='23456789', username='editado')
        self.assertEqual(response.status_code, 422)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Usuario, '23456789'))
            self.assertEqual(db.session.get(Usuario, '12345678').username, '12345678')
        with self.client.session_transaction() as session:
            self.assertFalse(any(category == 'ok' for category, _ in session.get('_flashes', [])))

    def test_repeated_seed_preserves_existing_sedes(self):
        from app import _seed_catalogs
        with self.app.app_context():
            for _ in range(2):
                _seed_catalogs()
            self.assertEqual([s.nombre_sede for s in Sede.query.order_by(Sede.id_sede)],
                             ['Sede real', 'Otra sede'])

    def test_empty_database_seeds_only_almacen(self):
        from app import _seed_catalogs
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            _seed_catalogs()
            _seed_catalogs()
            self.assertEqual([s.nombre_sede for s in Sede.query.all()], ['Almacen'])
            self.assertIsNotNone(Usuario.query.filter_by(username='admin').first())

    def test_edit_form_contains_csrf_token(self):
        from html.parser import HTMLParser

        class Forms(HTMLParser):
            def __init__(self):
                super().__init__()
                self.forms = []
                self.current = None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == 'form':
                    self.current = {}
                elif tag == 'input' and self.current is not None:
                    self.current[attrs.get('name')] = attrs.get('value', '')

            def handle_endtag(self, tag):
                if tag == 'form' and self.current is not None:
                    self.forms.append(self.current)
                    self.current = None

        parser = Forms()
        parser.feed(self.client.get('/admin/usuarios').get_data(as_text=True))
        edits = [f for f in parser.forms if f.get('tipo_form') == 'update_usuario']
        self.assertEqual(len(edits), 2)
        for form in edits:
            self.assertEqual(form.get('csrf_token'), 'test-token')

    def test_create_user_modal_and_live_filters_render(self):
        response = self.client.get('/admin/usuarios')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        for marker in ('id="create-user-dialog"', 'id="open-create-user"', 'id="user-search"',
                       'id="user-role-filter"', 'id="user-active-filters"', 'static/js/admin-users.js'):
            self.assertIn(marker, page)
        created = self.client.post('/admin/ajustes', data={
            'csrf_token': 'test-token',
            'tipo_form': 'usuario',
            'id_usuario': '34567890',
            'username': 'nuevo-empleado',
            'nombres': 'Nuevo', 'apellidos': 'empleado',
            'email': 'nuevo@example.test',
            'password': 'clave-segura-123',
            'id_rol': '2',
            'id_sede': '1',
            'id_turno': 'NA',
        })
        self.assertIn(created.status_code, (200, 302))
        with self.app.app_context():
            user = db.session.get(Usuario, '34567890')
            self.assertEqual(user.nombre_completo, 'Nuevo empleado')
            self.assertTrue(user.activo)

    def test_configuration_calendar_and_permissions_return_link_render(self):
        settings = self.client.get('/admin/ajustes')
        self.assertEqual(settings.status_code, 200)
        settings_page = settings.get_data(as_text=True)
        for marker in ('id="app-date-trigger"', 'id="app-date-calendar"',
                       'static/js/date-picker.js', 'href="#settings-providers"'):
            self.assertIn(marker, settings_page)

        permissions = self.client.get('/admin/permisos')
        self.assertEqual(permissions.status_code, 200)
        permissions_page = permissions.get_data(as_text=True)
        self.assertIn('Volver a Ajustes', permissions_page)
        self.assertIn('Operación diaria', permissions_page)
        self.assertIn('Control y seguimiento', permissions_page)
        self.assertIn('Administración', permissions_page)

    def test_provider_and_search_shortcut_are_persisted_and_queryable(self):
        provider_response = self.client.post('/admin/ajustes', data={
            'csrf_token': 'test-token',
            'tipo_form': 'catalogo_add',
            'catalogo_tipo': 'proveedor',
            'nombre': 'Ferretería Norte',
            'doc_numero': '12345678',
        })
        self.assertIn(provider_response.status_code, (200, 302))
        with self.app.app_context():
            provider = Proveedor.query.filter_by(doc_numero='12345678').one()
            provider_id = provider.id_proveedor
        shortcut_response = self.client.post('/admin/ajustes', data={
            'csrf_token': 'test-token',
            'tipo_form': 'proveedor_atajo_add',
            'id_proveedor': str(provider_id),
            'atajo': 'ferreteria norte local',
        })
        self.assertIn(shortcut_response.status_code, (200, 302))
        found = self.client.get('/api/arqueo/catalogos?tipo=proveedor&q=ferreteria%20norte%20local')
        self.assertEqual(found.status_code, 200)
        self.assertTrue(any('ferreteria norte local' in item['aliases'] for item in found.json['items']))
        with self.app.app_context():
            self.assertEqual(ProveedorAccesoRapido.query.filter_by(id_proveedor=provider_id).count(), 1)

    def test_profile_renders_and_saves_private_photo(self):
        response = self.client.get('/perfil')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('data-mi-cuenta', page)
        self.assertIn('Foto de perfil de usuario', page)
        self.assertIn('Cambiar contraseña', page)
        self.assertIn('Perfil real', page)
        self.assertIn('Ver mi horario', page)
        self.assertIn('data-mi-avatar-input', page)
        self.assertIn('data-mi-password-form', page)
        self.assertIn('/mi-cuenta/assets/css/mi-cuenta.css', page)
        self.assertIn('/mi-cuenta/assets/js/mi-cuenta.js', page)
        sidebar = page.split('<aside class="sidebar">', 1)[1].split('</aside>', 1)[0]
        self.assertIn('title="Ver mi perfil"', sidebar)
        self.assertIn('href="/perfil"', sidebar)
        self.assertIn('sidebar-privacy-link', sidebar)
        self.assertNotIn('sidebar-account-link', sidebar)
        self.assertNotIn('>Mi cuenta<', sidebar)
        redirect = self.client.get('/mi-cuenta')
        self.assertEqual(redirect.status_code, 302)
        self.assertEqual(redirect.headers['Location'], '/perfil')

        image_path = os.path.join(os.path.dirname(__file__), '..', 'static', 'img', 'LogoBlanco.png')
        with open(image_path, 'rb') as image_file:
            image_data = image_file.read()
        original_instance_path = self.app.instance_path
        with tempfile.TemporaryDirectory() as upload_directory:
            self.app.instance_path = upload_directory
            try:
                saved = self.client.post('/perfil', data={
                    'csrf_token': 'test-token',
                    'nombres': 'Admin', 'apellidos': 'de prueba',
                    'dni': '12345678',
                    'fecha_nacimiento': '',
                    'email': 'admin@example.test',
                    'telefono': '',
                    'direccion': '',
                    'bio': '',
                    'foto_perfil': (io.BytesIO(image_data), 'perfil.png', 'image/png'),
                })
                self.assertEqual(saved.status_code, 302)
                with self.app.app_context():
                    user = db.session.get(Usuario, 'admin')
                    self.assertEqual(user.nombre_completo, 'Admin de prueba')
                    photo_url = user.foto_perfil_url
                    self.assertIn('/media/profile/', photo_url)
                photo = self.client.get(photo_url)
                self.assertEqual(photo.status_code, 200)
                self.assertEqual(photo.mimetype, 'image/png')
                self.assertEqual(photo.headers['Cache-Control'], 'private, max-age=86400')
                photo.close()
            finally:
                self.app.instance_path = original_instance_path


if __name__ == '__main__':
    unittest.main()
