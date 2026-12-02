# Purpose: Serve the Food Waste Management pages and sensor API.
# Depends on: FastAPI, SQLModel, Jinja2, Redis event publishing, and backend helpers.
# Called by: Uvicorn in backend/Dockerfile; templates and static files live in ../frontend.

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import StringIO
from math import isfinite
from pathlib import Path
import csv
import hashlib
import hmac
import os
import secrets

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field as PydanticField
from sqlmodel import Session, func, select
from starlette.middleware.sessions import SessionMiddleware
from starlette.templating import Jinja2Templates

from database import create_tables_and_seed, engine
from events import publish_event
from models import Activity, Alert, Batch, CompostRequest, Farm, FoodRecord, LabResult, Nursery, PrivacyReport, RecipientOrganisation, SensorReading, Settings, User, current_time
from rules import (
    compost_waste_allowed,
    donation_confirmed,
    lab_result_passes,
    release_allowed,
    release_role_allowed,
    sensor_warning,
    stale_status_allowed,
)
from security import PRIVACY_REPORT_CATEGORIES, allowed_working_roles, can_do, check_password, clean_email, hash_password, profile_image_extension, valid_display_name, valid_email, valid_password, valid_privacy_report

# Resolve templates and static assets relative to the frontend folder next to backend.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"
PROFILE_PHOTO_DIR = Path(__file__).resolve().parent / "uploads" / "profiles"
TEMPLATES = Jinja2Templates(directory=str(TEMPLATES_DIR))
ROLES = {"admin", "general", "kitchen", "assessor", "operator", "recipient", "nursery"}
ROUTE_PERMISSIONS = {
    "dashboard": "view_dashboard", "record_page": "record_waste", "record_food": "record_waste",
    "batches_page": "view_dashboard", "create_batch": "create_batch", "add_waste_to_batch": "add_waste_to_batch",
    "save_lab_result": "record_lab_result", "release_batch": "release_batch",
    "sensors_page": "view_sensors", "manual_sensor_reading": "view_sensors",
    "sensor_series": "view_sensors", "activity_page": "view_activity",
    "stale_page": "view_stale", "users_page": "manage_users", "settings_page": "manage_settings",
    "activity_csv": "manage_users", "profile_page": "view_dashboard", "choose_role": "view_dashboard",
    "change_password": "view_dashboard", "add_user": "manage_users", "change_user_role": "manage_users",
    "set_user_active": "manage_users", "reset_user_password": "manage_users", "save_settings": "manage_settings",
    "privacy_page": "view_dashboard", "submit_privacy_report": "view_dashboard",
    "edit_food_record": "edit_own_record", "delete_food_record": "edit_own_record",
    "edit_batch": "edit_own_record", "delete_batch": "edit_own_record",
    "edit_lab_result": "edit_own_record", "delete_lab_result": "edit_own_record",
    "batch_trace_csv": "view_dashboard", "nurseries_page": "view_dashboard", "add_organisation": "manage_users",
    "add_nursery": "create_batch", "add_farm": "create_batch", "edit_nursery": "edit_own_record",
    "delete_nursery": "edit_own_record", "edit_farm": "edit_own_record", "delete_farm": "edit_own_record",
    "request_compost": "request_compost", "allocate_compost": "confirm_delivery", "confirm_delivery": "confirm_delivery",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create tables and seed example rows before accepting web requests.
    # Input: the FastAPI application. Return: a lifespan context for startup and shutdown.
    # Errors: database schema and seed errors are raised so a broken backend fails visibly.
    create_tables_and_seed()
    yield


app = FastAPI(title="Food Waste Management", lifespan=lifespan)
# Require the session signing key to be provided through the container environment.
session_secret = os.getenv("SESSION_SECRET", "")
if not session_secret:
    raise RuntimeError("SESSION_SECRET must be set in the environment.")
# Serve Bootstrap, HTMX, Chart.js, the manifest, and offline shell from this app.
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SensorBody(BaseModel):
    # Validate that the batch identifier is present in simulator/API submissions.
    batch_code: str = PydanticField(min_length=2, max_length=40)
    # Carry the sensor's temperature in degrees Celsius.
    temperature_c: float
    # Carry the sensor's moisture measurement as a percentage.
    moisture_pct: float
    # Preserve the device's timezone-aware measurement time, defaulting to current UTC.
    timestamp: datetime = PydanticField(default_factory=current_time)


def get_session():
    # Provide one short-lived SQLModel session to a request.
    # Input: none. Return: a session while the dependent request is active.
    # Errors: database session errors are raised to FastAPI.
    with Session(engine) as session:
        yield session


def page(request: Request, name: str, **context):
    # Render a Jinja page with signed-in user details, permitted links, and one-time feedback.
    # Inputs: request, template name, and page values. Return: an HTML response. Errors: template errors are raised.
    user = getattr(request.state, "user", None)
    context.update({
        "user": user,
        "username": user.email if user else None,
        "email": user.email if user else None,
        "display_name": user.display_name if user else None,
        "role": user.role if user else None,
        "nav_links": visible_links(user),
        "can_view_activity": can_do(user, "view_activity"),
        "demo_mode": os.getenv("SEED_DEMO", "false").strip().lower() == "true",
        "message": request.session.pop("message", None),
        "message_type": request.session.pop("message_type", "info"),
    })
    return TEMPLATES.TemplateResponse(request=request, name=name, context=context)


def set_message(request: Request, text: str, message_type: str = "info") -> None:
    # Store a short message that the next page render will display once.
    # Inputs: request, message text, and Bootstrap alert style. Return: None.
    # Errors: none for valid Starlette request sessions.
    request.session["message"] = text
    request.session["message_type"] = message_type


def role_or_redirect(request: Request, allowed_roles: set[str]):
    # Enforce the route permission and role, returning 403 rather than hiding a denied URL.
    # Inputs: request and accepted role values. Return: the role or login redirect. Errors: raises HTTPException for access denial.
    user = getattr(request.state, "user", None)
    if user is None:
        set_message(request, "Please sign in first.", "warning")
        return RedirectResponse("/login", status_code=303)
    route = request.scope.get("route")
    permission = ROUTE_PERMISSIONS.get(getattr(route, "name", ""))
    if permission and not can_do(user, permission):
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")
    if user.role not in allowed_roles:
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")
    return user.role


def visible_links(user: User | None) -> list[dict[str, str]]:
    # Build only navigation links that the current role can open.
    # Input: user row or None. Return: label/path dictionaries. Errors: none.
    links = []
    if user is None:
        return links
    candidates = [
        ("Dashboard", "/", "view_dashboard"), ("Record waste", "/record", "record_waste"),
        ("Donations", "/donations", "offer_donation"), ("Stale food", "/stale", "view_stale"),
        ("Batches", "/batches", "create_batch"), ("Nurseries", "/nurseries", "request_compost"),
        ("Sensors", "/sensors", "view_sensors"), ("Activity", "/activity", "view_activity"),
        ("Privacy & security", "/privacy", "view_dashboard"),
        ("Users", "/users", "manage_users"), ("Settings", "/settings", "manage_settings"),
    ]
    for label, path, permission in candidates:
        allowed = can_do(user, permission)
        if path == "/donations" and can_do(user, "confirm_recipient_safety"):
            allowed = True
        if path == "/batches" and can_do(user, "request_compost"):
            allowed = True
        if path == "/nurseries" and can_do(user, "create_batch"):
            allowed = True
        if allowed:
            links.append({"label": label, "path": path})
    return links


def request_permission(user: User, permission: str) -> None:
    # Raise the standard authorization response when a route action is not permitted.
    # Inputs: loaded user and permission name. Return: None. Errors: HTTP 403 when denied.
    if not can_do(user, permission):
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")


async def account_middleware(request: Request, call_next):
    # Require signup on a fresh database and enforce inactive/general/forced-password account limits.
    # Inputs: browser request and next ASGI handler. Return: response or redirect. Errors: database errors propagate.
    path = request.url.path
    if path.startswith("/static/") or path in {"/sw.js", "/api/sensor/readings"}:
        return await call_next(request)
    with Session(engine) as session:
        has_users = session.exec(select(User.id).limit(1)).first() is not None
        if not has_users and path not in {"/signup", "/login"}:
            return RedirectResponse("/signup", status_code=303)
        email = request.session.get("email")
        user = session.exec(select(User).where(User.email == email)).first() if email else None
        if email and (user is None or not user.is_active):
            request.session.clear()
            user = None
        if user is not None:
            request.state.user = user
            request.session["role"] = user.role
            if user.must_change_password and path not in {"/profile/change-password", "/reset-password", "/logout", "/sw.js"}:
                return RedirectResponse("/profile/change-password", status_code=303)
            if user.role == "general" and path not in {"/", "/choose-role", "/reset-password", "/logout", "/privacy"} and not path.startswith("/profile"):
                return RedirectResponse("/choose-role", status_code=303)
    return await call_next(request)


app.middleware("http")(account_middleware)
# Add sessions last so Starlette wraps account_middleware before requests reach it.
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret,
    same_site="lax",
    https_only=False,
)


def publish_change(username: str, action: str, detail: str) -> None:
    # Send one committed change to Redis so the worker writes the matching Activity row.
    # Inputs: actor email, action, and safe detail. Return: None. Errors: Redis errors are raised.
    publish_event(username, action, detail)


def setting_numbers(session: Session) -> dict[str, float]:
    # Read persisted sensor thresholds and fall back to documented defaults.
    # Input: database session. Return: numeric thresholds. Errors: invalid stored settings raise ValueError.
    values = {row.key: float(row.value) for row in session.exec(select(Settings)).all()}
    return {
        "temperature_low": values.get("temperature_low", 10),
        "temperature_high": values.get("temperature_high", 65),
        "moisture_low": values.get("moisture_low", 30),
        "moisture_high": values.get("moisture_high", 60),
        "offline_interval_minutes": values.get("offline_interval_minutes", 10),
    }


def record_sensor_reading(
    session: Session, batch_code: str, temperature: float, moisture: float, username: str,
    recorded_at: datetime | None = None,
) -> str | None:
    # Save a validated reading, create a threshold alert if needed, and publish its event.
    # Inputs: database session, batch, measurements, actor email, and optional reading time. Return: warning or None. Errors: ValueError or database/Redis errors.
    if not isfinite(temperature) or not isfinite(moisture):
        raise ValueError("Enter finite sensor values.")
    batch_code = batch_code.strip().upper()
    if not batch_code:
        raise ValueError("Enter a batch code.")
    batch = session.exec(select(Batch).where(Batch.code == batch_code)).first()
    if batch is None:
        raise ValueError("Batch was not found.")
    thresholds = setting_numbers(session)
    if recorded_at is not None and recorded_at.tzinfo is None:
        raise ValueError("Sensor timestamp must include a timezone.")
    reading_time = recorded_at.astimezone(timezone.utc) if recorded_at is not None else current_time()
    if reading_time > current_time() + timedelta(minutes=5):
        raise ValueError("Sensor timestamp cannot be more than five minutes in the future.")
    warning = sensor_warning(
        temperature, moisture, thresholds["temperature_low"], thresholds["temperature_high"],
        thresholds["moisture_low"], thresholds["moisture_high"],
    )
    reading = SensorReading(batch_code=batch_code, temperature=temperature, moisture=moisture, recorded_at=reading_time)
    open_offline_alert = session.exec(select(Alert).where(Alert.batch_code == batch_code, Alert.detail == "Sensor offline", Alert.acknowledged_at.is_(None))).first()
    session.add(reading)
    if warning:
        session.add(Alert(batch_code=batch_code, detail=warning))
    if open_offline_alert is not None:
        open_offline_alert.acknowledged_at = current_time()
        session.add(open_offline_alert)
    session.commit()
    publish_change(username, "Recorded sensor reading", f"{batch_code}: {temperature} C, {moisture}%")
    if warning:
        publish_change(username, "ThresholdExceeded", f"{batch_code}: {warning}")
    if open_offline_alert is not None:
        publish_change(username, "SensorRestored", f"{batch_code}: sensor readings resumed.")
    return warning


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session = Depends(get_session)):
    # Show email sign-in, or redirect to signup when this database has no users.
    # Input: request and database session. Return: form or redirect. Errors: template/database errors propagate.
    if session.exec(select(User.id).limit(1)).first() is None:
        return RedirectResponse("/signup", status_code=303)
    if getattr(request.state, "user", None) is not None:
        return RedirectResponse("/", status_code=303)
    return page(request, "login.html")


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    email: str = Form(min_length=1, max_length=254),
    password: str = Form(min_length=1, max_length=256),
    session: Session = Depends(get_session),
):
    # Check email, account activity, and the PBKDF2 hash with one non-revealing error response.
    # Inputs: submitted email/password and database session. Return: redirect or rendered form. Errors: database failures propagate.
    cleaned_email = clean_email(email)
    user = session.exec(select(User).where(User.email == cleaned_email)).first()
    if user is None or not user.is_active or not check_password(password, user.password_hash):
        set_message(request, "Email or password is not correct.", "danger")
        return page(request, "login.html")
    request.session.clear()
    request.session["email"] = user.email
    request.session["role"] = user.role
    if user.must_change_password:
        return RedirectResponse("/profile/change-password", status_code=303)
    if user.role == "general":
        return RedirectResponse("/choose-role", status_code=303)
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(request: Request):
    # End the current signed-in session.
    # Input: the browser request. Return: redirect to login or a not-allowed redirect.
    # Errors: none for a valid browser session.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    request.session.clear()
    set_message(request, "You are signed out.", "success")
    return RedirectResponse("/login", status_code=303)


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    # Show this week's record counts and active compost batches.
    # Inputs: browser request and database session. Return: dashboard or sign-in redirect.
    # Errors: database and template errors are raised to FastAPI.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    today = current_time()
    week_start = today - timedelta(days=7)
    counts = {}
    for kind in ("fresh", "stale", "organic"):
        counts[kind] = session.exec(
            select(func.count()).select_from(FoodRecord).where(
                FoodRecord.kind == kind, FoodRecord.created_at >= week_start
            )
        ).one()
    active_batches = session.exec(select(func.count()).select_from(Batch).where(Batch.status == "active")).one()
    activity_statement = select(Activity).order_by(Activity.created_at.desc(), Activity.id.desc())
    if role != "admin":
        activity_statement = activity_statement.where(Activity.username == request.session["email"])
    recent_activity = session.exec(activity_statement.limit(5)).all()
    admin_summary = None
    if role == "admin":
        admin_summary = {
            "users": {value: session.exec(select(func.count()).select_from(User).where(User.role == value)).one() for value in sorted(ROLES)},
            "records": {kind: session.exec(select(func.count()).select_from(FoodRecord).where(FoodRecord.kind == kind)).one() for kind in ("fresh", "stale", "organic")},
            "active_batches": active_batches,
            "open_alerts": session.exec(select(func.count()).select_from(Alert).where(Alert.acknowledged_at.is_(None))).one(),
            "activity": session.exec(select(Activity).order_by(Activity.created_at.desc(), Activity.id.desc()).limit(10)).all(),
        }
    return page(request, "dashboard.html", counts=counts, active_batches=active_batches, recent_activity=recent_activity, admin_summary=admin_summary)


@app.get("/record", response_class=HTMLResponse)
def record_page(request: Request, session: Session = Depends(get_session)):
    # Show the waste form and records the user may edit or delete.
    # Inputs: browser request and database session. Return: record page or access redirect. Errors: unauthorized roles receive 403.
    role = role_or_redirect(request, {"kitchen", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    statement = select(FoodRecord).order_by(FoodRecord.created_at.desc(), FoodRecord.id.desc())
    if role != "admin":
        statement = statement.where(FoodRecord.created_by == request.session["email"])
    records = session.exec(statement.limit(100)).all()
    editable_ids = {row.id for row in records if role == "admin" or row.created_by == request.session["email"]}
    organisations = session.exec(select(RecipientOrganisation).where(RecipientOrganisation.fssai_registered.is_(True)).order_by(RecipientOrganisation.name)).all()
    return page(request, "record.html", records=records, editable_ids=editable_ids, organisations=organisations)


@app.post("/record")
def record_food(
    request: Request,
    kind: str = Form(),
    item: str = Form(min_length=1, max_length=120),
    quantity: float = Form(gt=0),
    notes: str = Form(default="", max_length=500),
    organisation_id: int | None = Form(default=None),
    session: Session = Depends(get_session),
):
    # Validate and save one fresh, stale, or organic kitchen record.
    # Inputs: signed-in request, form fields, and database session. Return: redirect or access redirect.
    # Errors: invalid form values receive FastAPI validation responses; database errors are raised.
    role = role_or_redirect(request, {"kitchen", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    if kind not in {"fresh", "stale", "organic"} or not isfinite(quantity):
        set_message(request, "Choose a kind and enter a positive quantity.", "danger")
        return RedirectResponse("/record", status_code=303)
    if not item.strip():
        set_message(request, "Enter an item name.", "danger")
        return RedirectResponse("/record", status_code=303)
    request_permission(request.state.user, "record_waste")
    if kind == "fresh":
        status = "recorded"
    elif kind == "stale":
        status = "pending_assessment"
    else:
        status = "unassigned"
    if organisation_id is not None:
        organisation = session.get(RecipientOrganisation, organisation_id)
        if kind != "fresh" or organisation is None or not organisation.fssai_registered:
            set_message(request, "Choose a registered recipient organisation for fresh surplus.", "danger")
            return RedirectResponse("/record", status_code=303)
    record = FoodRecord(created_by=request.session["email"], kind=kind, item=item.strip(), quantity=quantity, notes=notes.strip(), status=status, organisation_id=organisation_id if kind == "fresh" else None)
    session.add(record)
    session.commit()
    publish_change(request.session["email"], "Recorded food", f"{kind}: {item.strip()}")
    set_message(request, "Food record saved.", "success")
    return RedirectResponse("/record", status_code=303)


@app.get("/donations", response_class=HTMLResponse)
def donations_page(request: Request, session: Session = Depends(get_session)):
    # List fresh surplus and stale-food records for the roles who handle them.
    # Inputs: browser request and database session. Return: donations page or access redirect.
    # Errors: database and template errors are raised to FastAPI.
    role = role_or_redirect(request, {"kitchen", "assessor", "recipient", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    if role == "recipient" and not can_do(request.state.user, "confirm_recipient_safety"):
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")
    statement = select(FoodRecord).where(FoodRecord.kind == "fresh")
    if role == "recipient" and request.state.user.organisation_id is None:
        records = []
    else:
        if role == "recipient":
            statement = statement.where(FoodRecord.organisation_id == request.state.user.organisation_id)
        records = session.exec(statement.order_by(FoodRecord.created_at.desc(), FoodRecord.id.desc())).all()
    return page(request, "donations.html", records=records)


@app.get("/stale", response_class=HTMLResponse)
def stale_page(request: Request, session: Session = Depends(get_session)):
    # Show stale items and their assessor decisions to assessors and administrators.
    # Inputs: browser request and database session. Return: stale-food page. Errors: database/template errors propagate.
    role = role_or_redirect(request, {"assessor", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    records = session.exec(select(FoodRecord).where(FoodRecord.kind == "stale").order_by(FoodRecord.created_at.desc(), FoodRecord.id.desc())).all()
    return page(request, "stale.html", records=records)


@app.post("/donations/{record_id}/decision", response_class=HTMLResponse)
def food_decision(
    request: Request,
    record_id: int,
    action: str = Form(),
    kitchen_checked: str | None = Form(default=None),
    recipient_checked: str | None = Form(default=None),
    notes: str = Form(default="", max_length=500),
    session: Session = Depends(get_session),
):
    # Apply a separately authorized food-safety confirmation, pickup, or stale-food decision.
    # Inputs: request, record, action, optional checks/notes, and session. Return: HTMX list or redirect. Errors: invalid permissions raise 403.
    role = role_or_redirect(request, {"kitchen", "assessor", "recipient", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    record = session.get(FoodRecord, record_id)
    message, message_type, changed = "Food record was not found.", "danger", False
    if record is not None and record.kind == "fresh":
        if action == "offer":
            request_permission(request.state.user, "offer_donation")
            organisation = session.get(RecipientOrganisation, record.organisation_id) if record.organisation_id is not None else None
            if record.status != "recorded":
                message = "This food item cannot be offered again."
            elif organisation is None or not organisation.fssai_registered:
                message = "Select a registered recipient organisation before offering this food."
            else:
                record.status, message, message_type, changed = "awaiting_donation", "Donation offered.", "success", True
        elif action in {"kitchen", "confirm_kitchen"}:
            request_permission(request.state.user, "confirm_kitchen_safety")
            if record.status != "awaiting_donation":
                message = "This donation is not awaiting confirmation."
            else:
                record.kitchen_confirmed = True
                message, message_type, changed = "Kitchen safety confirmation saved.", "success", True
        elif action in {"recipient", "confirm_recipient"}:
            request_permission(request.state.user, "confirm_recipient_safety")
            if role == "recipient" and (record.organisation_id is None or record.organisation_id != request.state.user.organisation_id):
                raise HTTPException(status_code=403, detail="You do not have permission to do this.")
            if record.status != "awaiting_donation":
                message = "This donation is not awaiting confirmation."
            else:
                record.recipient_confirmed = True
                message, message_type, changed = "Recipient safety confirmation saved.", "success", True
        elif action == "pickup":
            request_permission(request.state.user, "confirm_recipient_safety")
            if role == "recipient" and (record.organisation_id is None or record.organisation_id != request.state.user.organisation_id):
                raise HTTPException(status_code=403, detail="You do not have permission to do this.")
            if not donation_confirmed(record.kitchen_confirmed, record.recipient_confirmed):
                message = "Both kitchen and recipient confirmations are required before pickup."
            elif record.pickup_confirmed:
                message = "Pickup has already been confirmed."
            else:
                record.pickup_confirmed = True
                record.status, message, message_type, changed = "donated", "Donation pickup confirmed.", "success", True
        elif action == "donate":
            request_permission(request.state.user, "confirm_kitchen_safety")
            if not donation_confirmed(kitchen_checked == "yes", recipient_checked == "yes"):
                message = "Both kitchen and recipient confirmations are required."
            else:
                record.kitchen_confirmed = True
                record.recipient_confirmed = True
                record.status, message, message_type, changed = "donated", "Donation confirmed by both parties.", "success", True
        else:
            message = "Choose a valid donation action."
    elif record is not None and record.kind == "stale":
        request_permission(request.state.user, "assess_stale")
        if record.status != "pending_assessment":
            message = "This stale-food item has already been assessed."
        elif not stale_status_allowed(action):
            message = "Choose compost or rejected."
        else:
            record.status = action
            if notes.strip():
                record.notes = (record.notes + " | Assessor: " + notes.strip()).strip(" |")
            message, message_type, changed = "Assessment saved.", "success", True
    if changed:
        session.add(record)
        session.commit()
        publish_change(request.session["email"], "Updated food status", f"{record.item}: {record.status}")
    records_statement = select(FoodRecord).where(FoodRecord.kind == "fresh")
    if role == "recipient":
        if request.state.user.organisation_id is None:
            records = []
        else:
            records_statement = records_statement.where(FoodRecord.organisation_id == request.state.user.organisation_id)
            records = session.exec(records_statement.order_by(FoodRecord.created_at.desc(), FoodRecord.id.desc())).all()
    else:
        records = session.exec(records_statement.order_by(FoodRecord.created_at.desc(), FoodRecord.id.desc())).all()
    if request.headers.get("HX-Request") == "true":
        return TEMPLATES.TemplateResponse(request=request, name="partials/donation_list.html", context={"request": request, "records": records, "role": role, "message": message, "message_type": message_type, "username": request.session.get("email"), "email": request.session.get("email"), "display_name": request.state.user.display_name, "nav_links": visible_links(request.state.user)})
    set_message(request, message, message_type)
    return RedirectResponse("/donations" if record is None or record.kind == "fresh" else "/stale", status_code=303)


@app.get("/batches", response_class=HTMLResponse)
def batches_page(request: Request, session: Session = Depends(get_session)):
    # Show compost batches with their most recent laboratory results.
    # Inputs: request and database session. Return: batch page or access redirect.
    # Errors: database and template errors are raised to FastAPI.
    role = role_or_redirect(request, {"operator", "nursery", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    if role == "nursery":
        batches = session.exec(select(Batch).where(Batch.status == "released").order_by(Batch.code)).all()
    else:
        batches = session.exec(select(Batch).order_by(Batch.code)).all()
    batch_rows = []
    for batch in batches:
        latest = session.exec(
            select(LabResult)
            .where(LabResult.batch_code == batch.code)
            .order_by(LabResult.created_at.desc(), LabResult.id.desc())
        ).first()
        batch_waste = session.exec(
            select(FoodRecord)
            .where(FoodRecord.batch_code == batch.code)
            .order_by(FoodRecord.created_at, FoodRecord.id)
        ).all()
        batch_rows.append((batch, latest, batch_waste))
    organic_waste = session.exec(
        select(FoodRecord).where(
            FoodRecord.kind == "organic",
            FoodRecord.status == "unassigned",
            FoodRecord.batch_code.is_(None),
        )
    ).all()
    stale_waste = session.exec(
        select(FoodRecord).where(
            FoodRecord.kind == "stale",
            FoodRecord.status == "compost",
            FoodRecord.batch_code.is_(None),
        )
    ).all()
    return page(
        request,
        "batches.html",
        batch_rows=batch_rows,
        eligible_waste=organic_waste + stale_waste,
    )


@app.post("/batches/add-waste")
def add_waste_to_batch(
    request: Request,
    batch_code: str = Form(min_length=2, max_length=40),
    food_record_id: int = Form(gt=0),
    session: Session = Depends(get_session),
):
    # Add eligible organic waste or assessor-approved stale food to an unreleased batch.
    # Inputs: request, batch code, food-record ID, and database session. Return: redirect.
    # Errors: missing, ineligible, or released records receive a readable message without changes.
    role = role_or_redirect(request, {"operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    request_permission(request.state.user, "add_waste_to_batch")
    code = batch_code.strip().upper()
    batch = session.exec(select(Batch).where(Batch.code == code)).first()
    record = session.get(FoodRecord, food_record_id)
    if batch is None:
        set_message(request, "Batch was not found.", "danger")
        return RedirectResponse("/batches", status_code=303)
    if batch.status == "released":
        set_message(request, "Waste cannot be added to a released batch.", "danger")
        return RedirectResponse("/batches", status_code=303)
    if session.exec(select(LabResult).where(LabResult.batch_code == code)).first() is not None:
        set_message(request, "Add compostable waste before laboratory testing.", "danger")
        return RedirectResponse("/batches", status_code=303)
    if record is None or not compost_waste_allowed(record.kind, record.status, record.batch_code):
        set_message(request, "Choose unassigned organic waste or stale food assessed for compost.", "danger")
        return RedirectResponse("/batches", status_code=303)
    record.batch_code = code
    if record.kind == "organic":
        record.status = "in_batch"
    session.add(record)
    session.commit()
    publish_change(request.session["email"], "Added waste to batch", f"{record.item}: {code}")
    set_message(request, "Waste added to batch.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/batches")
def create_batch(
    request: Request,
    batch_code: str = Form(min_length=2, max_length=40),
    session: Session = Depends(get_session),
):
    # Create a new active compost batch for operator/admin roles.
    # Inputs: request, batch code, and database session. Return: redirect or access redirect.
    # Errors: duplicate and invalid codes receive clear page messages; database errors are raised.
    role = role_or_redirect(request, {"operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    request_permission(request.state.user, "create_batch")
    code = batch_code.strip().upper()
    if not code:
        set_message(request, "Enter a batch code.", "danger")
        return RedirectResponse("/batches", status_code=303)
    existing = session.exec(select(Batch).where(Batch.code == code)).first()
    if existing is not None:
        set_message(request, "That batch code is already in use.", "danger")
        return RedirectResponse("/batches", status_code=303)
    batch = Batch(code=code, status="active", created_by=request.session["email"])
    session.add(batch)
    session.commit()
    publish_change(request.session["email"], "Created batch", code)
    set_message(request, "Batch created.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/batches/lab")
def save_lab_result(
    request: Request,
    batch_code: str = Form(min_length=2, max_length=40),
    moisture: float = Form(ge=0),
    c_n_ratio: float = Form(ge=0),
    ph: float = Form(ge=0, le=14),
    ec: float = Form(ge=0),
    session: Session = Depends(get_session),
):
    # Save a lab measurement and its pass/fail outcome for an existing batch.
    # Inputs: request, batch code, measurements, and database session. Return: redirect or access redirect.
    # Errors: invalid measurements and unknown batches receive readable messages.
    role = role_or_redirect(request, {"operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    values = (moisture, c_n_ratio, ph, ec)
    request_permission(request.state.user, "record_lab_result")
    if not all(isfinite(value) for value in values):
        set_message(request, "Enter finite laboratory values.", "danger")
        return RedirectResponse("/batches", status_code=303)
    batch = session.exec(select(Batch).where(Batch.code == batch_code)).first()
    if batch is None:
        set_message(request, "Batch was not found.", "danger")
        return RedirectResponse("/batches", status_code=303)
    passed = lab_result_passes(moisture, c_n_ratio, ph, ec)
    result = LabResult(
        batch_code=batch_code.strip().upper(),
        moisture=moisture,
        c_n_ratio=c_n_ratio,
        ph=ph,
        ec=ec,
        passed=passed,
        created_by=request.session["email"],
    )
    session.add(result)
    if batch.status != "released":
        if passed:
            batch.status = "lab_passed"
        else:
            batch.status = "active"
        session.add(batch)
    session.commit()
    outcome = "pass" if passed else "fail"
    publish_change(request.session["email"], "Recorded lab result", f"{batch_code}: {outcome}")
    set_message(request, f"Laboratory result recorded: {outcome}.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/batches/release")
def release_batch(
    request: Request,
    batch_code: str = Form(min_length=2, max_length=40),
    approve: str | None = Form(default=None),
    session: Session = Depends(get_session),
):
    # Release a batch only when its latest laboratory result passes and operator approval is checked.
    # Inputs: request, batch code, approval checkbox, and database session. Return: redirect.
    # Errors: failed release conditions show a message and do not write a change event.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    if not release_role_allowed(role):
        set_message(request, "Not allowed.", "warning")
        return RedirectResponse("/", status_code=303)
    request_permission(request.state.user, "release_batch")
    batch = session.exec(select(Batch).where(Batch.code == batch_code)).first()
    latest = session.exec(
        select(LabResult)
        .where(LabResult.batch_code == batch_code)
        .order_by(LabResult.created_at.desc(), LabResult.id.desc())
    ).first()
    if batch is None:
        set_message(request, "Batch was not found.", "danger")
        return RedirectResponse("/batches", status_code=303)
    if batch.status == "released":
        set_message(request, "This batch has already been released.", "warning")
        return RedirectResponse("/batches", status_code=303)
    if not release_allowed(latest is not None and latest.passed, approve == "yes"):
        if approve != "yes":
            set_message(request, "Release blocked: tick operator approval.", "danger")
        else:
            set_message(request, "Release blocked: the latest lab result must pass.", "danger")
        return RedirectResponse("/batches", status_code=303)
    batch.status = "released"
    session.add(batch)
    session.commit()
    publish_change(request.session["email"], "Released batch", batch_code)
    set_message(request, "Batch released.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.get("/sensors", response_class=HTMLResponse)
def sensors_page(request: Request, session: Session = Depends(get_session)):
    # Show the latest sensor readings to kitchen staff and operators, with entry for operators.
    # Inputs: request and database session. Return: sensor page or access redirect. Errors: database/template errors propagate.
    role = role_or_redirect(request, {"kitchen", "operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    readings = session.exec(select(SensorReading).order_by(SensorReading.recorded_at.desc(), SensorReading.id.desc()).limit(50)).all()
    batches = session.exec(select(Batch).order_by(Batch.code)).all()
    thresholds = setting_numbers(session)
    warnings = {reading.id: sensor_warning(reading.temperature, reading.moisture, thresholds["temperature_low"], thresholds["temperature_high"], thresholds["moisture_low"], thresholds["moisture_high"]) for reading in readings}
    return page(request, "sensors.html", readings=readings, batches=batches, warnings=warnings)


@app.post("/sensors/manual")
def manual_sensor_reading(
    request: Request,
    batch_code: str = Form(min_length=2, max_length=40),
    temperature: float = Form(),
    moisture: float = Form(),
    session: Session = Depends(get_session),
):
    # Save a hand-entered reading using the same database and event path as the simulator.
    # Inputs: request, batch code, measurements, and database session. Return: redirect.
    # Errors: invalid values and unknown batches receive a clear message.
    role = role_or_redirect(request, {"operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    request_permission(request.state.user, "view_sensors")
    try:
        warning = record_sensor_reading(
            session, batch_code, temperature, moisture, request.session["email"]
        )
    except ValueError as error:
        set_message(request, str(error), "danger")
        return RedirectResponse("/sensors", status_code=303)
    if warning:
        set_message(request, "Reading saved. Warning: " + warning, "warning")
    else:
        set_message(request, "Sensor reading saved.", "success")
    return RedirectResponse("/sensors", status_code=303)


@app.post("/api/sensor/readings")
def sensor_api(
    body: SensorBody,
    device_key: str | None = Header(default=None, alias="X-Device-Key"),
    session: Session = Depends(get_session),
):
    # Authenticate a simulator/ESP32-style request and store its sensor reading.
    # Inputs: JSON sensor body, X-Device-Key header, and database session. Return: JSON acceptance.
    # Errors: raises 401 for a wrong key, 422 for invalid sensor values, or 404 for an unknown batch.
    expected_key = os.getenv("DEVICE_KEY", "")
    if not expected_key or device_key is None or not hmac.compare_digest(device_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid device key.")
    if not isfinite(body.temperature_c) or not isfinite(body.moisture_pct):
        raise HTTPException(status_code=422, detail="Sensor values must be finite numbers.")
    if body.timestamp.tzinfo is None:
        raise HTTPException(status_code=422, detail="Sensor timestamp must include a timezone.")
    if body.timestamp > current_time() + timedelta(minutes=5):
        raise HTTPException(status_code=422, detail="Sensor timestamp cannot be more than five minutes in the future.")
    try:
        warning = record_sensor_reading(
            session, body.batch_code, body.temperature_c, body.moisture_pct, "sensor", body.timestamp
        )
    except ValueError as error:
        status_code = 404 if str(error) == "Batch was not found." else 422
        raise HTTPException(status_code=status_code, detail=str(error)) from error
    return {"accepted": True, "warning": warning}


@app.get("/api/sensors/series")
@app.get("/api/sensor-chart")
def sensor_series(request: Request, session: Session = Depends(get_session)):
    # Return readings from the last 48 hours for the Chart.js sensor graph.
    # Inputs: signed-in browser request and database session. Return: JSON points or redirect.
    # Errors: database and serialization errors are raised to FastAPI.
    role = role_or_redirect(request, {"kitchen", "operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    cutoff = current_time() - timedelta(hours=48)
    readings = session.exec(
        select(SensorReading)
        .where(SensorReading.recorded_at >= cutoff)
        .order_by(SensorReading.recorded_at)
    ).all()
    points = [
        {"time": reading.recorded_at.isoformat(), "batch_code": reading.batch_code, "temperature": reading.temperature, "moisture": reading.moisture}
        for reading in readings
    ]
    return JSONResponse(points)


@app.get("/sw.js")
def service_worker():
    # Serve the worker at the site root so it can cache all app pages while its source stays in static/.
    # Input: none. Return: the service worker script with permission for root-scope registration.
    # Errors: a missing worker file is raised as a file response error.
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/activity", response_class=HTMLResponse)
def activity_page(
    request: Request,
    user_email: str = "",
    action: str = "",
    from_date: str = "",
    to_date: str = "",
    session: Session = Depends(get_session),
):
    # Show the latest 100 permitted activity rows and apply optional email/action/date filters.
    # Inputs: request, filter strings, and database session. Return: filtered activity page. Errors: invalid dates are ignored.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    statement = select(Activity)
    if role != "admin":
        statement = statement.where(Activity.username == request.session["email"])
    if user_email.strip():
        statement = statement.where(Activity.username == clean_email(user_email))
    if action.strip():
        statement = statement.where(Activity.action.ilike(f"%{action.strip()}%"))
    try:
        if from_date:
            statement = statement.where(Activity.created_at >= datetime.fromisoformat(from_date).replace(tzinfo=timezone.utc))
        if to_date:
            statement = statement.where(Activity.created_at < datetime.fromisoformat(to_date).replace(tzinfo=timezone.utc) + timedelta(days=1))
    except ValueError:
        set_message(request, "Enter valid activity dates.", "danger")
    rows = session.exec(statement.order_by(Activity.created_at.desc(), Activity.id.desc()).limit(100)).all()
    return page(request, "activity.html", rows=rows, user_email=user_email, action=action, from_date=from_date, to_date=to_date)


@app.get("/activity.csv")
def activity_csv(request: Request, session: Session = Depends(get_session)):
    # Export activity metadata for administrators without credentials or password hashes.
    # Inputs: request and database session. Return: downloadable CSV. Errors: non-admin requests receive 403.
    role = role_or_redirect(request, {"admin"})
    if isinstance(role, RedirectResponse):
        return role
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["created_at", "email", "action", "detail"])
    for row in session.exec(select(Activity).order_by(Activity.created_at.desc(), Activity.id.desc())).all():
        writer.writerow([row.created_at.isoformat(), row.username, row.action, row.detail])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=activity.csv"})


@app.get("/privacy", response_class=HTMLResponse, name="privacy_page")
def privacy_page(request: Request, session: Session = Depends(get_session)):
    # Show the report form to signed-in users and submissions only to administrators.
    # Inputs: request and database session. Return: privacy page without browser caching.
    # Errors: unauthorized roles receive 403.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    reports = []
    if role == "admin":
        reports = session.exec(select(PrivacyReport).order_by(PrivacyReport.created_at.desc(), PrivacyReport.id.desc()).limit(100)).all()
    response = page(request, "privacy.html", categories=PRIVACY_REPORT_CATEGORIES, reports=reports)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/privacy", name="submit_privacy_report")
def submit_privacy_report(
    request: Request,
    category: str = Form(max_length=40),
    details: str = Form(max_length=3000),
    session: Session = Depends(get_session),
):
    # Save a concise report linked to the signed-in account without logging its contents.
    # Inputs: category, description, request, and database session. Return: privacy-page redirect.
    # Errors: invalid categories or descriptions save nothing and receive feedback.
    role = role_or_redirect(request, ROLES)
    if isinstance(role, RedirectResponse):
        return role
    details = details.strip()
    if not valid_privacy_report(category, details):
        set_message(request, "Choose a report type and enter a description between 10 and 3,000 characters.", "danger")
        return RedirectResponse("/privacy", status_code=303)
    session.add(PrivacyReport(username=request.state.user.email, category=category, details=details))
    session.commit()
    set_message(request, "Your report was submitted. An administrator can review it.", "success")
    return RedirectResponse("/privacy", status_code=303)


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    # Show public account creation to signed-out visitors after bootstrap.
    # Input: browser request. Return: signup form or redirect for signed-in users. Errors: template errors propagate.
    if getattr(request.state, "user", None) is not None:
        return RedirectResponse("/", status_code=303)
    return page(request, "signup.html")


@app.post("/signup", response_class=HTMLResponse)
def signup(
    request: Request,
    email: str = Form(max_length=254),
    display_name: str = Form(max_length=60),
    password: str = Form(max_length=256),
    confirm_password: str = Form(max_length=256),
    session: Session = Depends(get_session),
):
    # Create a public general account without granting administrator access.
    # Inputs: email, display name, matching passwords, and database session. Return: form errors or role-selection redirect.
    if getattr(request.state, "user", None) is not None:
        return RedirectResponse("/", status_code=303)
    email = clean_email(email)
    if not valid_email(email):
        set_message(request, "Enter a valid email address.", "danger")
        return page(request, "signup.html", status_code=400)
    if not valid_display_name(display_name):
        set_message(request, "Display name must be 2 to 60 characters.", "danger")
        return page(request, "signup.html", status_code=400)
    if not valid_password(password):
        set_message(request, "Password must be at least 8 characters.", "danger")
        return page(request, "signup.html", status_code=400)
    if password != confirm_password:
        set_message(request, "Passwords do not match.", "danger")
        return page(request, "signup.html", status_code=400)
    if session.exec(select(User.id).where(User.email == email)).first() is not None:
        set_message(request, "An account with this email already exists.", "danger")
        response = page(request, "signup.html")
        response.status_code = 409
        return response
    user = User(email=email, password_hash=hash_password(password), role="general", display_name=display_name.strip())
    session.add(user)
    session.commit()
    request.session.clear()
    request.session.update({"email": user.email, "role": user.role})
    publish_change(user.email, "AccountCreated", "New account created with the general role.")
    return RedirectResponse("/choose-role", status_code=303)


@app.get("/choose-role", response_class=HTMLResponse)
def choose_role_page(request: Request):
    # Show the non-admin working-role choices for a signed-in general account.
    # Input: browser request. Return: role selector or denial. Errors: no user receives the sign-in redirect.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if user.role != "general":
        return RedirectResponse("/", status_code=303)
    return page(request, "choose_role.html", allowed_roles=allowed_working_roles())


@app.post("/choose-role")
def choose_role(request: Request, role: str = Form(), session: Session = Depends(get_session)):
    # Save one of the shared non-admin working-role choices for a new general account.
    # Inputs: request, posted role, and database session. Return: dashboard redirect. Errors: invalid roles receive 400.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "view_dashboard")
    if role not in allowed_working_roles():
        raise HTTPException(status_code=400, detail="Please choose one of the listed roles.")
    if role == user.role:
        set_message(request, "That is already your working role.", "info")
        return RedirectResponse("/choose-role", status_code=303)
    old_role = user.role
    user.role = role
    session.add(user)
    session.commit()
    request.session["role"] = role
    publish_change(user.email, "RoleChanged", f"{user.email}: {old_role} to {role}")
    set_message(request, "Working role saved.", "success")
    return RedirectResponse("/", status_code=303)


@app.get("/profile", response_class=HTMLResponse, name="profile_page")
def profile_page(request: Request):
    # Show read-only account identity, display-name edit, permitted working role, and password form.
    # Input: browser request. Return: profile page or sign-in redirect. Errors: template errors propagate.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    return page(request, "profile.html", allowed_roles=allowed_working_roles())


@app.get("/profile/photo")
def profile_photo(request: Request):
    # Return the current user's uploaded profile image from the private profile-photo directory.
    # Input: authenticated browser request. Return: image response or sign-in redirect. Errors: file response errors propagate.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    image_stem = hashlib.sha256(user.email.encode("utf-8")).hexdigest()
    for extension, media_type in ((".png", "image/png"), (".jpg", "image/jpeg"), (".webp", "image/webp")):
        image_path = PROFILE_PHOTO_DIR / (image_stem + extension)
        if image_path.is_file():
            return FileResponse(image_path, media_type=media_type, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml", headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@app.post("/profile/photo")
def update_profile_photo(request: Request, photo: UploadFile = File()):
    # Validate and replace the signed-in user's profile photo using a server-generated filename.
    # Inputs: authenticated request and uploaded file. Return: redirect. Errors: invalid image/size receives 400 or 413.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "view_dashboard")
    content = photo.file.read(2 * 1024 * 1024 + 1)
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Profile photos must be 2 MB or smaller.")
    extension = profile_image_extension(content)
    if extension is None:
        raise HTTPException(status_code=400, detail="Upload a PNG, JPEG, or WebP image.")
    PROFILE_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    image_stem = hashlib.sha256(user.email.encode("utf-8")).hexdigest()
    image_path = PROFILE_PHOTO_DIR / (image_stem + extension)
    temporary_path = PROFILE_PHOTO_DIR / (image_stem + "." + os.urandom(8).hex() + ".uploading")
    temporary_path.write_bytes(content)
    temporary_path.replace(image_path)
    for other_extension in (".png", ".jpg", ".webp"):
        other_path = PROFILE_PHOTO_DIR / (image_stem + other_extension)
        if other_path != image_path and other_path.exists():
            other_path.unlink()
    publish_change(user.email, "ProfilePhotoChanged", "Profile photo updated.")
    set_message(request, "Profile photo updated.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/name", response_class=HTMLResponse)
def update_profile_name(request: Request, display_name: str = Form(max_length=60), session: Session = Depends(get_session)):
    # Save only the authenticated user's display name; ignore email and role form fields.
    # Inputs: request, name, and database session. Return: HTMX result or redirect. Errors: invalid name receives 400.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "view_dashboard")
    if not valid_display_name(display_name):
        raise HTTPException(status_code=400, detail="Display name must be 2 to 60 characters.")
    user.display_name = display_name.strip()
    session.add(user)
    session.commit()
    publish_change(user.email, "ProfileNameChanged", "Display name updated.")
    if request.headers.get("HX-Request") == "true":
        return TEMPLATES.TemplateResponse(request=request, name="partials/profile_name_result.html", context={"request": request, "display_name": user.display_name, "message": "Display name saved."})
    set_message(request, "Display name saved.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/role", response_class=HTMLResponse)
def update_working_role(request: Request, role: str = Form(), session: Session = Depends(get_session)):
    # Change a non-admin user's working role from Profile without reloading the page.
    # Inputs: request, requested role, and database session. Return: HTMX role update. Errors: invalid roles receive 400.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "view_dashboard")
    if user.role == "admin":
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")
    if role not in allowed_working_roles():
        raise HTTPException(status_code=400, detail="Please choose one of the listed roles.")
    if role == user.role:
        message = "That is already your working role."
    else:
        old_role = user.role
        user.role = role
        session.add(user)
        session.commit()
        request.session["role"] = role
        publish_change(user.email, "RoleChanged", f"{user.email}: {old_role} to {role}")
        message = "Working role saved."
    context = {"request": request, "user": user, "role": user.role, "allowed_roles": allowed_working_roles(), "message": message, "nav_links": visible_links(user)}
    if request.headers.get("HX-Request") == "true":
        return TEMPLATES.TemplateResponse(request=request, name="partials/profile_role_result.html", context=context)
    set_message(request, message, "success")
    return RedirectResponse("/profile", status_code=303)


@app.get("/reset-password", response_class=HTMLResponse)
def reset_password_page(request: Request):
    # Show the public form for a user with an administrator-issued one-time reset code.
    # Input: browser request. Return: password reset form. Errors: template errors propagate.
    return page(request, "change_password.html", forced=True, public_reset=True)


@app.post("/reset-password", response_class=HTMLResponse)
def reset_password(
    request: Request,
    email: str = Form(max_length=254),
    reset_code: str = Form(min_length=1, max_length=128),
    new_password: str = Form(max_length=256),
    confirm_password: str = Form(max_length=256),
    session: Session = Depends(get_session),
):
    # Verify a one-time admin reset code and set a new password on the existing account.
    # Inputs: account email, reset code, matching new passwords, and database session. Return: login redirect or form error.
    # Errors: invalid or expired codes share one message; user records and workflow rows are never changed.
    cleaned_email = clean_email(email)
    user = session.exec(select(User).where(User.email == cleaned_email)).first()
    valid_reset = False
    if user is not None and user.is_active and user.must_change_password:
        reset_created_at = user.password_changed_at
        if reset_created_at.tzinfo is None:
            reset_created_at = reset_created_at.replace(tzinfo=timezone.utc)
        reset_age = current_time() - reset_created_at
        valid_reset = timedelta(0) <= reset_age <= timedelta(minutes=30) and check_password(reset_code, user.password_hash)
    if not valid_reset:
        set_message(request, "Reset code or email is not correct.", "danger")
        response = page(request, "change_password.html", forced=True, public_reset=True)
        response.status_code = 400
        return response
    if not valid_password(new_password):
        set_message(request, "Password must be at least 8 characters.", "danger")
        response = page(request, "change_password.html", forced=True, public_reset=True)
        response.status_code = 400
        return response
    if new_password != confirm_password:
        set_message(request, "Passwords do not match.", "danger")
        response = page(request, "change_password.html", forced=True, public_reset=True)
        response.status_code = 400
        return response
    if check_password(new_password, user.password_hash):
        set_message(request, "Choose a password different from the reset code.", "danger")
        response = page(request, "change_password.html", forced=True, public_reset=True)
        response.status_code = 400
        return response
    user.password_hash = hash_password(new_password)
    user.password_changed_at = current_time()
    user.must_change_password = False
    session.add(user)
    session.commit()
    publish_change(user.email, "PasswordChangedAfterReset", "User set a new password using an administrator-issued reset code.")
    set_message(request, "Password updated. Sign in with your new password.", "success")
    return RedirectResponse("/login", status_code=303)


@app.get("/profile/change-password", response_class=HTMLResponse)
def change_password_page(request: Request):
    # Show the regular or forced password-change form.
    # Input: browser request. Return: password form or login redirect. Errors: template errors propagate.
    if getattr(request.state, "user", None) is None:
        return RedirectResponse("/login", status_code=303)
    return page(request, "change_password.html", forced=request.state.user.must_change_password)


@app.post("/profile/change-password")
def change_password(
    request: Request,
    new_password: str = Form(max_length=256),
    confirm_password: str = Form(max_length=256),
    current_password: str = Form(default="", max_length=256),
    session: Session = Depends(get_session),
):
    # Change the authenticated user's password and clear any forced-change flag.
    # Inputs: request, new/confirm/current passwords, and database session. Return: form error or dashboard redirect.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "view_dashboard")
    if not valid_password(new_password):
        set_message(request, "Password must be at least 8 characters.", "danger")
        return page(request, "change_password.html", forced=user.must_change_password)
    if new_password != confirm_password:
        set_message(request, "Passwords do not match.", "danger")
        return page(request, "change_password.html", forced=user.must_change_password)
    forced = user.must_change_password
    if not forced and not check_password(current_password, user.password_hash):
        set_message(request, "Current password is not correct.", "danger")
        return page(request, "change_password.html", forced=False)
    if check_password(new_password, user.password_hash):
        set_message(request, "Choose a password different from the current password.", "danger")
        return page(request, "change_password.html", forced=forced)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = current_time()
    user.must_change_password = False
    session.add(user)
    session.commit()
    action = "PasswordChangedAfterReset" if forced else "PasswordChanged"
    publish_change(user.email, action, "Password changed.")
    set_message(request, "Password changed.", "success")
    return RedirectResponse("/", status_code=303)


@app.get("/users", response_class=HTMLResponse, name="users_page")
def users_page(request: Request, session: Session = Depends(get_session)):
    # List accounts and recipient organisations for administrators.
    # Inputs: request and database session. Return: users page. Errors: unauthorized roles receive 403.
    role = role_or_redirect(request, {"admin"})
    if isinstance(role, RedirectResponse):
        return role
    users = session.exec(select(User).order_by(User.email)).all()
    organisations = session.exec(select(RecipientOrganisation).order_by(RecipientOrganisation.name)).all()
    nurseries = session.exec(select(Nursery).order_by(Nursery.name)).all()
    assignable_roles = sorted(ROLES - {"admin"})
    return page(request, "users.html", users=users, organisations=organisations, nurseries=nurseries, roles=assignable_roles)


@app.post("/organisations/add")
def add_organisation(
    request: Request,
    name: str = Form(min_length=2, max_length=120),
    contact: str = Form(default="", max_length=200),
    fssai_registered: str | None = Form(default=None),
    session: Session = Depends(get_session),
):
    # Add a recipient organisation for verified donation offers.
    # Inputs: organisation name/contact/registration checkbox and database session. Return: users-page redirect. Errors: invalid fields return 400.
    role = role_or_redirect(request, {"admin"})
    if isinstance(role, RedirectResponse):
        return role
    request_permission(request.state.user, "manage_users")
    if not name.strip():
        raise HTTPException(status_code=400, detail="Enter an organisation name.")
    organisation = RecipientOrganisation(
        name=name.strip(), contact=contact.strip(), fssai_registered=fssai_registered == "yes"
    )
    session.add(organisation)
    session.commit()
    publish_change(request.session["email"], "RecipientOrganisationCreated", f"Added recipient organisation {organisation.name}.")
    set_message(request, "Recipient organisation saved.", "success")
    return RedirectResponse("/users", status_code=303)


@app.post("/users/add")
def add_user(
    request: Request,
    email: str = Form(max_length=254),
    display_name: str = Form(max_length=60),
    password: str = Form(max_length=256),
    role: str = Form(),
    organisation_id: int | None = Form(default=None),
    nursery_id: int | None = Form(default=None),
    session: Session = Depends(get_session),
):
    # Create a non-admin account; the configured environment account is the only permitted administrator.
    # Inputs: account fields and database session. Return: users-page redirect. Errors: invalid fields show a safe message.
    role_check = role_or_redirect(request, {"admin"})
    if isinstance(role_check, RedirectResponse):
        return role_check
    email = clean_email(email)
    if role == "admin":
        set_message(request, "Only the account configured in ADMIN_EMAIL can have the admin role.", "danger")
    elif role not in ROLES:
        set_message(request, "Choose one of the listed roles.", "danger")
    elif not valid_email(email):
        set_message(request, "Enter a valid email address.", "danger")
    elif not valid_display_name(display_name):
        set_message(request, "Display name must be 2 to 60 characters.", "danger")
    elif not valid_password(password):
        set_message(request, "Password must be at least 8 characters.", "danger")
    elif session.exec(select(User).where(User.email == email)).first() is not None:
        set_message(request, "An account with this email already exists.", "danger")
    else:
        user = User(email=email, display_name=display_name.strip(), password_hash=hash_password(password), role=role, organisation_id=organisation_id, nursery_id=nursery_id)
        session.add(user)
        session.commit()
        publish_change(request.session["email"], "UserCreated", f"Created account {email} with role {role}.")
        set_message(request, "User account created.", "success")
    return RedirectResponse("/users", status_code=303)


@app.post("/users/{user_id}/role", response_class=HTMLResponse)
def change_user_role(request: Request, user_id: int, role: str = Form(), session: Session = Depends(get_session)):
    # Change an account role without allowing admin access outside ADMIN_EMAIL.
    # Inputs: user ID, role, and database session. Return: HTMX fragment or redirect. Errors: invalid role 400; self-change 409.
    role_check = role_or_redirect(request, {"admin"})
    if isinstance(role_check, RedirectResponse):
        return role_check
    if role not in ROLES:
        raise HTTPException(status_code=400, detail="Please choose one of the listed roles.")
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User was not found.")
    configured_admin_email = clean_email(os.getenv("ADMIN_EMAIL", ""))
    if role == "admin" and user.email != configured_admin_email:
        raise HTTPException(status_code=400, detail="Only the account configured in ADMIN_EMAIL can have the admin role.")
    if user.email == request.session["email"] and role != "admin":
        raise HTTPException(status_code=409, detail="You cannot change your own admin access here.")
    old_role = user.role
    if role != old_role:
        user.role = role
        session.add(user)
        session.commit()
        publish_change(request.session["email"], "UserRoleChanged", f"{user.email}: {old_role} to {role}")
        message = "User role updated."
    else:
        message = "That is already this user's role."
    if request.headers.get("HX-Request") == "true":
        return TEMPLATES.TemplateResponse(request=request, name="partials/user_role_result.html", context={"request": request, "user_row": user, "roles": sorted(ROLES - {"admin"}), "message": message, "message_type": "success"})
    set_message(request, message, "success")
    return RedirectResponse("/users", status_code=303)


@app.post("/users/{user_id}/active")
def set_user_active(request: Request, user_id: int, active: str = Form(), session: Session = Depends(get_session)):
    # Deactivate or reactivate a user without changing other account data.
    # Inputs: user ID, active checkbox value, and session. Return: users redirect. Errors: invalid user 404; self-deactivation 409.
    role_check = role_or_redirect(request, {"admin"})
    if isinstance(role_check, RedirectResponse):
        return role_check
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User was not found.")
    if active not in {"yes", "no"}:
        raise HTTPException(status_code=400, detail="Choose active or inactive.")
    desired = active == "yes"
    if user.email == request.session["email"] and not desired:
        raise HTTPException(status_code=409, detail="You cannot change your own admin access here.")
    if user.is_active != desired:
        user.is_active = desired
        session.add(user)
        session.commit()
        publish_change(request.session["email"], "UserActivationChanged", f"{user.email}: {'active' if desired else 'inactive'}")
    set_message(request, "User status updated.", "success")
    return RedirectResponse("/users", status_code=303)


@app.post("/users/{user_id}/reset-password")
def reset_user_password(request: Request, user_id: int, session: Session = Depends(get_session)):
    # Create a one-time reset code for another user's existing account.
    # Inputs: user ID and database session. Return: users page with a one-time code. Errors: self reset 409; missing account 404.
    role_check = role_or_redirect(request, {"admin"})
    if isinstance(role_check, RedirectResponse):
        return role_check
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User was not found.")
    if user.email == request.session["email"]:
        raise HTTPException(status_code=409, detail="Use the Profile page to change your own password.")
    reset_code = secrets.token_urlsafe(24)
    user.password_hash = hash_password(reset_code)
    user.must_change_password = True
    user.password_changed_at = current_time()
    session.add(user)
    session.commit()
    publish_change(request.session["email"], "PasswordResetByAdmin", f"One-time password reset code created for {user.email}; no password was logged.")
    users = session.exec(select(User).order_by(User.email)).all()
    organisations = session.exec(select(RecipientOrganisation).order_by(RecipientOrganisation.name)).all()
    nurseries = session.exec(select(Nursery).order_by(Nursery.name)).all()
    response = page(request, "users.html", users=users, organisations=organisations, nurseries=nurseries, roles=sorted(ROLES - {"admin"}), reset_code=reset_code, reset_user_email=user.email)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/settings", response_class=HTMLResponse, name="settings_page")
def settings_page(request: Request, session: Session = Depends(get_session)):
    # Show administrator-configurable sensor ranges and offline interval.
    # Inputs: request and database session. Return: settings page. Errors: unauthorized roles receive 403.
    role = role_or_redirect(request, {"admin"})
    if isinstance(role, RedirectResponse):
        return role
    return page(request, "settings.html", settings=setting_numbers(session))


@app.post("/settings")
def save_settings(
    request: Request,
    temperature_low: float = Form(), temperature_high: float = Form(),
    moisture_low: float = Form(), moisture_high: float = Form(),
    offline_interval_minutes: float = Form(), session: Session = Depends(get_session),
):
    # Validate ordered ranges and save all five sensor/outage values.
    # Inputs: numeric limits and database session. Return: settings redirect. Errors: invalid ranges save nothing.
    role = role_or_redirect(request, {"admin"})
    if isinstance(role, RedirectResponse):
        return role
    values = {"temperature_low": temperature_low, "temperature_high": temperature_high, "moisture_low": moisture_low, "moisture_high": moisture_high, "offline_interval_minutes": offline_interval_minutes}
    if not all(isfinite(value) for value in values.values()) or temperature_low >= temperature_high or moisture_low >= moisture_high or offline_interval_minutes <= 0:
        set_message(request, "Each low value must be below its high value, and the offline interval must be positive.", "danger")
        return RedirectResponse("/settings", status_code=303)
    for key, value in values.items():
        row = session.exec(select(Settings).where(Settings.key == key)).first()
        if row is None:
            row = Settings(key=key, value=str(value))
        else:
            row.value = str(value)
        session.add(row)
    session.commit()
    publish_change(request.session["email"], "SettingsChanged", "Sensor limits and offline interval updated.")
    set_message(request, "Settings saved.", "success")
    return RedirectResponse("/settings", status_code=303)


def require_record_owner(user: User, created_by: str) -> None:
    # Allow record changes only to the creator or an administrator.
    # Inputs: signed-in user and row creator email. Return: None. Errors: unauthorized changes raise HTTP 403.
    if user.role == "admin":
        return
    if can_do(user, "edit_own_record") and user.email == created_by:
        return
    raise HTTPException(status_code=403, detail="You can only change records you created.")


@app.post("/records/{record_id}/edit")
def edit_food_record(
    request: Request, record_id: int,
    item: str = Form(min_length=1, max_length=120),
    quantity: float = Form(gt=0), notes: str = Form(default="", max_length=500),
    session: Session = Depends(get_session),
):
    # Edit the text and amount of an owned food record without changing its workflow state.
    # Inputs: request, record ID, form values, and database session. Return: record page redirect. Errors: ownership denial is 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    record = session.get(FoodRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Food record was not found.")
    require_record_owner(user, record.created_by)
    if not item.strip() or not isfinite(quantity):
        raise HTTPException(status_code=400, detail="Enter an item and positive quantity.")
    record.item, record.quantity, record.notes = item.strip(), quantity, notes.strip()
    session.add(record)
    session.commit()
    publish_change(user.email, "FoodRecordEdited", f"Updated food record {record.id}.")
    set_message(request, "Food record updated.", "success")
    return RedirectResponse("/record", status_code=303)


@app.post("/records/{record_id}/delete")
def delete_food_record(request: Request, record_id: int, session: Session = Depends(get_session)):
    # Delete an owned food record only when it is not already assigned to a compost batch.
    # Inputs: request, record ID, and database session. Return: record-page redirect. Errors: ownership denial is 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    record = session.get(FoodRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Food record was not found.")
    require_record_owner(user, record.created_by)
    if record.batch_code:
        set_message(request, "A food record assigned to a compost batch cannot be deleted.", "warning")
        return RedirectResponse("/record", status_code=303)
    detail = f"Deleted food record {record.id} ({record.kind})."
    session.delete(record)
    session.commit()
    publish_change(user.email, "FoodRecordDeleted", detail)
    set_message(request, "Food record deleted.", "success")
    return RedirectResponse("/record", status_code=303)


@app.post("/batches/{code}/edit")
def edit_batch(request: Request, code: str, new_code: str = Form(min_length=2, max_length=40), session: Session = Depends(get_session)):
    # Change an owned batch code only before related records have been attached.
    # Inputs: request, old/new batch code, and database session. Return: batch redirect. Errors: unauthorized or conflicting edits fail clearly.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    batch = session.exec(select(Batch).where(Batch.code == code)).first()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch was not found.")
    require_record_owner(user, batch.created_by)
    if batch.status == "released" or session.exec(select(LabResult).where(LabResult.batch_code == code)).first() or session.exec(select(FoodRecord).where(FoodRecord.batch_code == code)).first():
        raise HTTPException(status_code=409, detail="A batch with lab results or assigned waste cannot be edited.")
    updated_code = new_code.strip().upper()
    if len(updated_code) < 2:
        raise HTTPException(status_code=400, detail="Enter a batch code with at least two characters.")
    if session.exec(select(Batch).where(Batch.code == updated_code, Batch.id != batch.id)).first():
        raise HTTPException(status_code=409, detail="That batch code is already in use.")
    batch.code = updated_code
    session.add(batch)
    session.commit()
    publish_change(user.email, "BatchEdited", f"Batch code changed to {updated_code}.")
    set_message(request, "Batch updated.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/batches/{code}/delete")
def delete_batch(request: Request, code: str, session: Session = Depends(get_session)):
    # Delete an owned batch only if no waste, lab results, or requests depend on it.
    # Inputs: request, batch code, and database session. Return: batches redirect. Errors: ownership or dependency conflicts are explicit.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    batch = session.exec(select(Batch).where(Batch.code == code)).first()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch was not found.")
    require_record_owner(user, batch.created_by)
    if session.exec(select(LabResult).where(LabResult.batch_code == code)).first() or session.exec(select(FoodRecord).where(FoodRecord.batch_code == code)).first() or session.exec(select(CompostRequest).where(CompostRequest.batch_code == code)).first():
        raise HTTPException(status_code=409, detail="A batch with traceable records cannot be deleted.")
    session.delete(batch)
    session.commit()
    publish_change(user.email, "BatchDeleted", f"Deleted batch {code}.")
    set_message(request, "Batch deleted.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/lab-results/{result_id}/edit")
def edit_lab_result(
    request: Request, result_id: int,
    moisture: float = Form(ge=0), c_n_ratio: float = Form(ge=0), ph: float = Form(ge=0, le=14), ec: float = Form(ge=0),
    session: Session = Depends(get_session),
):
    # Edit an owned lab result and recompute pass/fail using the unchanged laboratory rule.
    # Inputs: request, result ID, measurements, and session. Return: batch redirect. Errors: ownership denial is 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    result = session.get(LabResult, result_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Laboratory result was not found.")
    require_record_owner(user, result.created_by)
    if not all(isfinite(value) for value in (moisture, c_n_ratio, ph, ec)):
        raise HTTPException(status_code=400, detail="Enter finite laboratory values.")
    result.moisture, result.c_n_ratio, result.ph, result.ec = moisture, c_n_ratio, ph, ec
    result.passed = lab_result_passes(moisture, c_n_ratio, ph, ec)
    session.add(result)
    batch = session.exec(select(Batch).where(Batch.code == result.batch_code)).first()
    if batch is not None and batch.status != "released":
        batch.status = "lab_passed" if result.passed else "active"
        session.add(batch)
    session.commit()
    publish_change(user.email, "LabResultEdited", f"Updated lab result for {result.batch_code}.")
    set_message(request, "Laboratory result updated.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.post("/lab-results/{result_id}/delete")
def delete_lab_result(request: Request, result_id: int, session: Session = Depends(get_session)):
    # Delete an owned lab result and restore the batch to active when it has no other passing result.
    # Inputs: request, result ID, and session. Return: batch redirect. Errors: ownership denial is 403; released batch deletion is blocked.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    result = session.get(LabResult, result_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Laboratory result was not found.")
    require_record_owner(user, result.created_by)
    batch = session.exec(select(Batch).where(Batch.code == result.batch_code)).first()
    if batch is not None and batch.status == "released":
        raise HTTPException(status_code=409, detail="Laboratory results on a released batch cannot be deleted.")
    code = result.batch_code
    session.delete(result)
    session.flush()
    latest = session.exec(select(LabResult).where(LabResult.batch_code == code).order_by(LabResult.created_at.desc(), LabResult.id.desc())).first()
    if batch is not None:
        batch.status = "lab_passed" if latest and latest.passed else "active"
        session.add(batch)
    session.commit()
    publish_change(user.email, "LabResultDeleted", f"Deleted a lab result for {code}.")
    set_message(request, "Laboratory result deleted.", "success")
    return RedirectResponse("/batches", status_code=303)


@app.get("/batches/{code}/trace.csv")
def batch_trace_csv(request: Request, code: str, session: Session = Depends(get_session)):
    # Export batch, attached waste, and laboratory measurements without credential fields.
    # Inputs: request, batch code, and session. Return: CSV download. Errors: missing batch is 404.
    role = role_or_redirect(request, {"operator", "nursery", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    batch = session.exec(select(Batch).where(Batch.code == code)).first()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch was not found.")
    if role == "nursery" and batch.status != "released":
        raise HTTPException(status_code=404, detail="Batch was not found.")
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["record_type", "identifier", "created_at", "owner_email", "status_or_result", "detail"])
    writer.writerow(["batch", batch.code, "", batch.created_by, batch.status, ""])
    for record in session.exec(select(FoodRecord).where(FoodRecord.batch_code == code).order_by(FoodRecord.created_at)).all():
        writer.writerow(["food", record.id, record.created_at.isoformat(), record.created_by, record.status, f"{record.item}; {record.quantity} kg"])
    for result in session.exec(select(LabResult).where(LabResult.batch_code == code).order_by(LabResult.created_at)).all():
        writer.writerow(["lab", result.id, result.created_at.isoformat(), result.created_by, "pass" if result.passed else "fail", f"moisture={result.moisture}; C:N={result.c_n_ratio}; pH={result.ph}; EC={result.ec}"])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={code}-trace.csv"})


@app.get("/nurseries", response_class=HTMLResponse)
def nurseries_page(request: Request, session: Session = Depends(get_session)):
    # Show nursery/farm reference data and compost requests to nursery, operator, and admin roles.
    # Inputs: request and database session. Return: nursery page. Errors: role access is enforced.
    role = role_or_redirect(request, {"nursery", "operator", "admin"})
    if isinstance(role, RedirectResponse):
        return role
    nurseries = session.exec(select(Nursery).order_by(Nursery.name)).all()
    farms = session.exec(select(Farm).order_by(Farm.name)).all()
    requests = session.exec(select(CompostRequest).order_by(CompostRequest.created_at.desc())).all()
    batches = session.exec(select(Batch).where(Batch.status == "released").order_by(Batch.code)).all()
    if role == "nursery":
        nursery_id = request.state.user.nursery_id
        nurseries = [row for row in nurseries if row.id == nursery_id]
        farms = [row for row in farms if row.nursery_id == nursery_id]
        requests = [row for row in requests if row.nursery_id == nursery_id]
    return page(request, "nurseries.html", nurseries=nurseries, farms=farms, compost_requests=requests, released_batches=batches)


@app.post("/nurseries/add")
def add_nursery(request: Request, name: str = Form(min_length=2, max_length=120), location: str = Form(min_length=2, max_length=200), session: Session = Depends(get_session)):
    # Create one nursery owned by the active operator or admin.
    # Inputs: nursery fields and database session. Return: nursery-page redirect. Errors: role permissions are enforced.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "create_batch")
    if not name.strip() or not location.strip():
        raise HTTPException(status_code=400, detail="Enter a nursery name and location.")
    nursery = Nursery(name=name.strip(), location=location.strip(), created_by=user.email)
    session.add(nursery)
    session.commit()
    publish_change(user.email, "NurseryCreated", f"Created nursery {nursery.name}.")
    set_message(request, "Nursery saved.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/farms/add")
def add_farm(request: Request, name: str = Form(min_length=2, max_length=120), location: str = Form(min_length=2, max_length=200), nursery_id: int = Form(gt=0), session: Session = Depends(get_session)):
    # Create a farm under an existing nursery for the active operator or admin.
    # Inputs: farm fields, parent ID, and session. Return: nursery-page redirect. Errors: invalid nursery is 404.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "create_batch")
    if not name.strip() or not location.strip():
        raise HTTPException(status_code=400, detail="Enter a farm name and location.")
    if session.get(Nursery, nursery_id) is None:
        raise HTTPException(status_code=404, detail="Nursery was not found.")
    farm = Farm(name=name.strip(), location=location.strip(), nursery_id=nursery_id, created_by=user.email)
    session.add(farm)
    session.commit()
    publish_change(user.email, "FarmCreated", f"Created farm {farm.name}.")
    set_message(request, "Farm saved.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/nurseries/{nursery_id}/edit")
def edit_nursery(request: Request, nursery_id: int, name: str = Form(min_length=2, max_length=120), location: str = Form(min_length=2, max_length=200), session: Session = Depends(get_session)):
    # Update an owned nursery or any nursery as admin.
    # Inputs: nursery ID, edited fields, and session. Return: nursery redirect. Errors: unauthorized edits are 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    nursery = session.get(Nursery, nursery_id)
    if nursery is None:
        raise HTTPException(status_code=404, detail="Nursery was not found.")
    require_record_owner(user, nursery.created_by)
    if not name.strip() or not location.strip():
        raise HTTPException(status_code=400, detail="Enter a nursery name and location.")
    nursery.name, nursery.location = name.strip(), location.strip()
    session.add(nursery)
    session.commit()
    publish_change(user.email, "NurseryEdited", f"Updated nursery {nursery.name}.")
    set_message(request, "Nursery updated.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/nurseries/{nursery_id}/delete")
def delete_nursery(request: Request, nursery_id: int, session: Session = Depends(get_session)):
    # Delete an owned nursery only when no farm, request, or account refers to it.
    # Inputs: nursery ID and session. Return: nursery redirect. Errors: owner denial is 403; dependencies are 409.
    user = getattr(request, "state", None)
    user = getattr(user, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    nursery = session.get(Nursery, nursery_id)
    if nursery is None:
        raise HTTPException(status_code=404, detail="Nursery was not found.")
    require_record_owner(user, nursery.created_by)
    if session.exec(select(Farm).where(Farm.nursery_id == nursery_id)).first() or session.exec(select(CompostRequest).where(CompostRequest.nursery_id == nursery_id)).first() or session.exec(select(User).where(User.nursery_id == nursery_id)).first():
        raise HTTPException(status_code=409, detail="A nursery with farms, requests, or accounts cannot be deleted.")
    name = nursery.name
    session.delete(nursery)
    session.commit()
    publish_change(user.email, "NurseryDeleted", f"Deleted nursery {name}.")
    set_message(request, "Nursery deleted.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/farms/{farm_id}/edit")
def edit_farm(request: Request, farm_id: int, name: str = Form(min_length=2, max_length=120), location: str = Form(min_length=2, max_length=200), session: Session = Depends(get_session)):
    # Update an owned farm or any farm as administrator.
    # Inputs: farm ID, new name/location, and session. Return: nursery redirect. Errors: owner denial is 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    farm = session.get(Farm, farm_id)
    if farm is None:
        raise HTTPException(status_code=404, detail="Farm was not found.")
    require_record_owner(user, farm.created_by)
    if not name.strip() or not location.strip():
        raise HTTPException(status_code=400, detail="Enter a farm name and location.")
    farm.name, farm.location = name.strip(), location.strip()
    session.add(farm)
    session.commit()
    publish_change(user.email, "FarmEdited", f"Updated farm {farm.name}.")
    set_message(request, "Farm updated.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/farms/{farm_id}/delete")
def delete_farm(request: Request, farm_id: int, session: Session = Depends(get_session)):
    # Delete an owned farm or any farm as administrator.
    # Inputs: request, farm ID, and session. Return: nursery redirect. Errors: owner denial is 403.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    farm = session.get(Farm, farm_id)
    if farm is None:
        raise HTTPException(status_code=404, detail="Farm was not found.")
    require_record_owner(user, farm.created_by)
    name = farm.name
    session.delete(farm)
    session.commit()
    publish_change(user.email, "FarmDeleted", f"Deleted farm {name}.")
    set_message(request, "Farm deleted.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/nurseries/request")
def request_compost(request: Request, nursery_id: int = Form(gt=0), session: Session = Depends(get_session)):
    # Create a compost request for the signed-in nursery account.
    # Inputs: request, nursery ID, and session. Return: nursery redirect. Errors: user/nursery mismatch is 403/404.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "request_compost")
    nursery = session.get(Nursery, nursery_id)
    if nursery is None:
        raise HTTPException(status_code=404, detail="Nursery was not found.")
    if user.nursery_id is None or user.nursery_id != nursery_id:
        raise HTTPException(status_code=403, detail="You can only request compost for your nursery.")
    request_row = CompostRequest(nursery_id=nursery_id, created_by=user.email)
    session.add(request_row)
    session.commit()
    publish_change(user.email, "CompostRequested", f"Nursery {nursery.name} requested compost.")
    set_message(request, "Compost request submitted.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/nurseries/allocate")
def allocate_compost(request: Request, request_id: int = Form(gt=0), batch_code: str = Form(min_length=2, max_length=40), session: Session = Depends(get_session)):
    # Allocate only a released batch to an existing nursery request.
    # Inputs: request ID, batch code, and session. Return: nursery redirect. Errors: role/state errors are explicit.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "confirm_delivery")
    row = session.get(CompostRequest, request_id)
    batch = session.exec(select(Batch).where(Batch.code == batch_code.strip().upper())).first()
    if row is None or batch is None or row.status != "requested" or batch.status != "released":
        raise HTTPException(status_code=409, detail="Choose a pending request and a released batch.")
    row.batch_code, row.status = batch.code, "allocated"
    session.add(row)
    session.commit()
    publish_change(user.email, "AllocationConfirmed", f"Allocated batch {batch.code} to nursery request {row.id}.")
    set_message(request, "Compost allocation confirmed.", "success")
    return RedirectResponse("/nurseries", status_code=303)


@app.post("/nurseries/{request_id}/deliver")
def confirm_delivery(request: Request, request_id: int, session: Session = Depends(get_session)):
    # Confirm delivery for an allocated request belonging to the signed-in nursery.
    # Inputs: request ID and session. Return: nursery redirect. Errors: wrong role/state is 403/409.
    user = getattr(request.state, "user", None)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    request_permission(user, "confirm_delivery")
    if user.role not in {"nursery", "admin"}:
        raise HTTPException(status_code=403, detail="You do not have permission to do this.")
    if user.role == "nursery" and user.nursery_id is None:
        raise HTTPException(status_code=403, detail="You can only confirm delivery to your nursery.")
    row = session.get(CompostRequest, request_id)
    if row is None or row.status != "allocated":
        raise HTTPException(status_code=409, detail="Only an allocated compost request can be delivered.")
    if user.role == "nursery" and user.nursery_id != row.nursery_id:
        raise HTTPException(status_code=403, detail="You can only confirm delivery to your nursery.")
    row.status = "delivered"
    session.add(row)
    session.commit()
    publish_change(user.email, "DeliveryConfirmed", f"Nursery request {row.id} received batch {row.batch_code}.")
    set_message(request, "Delivery confirmed.", "success")
    return RedirectResponse("/nurseries", status_code=303)
