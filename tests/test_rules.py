# Purpose: Check compost, release, stale-food, donation, and sensor rules.
# Depends on: Python's built-in unittest module and backend.rules.
# Called by: python -m unittest discover -s tests -v in the backend container.

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from rules import (
    compost_waste_allowed,
    donation_confirmed,
    lab_result_passes,
    release_allowed,
    release_role_allowed,
    sensor_warning,
    stale_status_allowed,
)
from security import (
    ALL_PERMISSIONS,
    ROLE_PERMISSIONS,
    allowed_working_roles,
    can_do,
    check_password,
    clean_email,
    hash_password,
    profile_image_extension,
    valid_email,
    valid_privacy_report,
)


class RuleTests(unittest.TestCase):
    # Check that laboratory values at and beyond each boundary are classified correctly.
    def test_lab_result_pass_and_fail(self):
        # Accept values exactly at inclusive limits and below the strict C:N limit.
        self.assertTrue(lab_result_passes(25, 19.9, 6, 6))
        self.assertFalse(lab_result_passes(25.1, 19, 7, 5))
        self.assertFalse(lab_result_passes(20, 20, 7, 5))
        self.assertFalse(lab_result_passes(20, 19, 8.1, 5))
        self.assertFalse(lab_result_passes(20, 19, 7, 6.1))

    # Check that a batch release needs both required approvals.
    def test_release_requires_lab_and_operator(self):
        # Reject each missing condition and accept only when both are true.
        self.assertFalse(release_allowed(False, True))
        self.assertFalse(release_allowed(True, False))
        self.assertTrue(release_allowed(True, True))

    # Check that stale-food decisions exclude every value outside the two allowed choices.
    def test_stale_status(self):
        # Test both accepted decisions and one disallowed decision.
        self.assertTrue(stale_status_allowed("compost"))
        self.assertTrue(stale_status_allowed("rejected"))
        self.assertFalse(stale_status_allowed("feed"))

    # Check that both donation checkboxes are mandatory.
    def test_donation_needs_both_checkboxes(self):
        # Test each missing confirmation before the successful pair.
        self.assertFalse(donation_confirmed(False, True))
        self.assertFalse(donation_confirmed(True, False))
        self.assertTrue(donation_confirmed(True, True))

    # Check that only unassigned organic and compost-approved stale food enter batches.
    def test_compost_waste_eligibility(self):
        self.assertTrue(compost_waste_allowed("organic", "unassigned", None))
        self.assertTrue(compost_waste_allowed("stale", "compost", None))
        self.assertFalse(compost_waste_allowed("stale", "pending_assessment", None))
        self.assertFalse(compost_waste_allowed("stale", "rejected", None))
        self.assertFalse(compost_waste_allowed("organic", "unassigned", "COMPOST-001"))
        self.assertFalse(compost_waste_allowed("fresh", "awaiting_donation", None))

    # Check warnings at both low and high sensor limits.
    def test_sensor_out_of_range(self):
        # Keep boundary values inside range and report values outside it.
        self.assertIsNone(sensor_warning(10, 30))
        self.assertIsNone(sensor_warning(65, 60))
        self.assertIn("Temperature", sensor_warning(66, 45))
        self.assertIn("Moisture", sensor_warning(40, 29))

    # Check that only operators and admins can pass the role gate used by the release route.
    def test_wrong_role_cannot_release(self):
        # The route calls this same helper before checking lab and checkbox conditions.
        self.assertFalse(release_role_allowed("kitchen"))
        self.assertTrue(release_role_allowed("operator"))

    # Check admin's complete access and the exact six self-service role choices.
    def test_role_permissions_and_working_role_list(self):
        # A small account object keeps this helper test independent of a database.
        class Account:
            def __init__(self, role):
                self.role = role

        admin = Account("admin")
        for permission in ALL_PERMISSIONS:
            self.assertTrue(can_do(admin, permission))
        self.assertEqual(allowed_working_roles(), ["kitchen", "assessor", "operator", "recipient", "nursery", "general"])
        self.assertEqual(ROLE_PERMISSIONS["general"], {"view_dashboard"})
        for role in ["admin", *allowed_working_roles()]:
            self.assertTrue(can_do(Account(role), "view_dashboard"), role)

    # Check that working roles cannot use permissions outside their role definition.
    def test_working_roles_are_denied_unassigned_permissions(self):
        # Each role is checked against one permission that belongs only to administrators.
        class Account:
            def __init__(self, role):
                self.role = role

        for role in allowed_working_roles():
            self.assertFalse(can_do(Account(role), "manage_users"), role)

    # Check email normalization and the documented simple email requirements.
    def test_email_cleaning_and_validation(self):
        # Accept a trimmed mixed-case address and reject malformed domains or multiple at signs.
        self.assertEqual(clean_email("  User@Example.ORG "), "user@example.org")
        self.assertTrue(valid_email("user@example.org"))
        self.assertFalse(valid_email("a@b"))
        self.assertFalse(valid_email("a@@example.org"))
        self.assertFalse(valid_email("user@.example.org"))
        self.assertTrue(valid_email(" User@Example.org "))

    # Check that privacy reports accept only known categories and bounded descriptions.
    def test_privacy_report_validation(self):
        self.assertTrue(valid_privacy_report("security_concern", "I noticed an unexpected sign-in."))
        self.assertFalse(valid_privacy_report("unknown", "I noticed an unexpected sign-in."))
        self.assertFalse(valid_privacy_report("privacy_question", "  too short  "))
        self.assertFalse(valid_privacy_report("data_request", "x" * 3001))

    # Check profile-photo types are determined by raster signatures rather than filenames.
    def test_profile_photo_signature_validation(self):
        self.assertEqual(profile_image_extension(bytes((137, 80, 78, 71, 13, 10, 26, 10)) + b"image"), ".png")
        self.assertEqual(profile_image_extension(bytes((255, 216, 255)) + b"image"), ".jpg")
        self.assertEqual(profile_image_extension(b"RIFF1234WEBPimage"), ".webp")
        self.assertIsNone(profile_image_extension(b"<svg></svg>"))
        self.assertIsNone(profile_image_extension(b""))

    # Check PBKDF2 hashes verify the original password but not a different one.
    def test_password_hash_verification(self):
        # The stored value must be a hash and should never equal the supplied password.
        password_hash = hash_password("sample-password")
        self.assertNotEqual(password_hash, "sample-password")
        self.assertTrue(check_password("sample-password", password_hash))
        self.assertFalse(check_password("another-password", password_hash))


if __name__ == "__main__":
    # Allow this file to run directly during local development.
    unittest.main()
