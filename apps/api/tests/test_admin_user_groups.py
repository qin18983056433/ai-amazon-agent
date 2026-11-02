from __future__ import annotations

import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_admin, require_module_access
from app.api.v1.endpoints.admin_user_groups import (
    create_user_group,
    replace_group_members,
    replace_group_permissions,
)
from app.core.security import hash_password
from app.db.base import Base
from app.models.user import User
from app.models.user_group import UserGroupMember, UserGroupPermission
from app.schemas.admin_user_groups import (
    AdminUserGroupCreate,
    AdminUserGroupMembersUpdate,
    AdminUserGroupPermissionsUpdate,
)
from app.services.permissions import FEATURE_PERMISSION_CODES, get_effective_module_permissions


class AdminUserGroupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.db: Session = self.session_factory()
        self.admin = User(
            username="admin",
            password_hash=hash_password("secret123"),
            is_active=True,
            is_superuser=True,
        )
        self.user = User(
            username="member",
            password_hash=hash_password("secret123"),
            is_active=True,
            is_superuser=False,
        )
        self.db.add_all([self.admin, self.user])
        self.db.commit()
        self.db.refresh(self.admin)
        self.db.refresh(self.user)

    def tearDown(self) -> None:
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_only_admin_dependency_accepts_superuser(self) -> None:
        self.assertIs(get_current_admin(self.admin), self.admin)
        with self.assertRaises(HTTPException) as raised:
            get_current_admin(self.user)
        self.assertEqual(raised.exception.status_code, 403)

    def test_group_members_and_permissions_apply_as_union(self) -> None:
        legacy_permissions, mode = get_effective_module_permissions(self.db, self.user)
        self.assertEqual(mode, "individual")
        self.assertEqual({key for key, allowed in legacy_permissions.items() if allowed}, set(FEATURE_PERMISSION_CODES))

        group_a = create_user_group(AdminUserGroupCreate(name="运营组"), self.admin, self.db)
        group_b = create_user_group(AdminUserGroupCreate(name="视觉组"), self.admin, self.db)
        replace_group_members(
            group_a.id,
            AdminUserGroupMembersUpdate(user_ids=[self.user.id]),
            self.admin,
            self.db,
        )
        replace_group_members(
            group_b.id,
            AdminUserGroupMembersUpdate(user_ids=[self.user.id]),
            self.admin,
            self.db,
        )
        replace_group_permissions(
            group_a.id,
            AdminUserGroupPermissionsUpdate(permission_codes=["listing_draft", "market_competitor"]),
            self.admin,
            self.db,
        )
        replace_group_permissions(
            group_b.id,
            AdminUserGroupPermissionsUpdate(permission_codes=["visual"]),
            self.admin,
            self.db,
        )

        permissions, mode = get_effective_module_permissions(self.db, self.user)
        self.assertEqual(mode, "group")
        self.assertEqual(
            {key for key, allowed in permissions.items() if allowed},
            {"listing_draft", "market_competitor", "visual"},
        )
        self.assertEqual(self.db.query(UserGroupMember).filter_by(user_id=self.user.id).count(), 2)
        self.assertEqual(self.db.query(UserGroupPermission).count(), 3)

    def test_empty_group_permissions_denies_feature_but_admin_bypasses(self) -> None:
        group = create_user_group(AdminUserGroupCreate(name="待配置组"), self.admin, self.db)
        replace_group_members(
            group.id,
            AdminUserGroupMembersUpdate(user_ids=[self.user.id]),
            self.admin,
            self.db,
        )

        dependency = require_module_access("listing_draft")
        with self.assertRaises(HTTPException) as raised:
            dependency(current=self.user, db=self.db)
        self.assertEqual(raised.exception.status_code, 403)
        self.assertIs(dependency(current=self.admin, db=self.db), self.admin)

        replace_group_members(
            group.id,
            AdminUserGroupMembersUpdate(user_ids=[]),
            self.admin,
            self.db,
        )
        self.db.refresh(self.user)
        permissions, mode = get_effective_module_permissions(self.db, self.user)
        self.assertTrue(self.user.permissions_managed)
        self.assertEqual(mode, "group")
        self.assertFalse(any(permissions.values()))
        with self.assertRaises(HTTPException):
            dependency(current=self.user, db=self.db)

    def test_unknown_permission_and_inactive_member_are_rejected(self) -> None:
        group = create_user_group(AdminUserGroupCreate(name="审核组"), self.admin, self.db)
        with self.assertRaises(HTTPException) as unknown:
            replace_group_permissions(
                group.id,
                AdminUserGroupPermissionsUpdate(permission_codes=["not_a_feature"]),
                self.admin,
                self.db,
            )
        self.assertEqual(unknown.exception.status_code, 422)

        self.user.is_active = False
        self.db.add(self.user)
        self.db.commit()
        with self.assertRaises(HTTPException) as inactive:
            replace_group_members(
                group.id,
                AdminUserGroupMembersUpdate(user_ids=[self.user.id]),
                self.admin,
                self.db,
            )
        self.assertEqual(inactive.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
