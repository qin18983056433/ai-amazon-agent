"""
Create or reset an admin user (bcrypt password).

Usage (from apps/api):
  .\.venv\Scripts\python.exe scripts\create_admin.py --username admin --password your_secret
"""

import argparse
import sys
from pathlib import Path

# apps/api on path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.session import SessionLocal, engine, init_db
from app.models.user import User


def upsert_user(db: Session, username: str, password: str) -> None:
    init_db()
    user = db.query(User).filter(User.username == username).first()
    pwd = hash_password(password)
    if user is None:
        db.add(User(username=username, password_hash=pwd, is_active=True, is_superuser=True))
    else:
        user.password_hash = pwd
        user.is_active = True
        user.is_superuser = True
    db.commit()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--username", required=True)
    p.add_argument("--password", required=True)
    args = p.parse_args()
    db = SessionLocal()
    try:
        upsert_user(db, args.username, args.password)
        print(f"OK: user {args.username!r} ready.")
    finally:
        db.close()
    engine.dispose()


if __name__ == "__main__":
    main()
