# Purpose: Validate account input, hash passwords, and centralize role permissions.
# Depends on: hashlib, hmac, and secrets from Python.
# Called by: database.py, main.py, and tests.

import hashlib
import hmac
import re
import secrets

ALLOWED_WORKING_ROLES = ("kitchen", "assessor", "operator", "recipient", "nursery", "general")
PRIVACY_REPORT_CATEGORIES = {
    "privacy_question": "Privacy question",
    "data_request": "Access, correction, or deletion request",
    "security_concern": "Security concern",
    "other": "Other",
}
ALL_PERMISSIONS = {
    "view_dashboard", "record_waste", "offer_donation", "confirm_kitchen_safety",
    "confirm_recipient_safety", "view_stale", "assess_stale", "create_batch",
    "add_waste_to_batch", "record_lab_result", "release_batch", "request_compost",
    "confirm_delivery", "view_sensors", "view_activity", "manage_users",
    "manage_settings", "edit_own_record", "edit_any_record", "delete_any_record",
}
ROLE_PERMISSIONS = {
    "admin": set(ALL_PERMISSIONS),
    "general": {"view_dashboard"},
    "kitchen": {"view_dashboard", "record_waste", "offer_donation", "confirm_kitchen_safety", "view_sensors", "view_activity", "edit_own_record"},
    "assessor": {"view_dashboard", "view_stale", "assess_stale", "edit_own_record"},
    "operator": {"view_dashboard", "create_batch", "add_waste_to_batch", "record_lab_result", "release_batch", "confirm_delivery", "view_sensors", "view_activity", "edit_own_record"},
    "recipient": {"view_dashboard", "confirm_recipient_safety", "edit_own_record"},
    "nursery": {"view_dashboard", "request_compost", "confirm_delivery", "edit_own_record"},
}


def allowed_working_roles() -> list[str]:
    # Return the single permitted non-admin role list for forms and route validation.
    # Inputs: none. Return: a new list of role values. Errors: none.
    return list(ALLOWED_WORKING_ROLES)


def clean_email(email: str) -> str:
    # Strip surrounding spaces and lowercase an email address for storage and lookup.
    # Inputs: submitted email text. Return: normalized email. Errors: TypeError for non-text input.
    return email.strip().lower()


def valid_email(email: str) -> bool:
    # Check the app's simple email format and maximum storage length.
    # Inputs: submitted email text. Return: True for one @ and a dotted domain. Errors: none.
    cleaned = clean_email(email)
    if len(cleaned) < 5 or len(cleaned) > 254 or cleaned.count("@") != 1:
        return False
    local, domain = cleaned.split("@")
    if not local or not domain or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return False
    return bool(re.fullmatch(r"[^\s@]+", local) and re.fullmatch(r"[^\s@]+", domain))


def valid_display_name(name: str) -> bool:
    # Check display-name length after trimming surrounding whitespace.
    # Inputs: submitted name. Return: True for 2 to 60 characters. Errors: none.
    return 2 <= len(name.strip()) <= 60


def valid_privacy_report(category: str, details: str) -> bool:
    # Require a known category and a concise, non-empty report description.
    # Inputs: submitted category and report text. Return: True when both are valid. Errors: none.
    return category in PRIVACY_REPORT_CATEGORIES and 10 <= len(details.strip()) <= 3000


def valid_password(password: str) -> bool:
    # Check the minimum password length used by signup and password changes.
    # Inputs: password text. Return: True at eight or more characters. Errors: none.
    return len(password) >= 8


def profile_image_extension(content: bytes) -> str | None:
    # Identify supported raster uploads from their file signatures, not client filenames.
    # Input: uploaded bytes. Return: png, jpg, or webp extension, otherwise None. Errors: none.
    if content.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10))):
        return ".png"
    if content.startswith(bytes((255, 216, 255))):
        return ".jpg"
    if len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return ".webp"
    return None


def can_do(user, permission: str) -> bool:
    # Check whether a loaded user has one named permission.
    # Inputs: user row or None and permission name. Return: True when allowed. Errors: none.
    if user is None:
        return False
    if user.role == "admin":
        return True
    return permission in ROLE_PERMISSIONS.get(user.role, set())


def hash_password(password: str) -> str:
    # Create a unique salted PBKDF2 hash for one password.
    # Input: plain-text password. Return: algorithm, salt, and hash string. Errors: TypeError for non-text input.
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 200_000)
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def check_password(password: str, stored_hash: str) -> bool:
    # Compare a submitted password with its stored salted hash.
    # Inputs: submitted password and stored hash. Return: match boolean. Errors: malformed hashes return False.
    try:
        algorithm, salt, expected = stored_hash.split("$", 2)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 200_000).hex()
        return hmac.compare_digest(actual, expected)
    except (AttributeError, ValueError):
        return False
