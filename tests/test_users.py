import os
import json
import unittest
import subprocess
from unittest.mock import patch

from sqlalchemy import text
from database import db, Usuario, Rol, Sede, Turno, Area, Subarea, AgendaPersistencia, PermisoRol, Incidencia, Merma, ArqueoCaja


class UsersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, DATABASE_URL='sqlite:///:memory:', SECRET_KEY='users-test'):
            from app import create_app
            cls.app = create_app()
        cls.app.config['TESTING'] = True

    def setUp(self):
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            db.session.add_all([Rol(id_rol=i, nombre_rol=name) for i, name in enumerate(
                ['admin_general', 'admin_sala', 'cajera', 'cocinero', 'bartender', 'personal_prod'], 1)])
            db.session.add_all([Sede(id_sede=1, nombre_sede='Centro'), Sede(id_sede=2, nombre_sede='Norte'),
                                Turno(id_turno='MANANA', nombre_turno='Manana'), Turno(id_turno='NOCHE', nombre_turno='Noche')])
            db.session.flush()
            db.session.add_all([Area(id_area=1, nombre_area='cocina'), Area(id_area=2, nombre_area='sala')])
            db.session.flush()
            db.session.add_all([Subarea(id_subarea=1, id_area=1, nombre_subarea='cocina_general'),
                                Subarea(id_subarea=2, id_area=2, nombre_subarea='sala_general')])
            db.session.add(Usuario(id_usuario='legacy-admin', username='admin', password_hash='unused', id_rol=1, id_sede=1, id_turno='MANANA'))
            db.session.commit()
        self.client = self.client_for('legacy-admin')

    def client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = user
            session['_fresh'] = True
            session['_csrf_token'] = 'token'
        return client

    def create(self, **overrides):
        data = dict(tipo_form='usuario', id_usuario='12345678', username='ana', nombres='Ana María', apellidos='Pérez Soto',
                    password='clave123', email='', id_rol='3', id_sede='1', id_turno='MANANA', csrf_token='token')
        data.update(overrides)
        return self.client.post('/admin/usuarios', data=data)

    def test_navigation_validation_and_legacy_data(self):
        self.assertNotIn('id="create-user-dialog"', self.client.get('/admin/ajustes').text)
        page = self.client.get('/admin/usuarios').text
        self.assertIn('Administrador de Sede', page)
        self.assertIn('legacy-admin', page)
        self.assertIn('name="nombres"', page)
        self.assertIn('name="puede_cambiar_sede"', page)
        self.assertIn('name="puede_cambiar_turno"', page)
        for field, value in [('id_usuario', '1234567a'), ('id_usuario', '１２３４５６７８'), ('id_usuario', '123456789'),
                             ('username', ''), ('nombres', ''), ('apellidos', ''), ('email', 'a@b'),
                             ('password', 'abcdefgh'), ('password', '12345678'), ('password', 'abc123')]:
            with self.subTest(field=field, value=value):
                self.assertEqual(self.create(**{field: value}).status_code, 422)
        self.assertEqual(self.create().status_code, 302)
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            self.assertEqual(user.nombre_completo, 'Ana María Pérez Soto')
            self.assertFalse(user.puede_cambiar_turno_sede)
            self.assertIsNotNone(db.session.get(Usuario, 'legacy-admin'))

    def test_unique_dni_and_case_insensitive_username(self):
        self.create()
        self.assertEqual(self.create(username='another').status_code, 422)
        self.assertEqual(self.create(id_usuario='23456789', username='ANA').status_code, 422)
        with self.app.app_context():
            db.session.add(Usuario(id_usuario='legacy', dni='34567890', username='legacy', password_hash='unused'))
            db.session.commit()
        self.assertEqual(self.create(id_usuario='34567890', username='new').status_code, 422)

    def test_rotation_only_for_two_roles(self):
        for role in range(1, 7):
            self.assertEqual(self.create(id_usuario=f'1234567{role}', username=f'user{role}', id_rol=str(role),
                                         subarea='cocina_general', puede_cambiar_sede='on', puede_cambiar_turno='on').status_code, 302)
            with self.app.app_context():
                self.assertEqual(db.session.get(Usuario, f'1234567{role}').puede_cambiar_turno, role in {2, 3})

    def test_cook_requires_subarea(self):
        self.assertEqual(self.create(id_rol='4').status_code, 422)
        self.assertEqual(self.create(id_rol='4', subarea='cocina_fria').status_code, 302)

    def test_role_area_subarea_create_and_role_update_sync_to_agenda(self):
        response = self.client.post('/admin/permisos', data={
            'csrf_token': 'token', 'action': 'role', 'nombre': 'supervisor',
            'nombre_mostrar': 'Supervisor', 'id_area': '2', 'id_subarea': '2',
            'descripcion': 'Supervisión de turno',
        })
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            role = Rol.query.filter_by(nombre_rol='supervisor').one()
            self.assertEqual((role.nombre_mostrar, role.id_area, role.id_subarea), ('Supervisor', 2, 2))
            self.assertEqual(role.descripcion, 'Supervisión de turno')
            self.assertTrue(role.activo)
            agenda = json.loads(db.session.get(AgendaPersistencia, 1).datos_json)
            cargo = next(item for item in agenda['cargos'] if item['roleId'] == role.id_rol)
            self.assertEqual((cargo['nombre'], cargo['areaId'], cargo['subareaId']), ('Supervisor', 2, 2))
            self.assertEqual(cargo['descripcion'], 'Supervisión de turno')

        # Duplicate normalized name rejected without adding a second row
        dup_res = self.client.post('/admin/permisos', data={
            'csrf_token': 'token', 'action': 'role', 'nombre': 'supervisor_2',
            'nombre_mostrar': '  SUPERVÍSOR  ', 'id_area': '2', 'id_subarea': '2',
        })
        self.assertEqual(dup_res.status_code, 200)
        self.assertIn(b'Ya existe un Rol / Cargo equivalente', dup_res.data)
        with self.app.app_context():
            self.assertEqual(Rol.query.filter_by(nombre_normalizado='supervisor').count(), 1)

        # Updating role name renders the new display name in /admin/permisos and /admin/usuarios
        with self.app.app_context():
            role_id = Rol.query.filter_by(nombre_rol='supervisor').one().id_rol
        upd_res = self.client.post('/admin/permisos', data={
            'csrf_token': 'token', 'action': 'role_update', 'id_rol': str(role_id),
            'nombre_mostrar': 'Lider de Cocina', 'id_area': '2', 'id_subarea': '2',
        })
        self.assertEqual(upd_res.status_code, 200)
        self.assertIn(b'Lider de Cocina', upd_res.data)
        users_res = self.client.get('/admin/usuarios')
        self.assertIn(b'Lider de Cocina', users_res.data)

    def test_catalog_normalized_names_and_inventory_rename(self):
        from catalog_sync_service import catalog_key
        self.assertEqual(catalog_key('Cocina fría'), catalog_key('cocina_fria'))
        with self.app.app_context():
            area = Area.query.filter_by(nombre_area='cocina').one()
            subarea = Subarea.query.filter_by(id_area=area.id_area, nombre_subarea='cocina_general').first()
            if subarea:
                subarea.nombre_subarea = 'Cocina General'
                subarea.nombre_normalizado = catalog_key('Cocina General')
                db.session.commit()
                from catalog_sync_service import ensure_role_catalog
                ensure_role_catalog(db.session)
                db.session.commit()
                agenda = json.loads(db.session.get(AgendaPersistencia, 1).datos_json)
                reflected = next((item for item in agenda.get('subareas', []) if item['id'] == subarea.id_subarea), None)
                self.assertIsNotNone(reflected)

    def test_cashier_read_only_defaults_and_matrix_override(self):
        self.create()
        client = self.client_for('12345678')
        for path in ['/admin/usuarios', '/admin/permisos']:
            self.assertEqual(client.get(path).status_code, 403)
        for module in ['incidencias', 'mermas']:
            self.assertEqual(client.get('/' + module).status_code, 200)
            client.post('/' + module, data={'csrf_token': 'token'})
            with self.app.app_context():
                user = db.session.get(Usuario, '12345678')
                self.assertTrue(user.can_view(module))
                self.assertFalse(user.can_write(module))
                db.session.add(PermisoRol(id_rol=3, modulo=module, lectura=True, escritura=True))
                db.session.commit()
                self.assertTrue(user.can_write(module))
        with self.app.app_context():
            self.assertEqual(Incidencia.query.count() + Merma.query.count(), 0)

    def test_session_scope_never_changes_assignment_and_revocation_applies(self):
        self.create(puede_cambiar_sede='on', puede_cambiar_turno='on')
        client = self.client_for('12345678')
        page = client.get('/mermas').text
        self.assertNotIn('session-scope-form', page.split('<aside class="sidebar">', 1)[1].split('</aside>', 1)[0])
        self.assertIn('module-session-scope-form', page)
        self.assertIn('sidebar-privacy-link', page)
        response = client.post('/sesion/ubicacion', data={
            'csrf_token': 'token', 'id_sede': '2', 'id_turno': 'NOCHE', 'next': '/mermas?area=cocina',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/mermas?area=cocina')
        self.assertIn('window.CURRENT_SITE = 2;', client.get('/dashboard').text)
        response = client.post('/sesion/ubicacion', data={
            'csrf_token': 'token', 'id_sede': '2', 'id_turno': 'NOCHE', 'next': 'https://evil.example/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/dashboard')
        client.post('/sesion/ubicacion', data={'csrf_token': 'token', 'id_sede': '1', 'id_turno': 'NOCHE'})
        self.assertIn('window.CURRENT_SHIFT = "NOCHE";', client.get('/dashboard').text)
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            self.assertEqual((user.id_sede, user.id_turno), (1, 'MANANA'))
            user.puede_cambiar_sede = False
            user.puede_cambiar_turno = False
            db.session.commit()
        self.assertIn('window.CURRENT_SHIFT = "MANANA";', client.get('/dashboard').text)
        self.assertEqual(client.post('/sesion/ubicacion', data={'csrf_token': 'token', 'id_sede': '2', 'id_turno': 'NOCHE'}).status_code, 403)

    def test_replay_with_old_scope_is_rejected(self):
        self.create(puede_cambiar_sede='on', puede_cambiar_turno='on')
        client = self.client_for('12345678')
        response = client.post('/incidencias', data={'csrf_token': 'token'}, headers={'X-Operation-Site': '2', 'X-Operation-Shift': 'NOCHE'})
        self.assertEqual(response.status_code, 409)

    def test_profile_cannot_change_dni_or_desynchronize_names(self):
        self.create()
        client = self.client_for('12345678')
        client.post('/perfil', data={'csrf_token': 'token', 'nombres': 'Ana', 'apellidos': 'Soto', 'dni': '87654321', 'email': ''})
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            self.assertEqual((user.dni, user.nombres, user.apellidos, user.nombre_completo), ('12345678', 'Ana', 'Soto', 'Ana Soto'))

    def test_session_reassignment_invalidates_active_scope(self):
        self.create(puede_cambiar_sede='on', puede_cambiar_turno='on')
        client = self.client_for('12345678')
        client.post('/sesion/ubicacion', data={'csrf_token': 'token', 'id_sede': '2', 'id_turno': 'NOCHE'})
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            user.id_turno = 'NOCHE'
            db.session.commit()
        self.assertIn('window.CURRENT_SITE = 1;', client.get('/dashboard').text)
        with client.session_transaction() as session:
            self.assertNotIn('user_scope', session)

    def test_active_scope_survives_commit_and_profile_changes(self):
        from flask import session
        from flask_login import current_user
        self.create(puede_cambiar_sede='on', puede_cambiar_turno='on')
        with self.app.test_request_context('/'):
            session['_user_id'] = '12345678'
            session['user_scope'] = dict(user='12345678', site=2, shift='NOCHE', assignment=[1, 'MANANA', 3])
            self.assertEqual(current_user.id_sede, 2)
            current_user.email = 'ana@example.test'
            db.session.commit()
            self.assertEqual((current_user.id_sede, current_user.turno_nombre), (2, 'Noche'))
            self.assertTrue(current_user.can_view('mermas'))
            self.assertFalse(current_user.can_write('mermas'))
            stored = db.session.get(Usuario, '12345678')
            self.assertEqual((stored.id_sede, stored.id_turno, stored.email), (1, 'MANANA', 'ana@example.test'))

    def test_seed_normalizes_shift_without_changing_id(self):
        from app import _seed_catalogs
        with self.app.app_context():
            _seed_catalogs()
            _seed_catalogs()
            self.assertEqual(db.session.get(Turno, 'MANANA').nombre_turno, 'Mañana')
            self.assertEqual(Rol.query.filter_by(nombre_rol='cajera').count(), 1)

    def test_legacy_endpoint_cannot_bypass_validation_or_delete_history(self):
        response = self.client.post('/admin/ajustes', data={'csrf_token': 'token', 'tipo_form': 'delete_usuario', 'id_usuario': 'legacy-admin'})
        self.assertEqual(response.status_code, 422)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Usuario, 'legacy-admin'))

    def test_new_columns_migration_preserves_legacy_record(self):
        from app import _ensure_inventory_schema
        with self.app.app_context():
            for name in ['nombres', 'apellidos', 'subarea', 'puede_cambiar_turno_sede']:
                db.session.execute(text(f'ALTER TABLE usuarios DROP COLUMN {name}'))
            db.session.commit()
            _ensure_inventory_schema(self.app)
            _ensure_inventory_schema(self.app)
            user = db.session.get(Usuario, 'legacy-admin')
            self.assertEqual(user.username, 'admin')
            self.assertFalse(user.puede_cambiar_turno_sede)

    def test_interactive_user_form(self):
        self.create()
        page = self.client.get('/admin/usuarios').text
        result = subprocess.run(['node', 'tests/admin_users_dom_test.js'], input=page, text=True, encoding='utf-8', capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_split_flags_migrate_once_without_regranting_revoked_permission(self):
        from user_management import migrate_user_settings
        self.create()
        with self.app.app_context():
            user = db.session.get(Usuario, '12345678')
            user.puede_cambiar_turno_sede = True
            db.session.commit()
            migrate_user_settings()
            db.session.commit()
            self.assertTrue(user.puede_cambiar_sede)
            self.assertTrue(user.puede_cambiar_turno)
            self.assertFalse(user.puede_cambiar_turno_sede)
            user.puede_cambiar_sede = False
            db.session.commit()
            migrate_user_settings()
            db.session.commit()
            self.assertFalse(user.puede_cambiar_sede)
            self.assertTrue(user.puede_cambiar_turno)

    def test_three_shift_options_preserve_duplicate_historical_scopes(self):
        from user_management import migrate_user_settings, canonical_shifts
        from datetime import date
        self.create()
        with self.app.app_context():
            db.session.add(Turno(id_turno='old-morning', nombre_turno='Turno Mañana'))
            db.session.flush()
            user = db.session.get(Usuario, '12345678')
            user.id_turno = 'old-morning'
            db.session.add_all([
                ArqueoCaja(id_usuario=user.id_usuario, id_sede=1, id_turno=key, fecha=date(2026, 12, 16), monto_inicial=amount)
                for key, amount in [('MANANA', 100), ('old-morning', 200)]
            ])
            db.session.commit()
            for _ in range(2):
                migrate_user_settings()
                db.session.commit()
            self.assertEqual([t.nombre_turno for t in canonical_shifts()], ['Mañana', 'Noche', 'N/A'])
            self.assertEqual(user.id_turno, 'MANANA')
            self.assertEqual(db.session.get(Turno, 'old-morning').nombre_turno, 'Mañana')
            self.assertEqual(ArqueoCaja.query.count(), 2)
            self.assertEqual(sum(row.monto_inicial for row in ArqueoCaja.query.all()), 300)
        page = self.client.get('/admin/usuarios').text
        self.assertNotIn('value="old-morning"', page)
        self.assertNotIn('Turno Mañana', page)

    def test_independent_session_permissions_and_tampering(self):
        for site_allowed, shift_allowed in [(True, False), (False, True), (False, False), (True, True)]:
            with self.subTest(site=site_allowed, shift=shift_allowed):
                if site_allowed is True and shift_allowed is False:
                    self.create()
                with self.app.app_context():
                    user = db.session.get(Usuario, '12345678')
                    user.puede_cambiar_sede, user.puede_cambiar_turno = site_allowed, shift_allowed
                    db.session.commit()
                client = self.client_for('12345678')
                for target_site, target_shift, allowed in [
                    ('2', 'MANANA', site_allowed), ('1', 'NOCHE', shift_allowed),
                    ('2', 'NOCHE', site_allowed and shift_allowed),
                ]:
                    with client.session_transaction() as session:
                        session.pop('user_scope', None)
                    response = client.post('/sesion/ubicacion', data={'csrf_token': 'token', 'id_sede': target_site, 'id_turno': target_shift})
                    self.assertEqual(response.status_code, 302 if allowed else 403)
                with client.session_transaction() as session:
                    session.pop('user_scope', None)
                if site_allowed or shift_allowed:
                    # Disabled selectors are not submitted by the browser.
                    data = {'csrf_token': 'token'}
                    if site_allowed:
                        data['id_sede'] = '2'
                    if shift_allowed:
                        data['id_turno'] = 'NOCHE'
                    self.assertEqual(client.post('/sesion/ubicacion', data=data).status_code, 302)
                with self.app.app_context():
                    user = db.session.get(Usuario, '12345678')
                    self.assertEqual((user.id_sede, user.id_turno), (1, 'MANANA'))

    def test_revoking_only_one_permission_preserves_other_active_selection(self):
        self.create(puede_cambiar_sede='on', puede_cambiar_turno='on')
        client = self.client_for('12345678')
        client.post('/sesion/ubicacion', data={'csrf_token': 'token', 'id_sede': '2', 'id_turno': 'NOCHE'})
        with self.app.app_context():
            db.session.get(Usuario, '12345678').puede_cambiar_sede = False
            db.session.commit()
        page = client.get('/dashboard').text
        self.assertIn('window.CURRENT_SITE = 1;', page)
        self.assertIn('window.CURRENT_SHIFT = "NOCHE";', page)
        response = client.post('/incidencias', data={'csrf_token': 'token'}, headers={'X-Operation-Site': '2', 'X-Operation-Shift': 'NOCHE'})
        self.assertEqual(response.status_code, 409)


if __name__ == '__main__':
    unittest.main()
