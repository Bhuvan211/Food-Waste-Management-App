# Purpose: Define account, food, compost, nursery, settings, alert, and activity tables.
# Depends on: SQLModel and Python's datetime module.
# Called by: database.py, main.py, and worker.py.

from datetime import datetime, timezone

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


def current_time() -> datetime:
    # Return an aware UTC value for consistent database timestamps.
    # Inputs: none. Return: current UTC datetime. Errors: none.
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    # Store a database-generated account ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the unique normalized sign-in email.
    email: str = Field(index=True, unique=True, max_length=254)
    # Store only a salted PBKDF2 password hash.
    password_hash: str
    # Store one of admin, general, kitchen, assessor, operator, recipient, or nursery.
    role: str = Field(default="general", index=True)
    # Store the user's human-readable display name.
    display_name: str = Field(default="New user", max_length=60)
    # Store when the account was created in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store whether login is permitted for this account.
    is_active: bool = True
    # Store whether login must be followed by a password change.
    must_change_password: bool = False
    # Store when the current password was last changed.
    password_changed_at: datetime = Field(default_factory=current_time)
    # Link a recipient account to its organisation when one is selected.
    organisation_id: int | None = Field(default=None, foreign_key="recipientorganisation.id")
    # Link a nursery account to its own nursery when one is selected.
    nursery_id: int | None = Field(default=None, foreign_key="nursery.id")


class RecipientOrganisation(SQLModel, table=True):
    # Store a database-generated recipient-organisation ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the organisation name shown on donation offers.
    name: str = Field(index=True, max_length=120)
    # Store whether the organisation's FSSAI registration was verified.
    fssai_registered: bool = False
    # Store a contact detail supplied by the organisation, up to 200 characters.
    contact: str = Field(default="", max_length=200)


class FoodRecord(SQLModel, table=True):
    # Store a database-generated food-record ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store when the kitchen recorded this item, in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store the email of the person who created this editable record.
    created_by: str = Field(index=True)
    # Store fresh, stale, or organic.
    kind: str = Field(index=True)
    # Store the food or waste item name.
    item: str = Field(max_length=120)
    # Store the recorded amount in kilograms.
    quantity: float
    # Store optional notes from the kitchen or assessor.
    notes: str = ""
    # Store the donation, assessment, or compost workflow state.
    status: str = Field(default="recorded", index=True)
    # Store an optional compost batch code for traceability.
    batch_code: str | None = Field(default=None, index=True)
    # Store the recipient organisation selected for a fresh-food offer.
    organisation_id: int | None = Field(default=None, foreign_key="recipientorganisation.id")
    # Record the kitchen safety confirmation for a donation.
    kitchen_confirmed: bool = False
    # Record the recipient safety confirmation for a donation.
    recipient_confirmed: bool = False
    # Record whether the recipient confirmed collection after both safety checks.
    pickup_confirmed: bool = False


class Batch(SQLModel, table=True):
    # Store a database-generated compost-batch ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the unique code printed on this compost batch.
    code: str = Field(unique=True, index=True, max_length=40)
    # Store active, lab_passed, or released.
    status: str = Field(default="active", index=True)
    # Store the email of the person who created this editable batch.
    created_by: str = Field(index=True)


class LabResult(SQLModel, table=True):
    # Store a database-generated laboratory-result ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the batch code tested by the laboratory.
    batch_code: str = Field(index=True)
    # Store the measured moisture percentage.
    moisture: float
    # Store the measured carbon-to-nitrogen ratio.
    c_n_ratio: float
    # Store the measured pH value.
    ph: float
    # Store the measured electrical conductivity value.
    ec: float
    # Store whether all configured prototype limits passed.
    passed: bool
    # Store when the laboratory result was recorded in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store the email of the person who created this editable result.
    created_by: str = Field(index=True)


class SensorReading(SQLModel, table=True):
    # Index batch and timestamp together for recent sensor-series queries.
    __table_args__ = (Index("ix_sensorreading_batch_recorded_at", "batch_code", "recorded_at"),)
    # Store a database-generated sensor-reading ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store which compost batch the sensor measures.
    batch_code: str = Field(index=True)
    # Store measured temperature in degrees Celsius.
    temperature: float
    # Store measured moisture as a percentage.
    moisture: float
    # Store when the reading arrived in UTC.
    recorded_at: datetime = Field(default_factory=current_time, index=True)


class Nursery(SQLModel, table=True):
    # Store a database-generated nursery ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the nursery name.
    name: str = Field(max_length=120)
    # Store the nursery location.
    location: str = Field(max_length=200)
    # Store the email of the person who created this editable nursery.
    created_by: str = Field(index=True)


class Farm(SQLModel, table=True):
    # Store a database-generated farm ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the farm name.
    name: str = Field(max_length=120)
    # Store the farm location.
    location: str = Field(max_length=200)
    # Link this farm to its parent nursery.
    nursery_id: int = Field(foreign_key="nursery.id", index=True)
    # Store the email of the person who created this editable farm.
    created_by: str = Field(index=True)


class CompostRequest(SQLModel, table=True):
    # Store a database-generated nursery compost-request ID.
    id: int | None = Field(default=None, primary_key=True)
    # Link the request to the nursery making it.
    nursery_id: int = Field(foreign_key="nursery.id", index=True)
    # Store an optional batch code after an operator allocates compost.
    batch_code: str | None = Field(default=None, index=True)
    # Store requested, allocated, or delivered as the nursery workflow state.
    status: str = Field(default="requested", index=True)
    # Store the email of the nursery account that created this request.
    created_by: str = Field(index=True)
    # Store when the request was created in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)


class Settings(SQLModel, table=True):
    # Store a database-generated setting row ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store the unique setting key, such as temperature_low.
    key: str = Field(index=True, unique=True)
    # Store the setting value as text for simple form handling.
    value: str


class Alert(SQLModel, table=True):
    # Store a database-generated alert ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store when an alert was raised in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store the related sensor batch when one is known.
    batch_code: str | None = Field(default=None, index=True)
    # Store a concise alert description without credentials.
    detail: str
    # Store when an operator acknowledged this alert, if applicable.
    acknowledged_at: datetime | None = None


class Activity(SQLModel, table=True):
    # Store a database-generated activity-row ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store when the worker handled the event in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store the email or device name associated with the change.
    username: str = Field(index=True)
    # Store a short action name for the event.
    action: str = Field(index=True)
    # Store a short human-readable description without passwords or hashes.
    detail: str


class PrivacyReport(SQLModel, table=True):
    # Store a database-generated privacy or security report ID.
    id: int | None = Field(default=None, primary_key=True)
    # Store when the report was submitted in UTC.
    created_at: datetime = Field(default_factory=current_time, index=True)
    # Store the submitting account email for administrator follow-up.
    username: str = Field(index=True, max_length=254)
    # Store one of the categories offered by the report form.
    category: str = Field(max_length=40)
    # Store the user's report without collecting separate contact or credential fields.
    details: str = Field(max_length=3000)
