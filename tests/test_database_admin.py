# Purpose: Check that startup leaves only the configured admin account with admin access.
# Depends on: SQLModel's in-memory SQLite engine and backend database helpers.
# Called by: python -m unittest discover -s tests -v.

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlmodel import Session, SQLModel, create_engine, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from database import create_environment_admin
from models import FoodRecord, User


class AdminProvisioningTests(unittest.TestCase):
    def test_configured_admin_replaces_other_admin_accounts(self):
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                session.add_all([
                    User(email="owner@example.test", password_hash="old-hash", role="admin"),
                    User(email="former-admin@example.test", password_hash="old-hash", role="admin"),
                    User(email="kitchen@example.test", password_hash="old-hash", role="kitchen"),
                ])
                session.flush()
                session.add(FoodRecord(
                    created_by="former-admin@example.test",
                    kind="organic",
                    item="Historical waste",
                    quantity=1,
                    status="unassigned",
                ))
                session.commit()

                with patch.dict(os.environ, {
                    "ADMIN_EMAIL": "owner@example.test",
                    "ADMIN_PASSWORD": "replacement-test-password",
                }):
                    create_environment_admin(session)

                self.assertEqual(
                    session.exec(select(User.email).where(User.role == "admin")).all(),
                    ["owner@example.test"],
                )
                self.assertIsNone(session.exec(
                    select(User).where(User.email == "former-admin@example.test")
                ).first())
                self.assertIsNotNone(session.exec(
                    select(User).where(User.email == "kitchen@example.test")
                ).first())
                self.assertEqual(session.exec(select(FoodRecord)).one().created_by, "former-admin@example.test")
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
