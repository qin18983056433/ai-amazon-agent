from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import require_module_access
from app.api.v1.router import api_router
from app.core.modules import MODULE_KEYS, normalize_module_permissions, serialize_module_permissions, user_module_permissions
from app.db.base import Base
from app.db.session import ensure_user_columns
from app.models.email_verification import EmailVerificationCode  # noqa: F401
from app.models.user import User  # noqa: F401
from app.services.email_auth import normalize_email, send_verification_code, verify_email_code


class AuthAndPermissionTests(unittest.TestCase):
    def test_public_registration_route_is_removed(self):
        # Included routers may be lazy wrappers in newer FastAPI versions.
        # Verify the published paths without depending on private route objects.
        app = FastAPI()
        app.include_router(api_router)
        paths = set(app.openapi()['paths'])
        self.assertNotIn('/auth/register', paths)
        self.assertIn('/auth/email-login', paths)

    def test_legacy_user_keeps_all_module_permissions(self):
        permissions = user_module_permissions(SimpleNamespace(is_superuser=False, module_permissions_json=None))
        self.assertEqual(set(permissions), set(MODULE_KEYS))
        self.assertTrue(all(permissions.values()))

    def test_saved_module_permissions_are_normalized_to_known_keys(self):
        serialized = serialize_module_permissions({'visual': False, 'unknown': True})
        permissions = normalize_module_permissions(serialized)
        self.assertFalse(permissions['visual'])
        self.assertNotIn('unknown', permissions)
        self.assertTrue(permissions['reports'])

    def test_module_dependency_denies_regular_user_and_allows_admin(self):
        dependency = require_module_access('visual')
        with self.assertRaises(HTTPException) as denied:
            dependency(SimpleNamespace(is_superuser=False, module_permissions_json='{"visual":false}'))
        self.assertEqual(denied.exception.status_code, 403)
        admin = SimpleNamespace(is_superuser=True, module_permissions_json=None)
        self.assertIs(dependency(admin), admin)

    def test_email_normalization_and_one_time_verification(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        db = Session()
        try:
            with patch('app.services.email_auth._send_message') as send_message, patch(
                'app.services.email_auth.secrets.randbelow', return_value=123456
            ):
                email = normalize_email(' Employee@Example.com ')
                send_verification_code(db, email, 'login')
            send_message.assert_called_once_with('employee@example.com', 'login', '123456')
            verify_email_code(db, email, 'login', '123456')
            db.commit()
            with self.assertRaisesRegex(ValueError, '不存在或已使用'):
                verify_email_code(db, email, 'login', '123456')
        finally:
            db.close()

    def test_invalid_email_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '有效的邮箱'):
            normalize_email('not-an-email')

    def test_legacy_user_table_receives_new_access_columns_and_report_mapping(self):
        engine = create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.execute(text(
                'CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64) NOT NULL, '
                'password_hash VARCHAR(255) NOT NULL, is_active BOOLEAN NOT NULL, created_at DATETIME)'
            ))
            connection.execute(text(
                "INSERT INTO users (id, username, password_hash, is_active) VALUES (1, 'wyx', 'hash', 1)"
            ))
        with patch('app.db.session.engine', engine), patch('app.db.session.settings.database_url', 'sqlite:///:memory:'):
            ensure_user_columns()
        columns = {column['name'] for column in inspect(engine).get_columns('users')}
        self.assertTrue({'email', 'module_permissions_json', 'gpt_image_2_monthly_limit', 'report_person_name'} <= columns)
        with engine.connect() as connection:
            person = connection.execute(text('SELECT report_person_name FROM users WHERE id=1')).scalar_one()
        self.assertEqual(person, '王玉轩')


if __name__ == '__main__':
    unittest.main()
