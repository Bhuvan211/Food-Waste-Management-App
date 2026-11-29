# Purpose: Configure PostgreSQL tables and insert example data into an empty database.
# Depends on: SQLModel, app models, and the local password-hashing helper.
# Called by: main.py during FastAPI startup.

import logging
import os

from sqlmodel import Session, SQLModel, create_engine, select

from models import Activity, Alert, Batch, CompostRequest, Farm, FoodRecord, LabResult, Nursery, RecipientOrganisation, SensorReading, Settings, User
from security import clean_email, hash_password, valid_email, valid_password

logger = logging.getLogger("uvicorn.error")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://food:food@localhost:5432/food")
# SQLAlchemy uses psycopg 3 when the driver name is included in the PostgreSQL URL.
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
# Keep a connection open through short network interruptions to PostgreSQL.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)


DEFAULT_SETTINGS = {
    "temperature_low": "10", "temperature_high": "65",
    "moisture_low": "30", "moisture_high": "60", "offline_interval_minutes": "10",
}


def ensure_settings(session: Session) -> None:
    # Add missing sensor defaults without overwriting existing administrator settings.
    # Input: an open database session. Return: None. Errors: database errors are raised.
    for key, value in DEFAULT_SETTINGS.items():
        if session.exec(select(Settings).where(Settings.key == key)).first() is None:
            session.add(Settings(key=key, value=value))
    if session.exec(select(RecipientOrganisation.id).limit(1)).first() is None:
        session.add(RecipientOrganisation(name="Campus Community Pantry", fssai_registered=True, contact="Campus food recovery team"))
    session.commit()


def create_environment_admin(session: Session) -> None:
    # Synchronize the sole configured administrator and demote all other admin-role accounts.
    # Input: an open database session. Return: None. Errors: invalid configuration raises ValueError.
    email = clean_email(os.getenv("ADMIN_EMAIL", ""))
    password = os.getenv("ADMIN_PASSWORD", "")
    if not email and not password:
        for existing_admin in session.exec(select(User).where(User.role == "admin")).all():
            existing_admin.role = "general"
            session.add(existing_admin)
        session.commit()
        logger.warning("No ADMIN_EMAIL configured; existing administrator roles were removed.")
        return
    if not valid_email(email) or not valid_password(password):
        raise ValueError("ADMIN_EMAIL must be valid and ADMIN_PASSWORD must have at least eight characters.")
    account = session.exec(select(User).where(User.email == email)).first()
    if account is None:
        account = User(email=email, password_hash=hash_password(password), role="admin", display_name="Administrator")
    else:
        account.password_hash = hash_password(password)
        account.role = "admin"
        account.is_active = True
        account.must_change_password = False
    for existing_admin in session.exec(select(User).where(User.role == "admin")).all():
        if existing_admin.email != email:
            existing_admin.role = "general"
            existing_admin.is_active = True
            session.add(existing_admin)
    session.add(account)
    session.commit()
    logger.info("Environment administrator account synchronized.")


def seed_demo_data(session: Session) -> None:
    # Seed sample roles and operational rows only when enabled and no users existed.
    # Input: an open database session. Return: None. Errors: database errors are raised.
    if os.getenv("SEED_DEMO", "false").strip().lower() != "true":
        return
    if session.exec(select(User).where(User.role != "admin").limit(1)).first() is not None:
        return
    password_hash = hash_password("demo-pass-123")
    organisation = session.exec(select(RecipientOrganisation).where(RecipientOrganisation.fssai_registered.is_(True)).order_by(RecipientOrganisation.id)).first()
    if organisation is not None:
        session.add(RecipientOrganisation(name="Demo Food Recovery NGO", fssai_registered=True, contact="demo contact"))
    session.add_all([
        User(email="kitchen@demo.local", password_hash=password_hash, role="kitchen", display_name="Kitchen Staff"),
        User(email="assessor@demo.local", password_hash=password_hash, role="assessor", display_name="Food Assessor"),
        User(email="operator@demo.local", password_hash=password_hash, role="operator", display_name="Compost Operator"),
        User(email="recipient@demo.local", password_hash=password_hash, role="recipient", display_name="Recipient", organisation_id=organisation.id if organisation else None),
    ])
    session.flush()
    session.add_all([
        FoodRecord(created_by="kitchen@demo.local", kind="fresh", item="Vegetable curry", quantity=2, status="awaiting_donation", organisation_id=organisation.id if organisation else None),
        FoodRecord(created_by="kitchen@demo.local", kind="fresh", item="Steamed rice", quantity=3, status="awaiting_donation", organisation_id=organisation.id if organisation else None),
        FoodRecord(created_by="kitchen@demo.local", kind="stale", item="Day-old bread", quantity=1, status="pending_assessment"),
        FoodRecord(created_by="kitchen@demo.local", kind="stale", item="Unsold rolls", quantity=2, status="pending_assessment"),
        FoodRecord(created_by="kitchen@demo.local", kind="organic", item="Vegetable trimmings", quantity=4, status="unassigned"),
        FoodRecord(created_by="kitchen@demo.local", kind="organic", item="Fruit peels", quantity=3, status="unassigned"),
    ])
    nursery = Nursery(name="Campus Nursery", location="North campus", created_by="operator@demo.local")
    second_nursery = Nursery(name="Teaching Nursery", location="South campus", created_by="operator@demo.local")
    session.add_all([nursery, second_nursery])
    session.flush()
    session.add_all([
        Farm(name="Teaching Farm", location="North campus", nursery_id=nursery.id, created_by="operator@demo.local"),
        Farm(name="Research Farm", location="North campus", nursery_id=nursery.id, created_by="operator@demo.local"),
        Farm(name="South Trial Farm", location="South campus", nursery_id=second_nursery.id, created_by="operator@demo.local"),
        Farm(name="Learning Farm", location="South campus", nursery_id=second_nursery.id, created_by="operator@demo.local"),
    ])
    session.add(Batch(code="COMPOST-001", status="active", created_by="operator@demo.local"))
    session.add(LabResult(batch_code="COMPOST-001", moisture=20, c_n_ratio=15, ph=7, ec=4, passed=True, created_by="operator@demo.local"))
    session.add_all([
        SensorReading(batch_code="COMPOST-001", temperature=42, moisture=45),
        SensorReading(batch_code="COMPOST-001", temperature=48, moisture=50),
        SensorReading(batch_code="COMPOST-001", temperature=51, moisture=52),
    ])
    session.commit()
    logger.info("Demo users and sample operational data created.")


def create_tables_and_seed() -> None:
    # Create missing tables, configure environment admin/defaults, and optionally seed demo data.
    # Inputs: none. Return: None. Errors: database and invalid environment errors are raised.
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        create_environment_admin(session)
        ensure_settings(session)
        seed_demo_data(session)
    logger.info("Database tables and default settings are ready.")
