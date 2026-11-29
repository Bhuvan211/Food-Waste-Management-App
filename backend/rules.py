# Purpose: Keep compost, donation, stale-food, and sensor rules in simple functions.
# Depends on: Python's standard library only.
# Called by: main.py routes and tests/test_rules.py.


def lab_result_passes(moisture: float, c_n_ratio: float, ph: float, ec: float) -> bool:
    # Check every lab limit and return whether the full result passes.
    # Inputs: measured moisture, C:N ratio, pH, and EC. Return: True when all limits pass.
    # Errors: raises no errors; callers validate numeric form values before calling.
    if moisture > 25:
        return False
    if c_n_ratio >= 20:
        return False
    if ph < 6 or ph > 8:
        return False
    if ec > 6:
        return False
    return True


def release_role_allowed(role: str) -> bool:
    # Allow only operators and admins to release compost batches.
    # Input: the signed-in user's role. Return: True when the role may release.
    # Errors: raises no errors.
    if role == "operator":
        return True
    if role == "admin":
        return True
    return False


def release_allowed(latest_lab_passed: bool, operator_approved: bool) -> bool:
    # Require both a passing latest lab result and an operator's approval.
    # Inputs: the latest result's pass flag and the approval checkbox. Return: True if releasable.
    # Errors: raises no errors.
    if not latest_lab_passed:
        return False
    if not operator_approved:
        return False
    return True


def stale_status_allowed(status: str) -> bool:
    # Accept only the two allowed stale-food decisions.
    # Input: requested status. Return: True for compost or rejected only.
    # Errors: raises no errors.
    if status == "compost":
        return True
    if status == "rejected":
        return True
    return False


def donation_confirmed(kitchen_checked: bool, recipient_checked: bool) -> bool:
    # Require both people to confirm food-safety checks before donation.
    # Inputs: kitchen and recipient checkbox values. Return: True only when both are checked.
    # Errors: raises no errors.
    if not kitchen_checked:
        return False
    if not recipient_checked:
        return False
    return True


def compost_waste_allowed(kind: str, status: str, batch_code: str | None) -> bool:
    # Allow unassigned organic waste or compost-approved stale food to enter a batch once.
    # Inputs: food kind, workflow status, and current batch code. Return: True when eligible.
    # Errors: raises no errors.
    if batch_code is not None:
        return False
    if kind == "organic" and status == "unassigned":
        return True
    if kind == "stale" and status == "compost":
        return True
    return False


def sensor_warning(
    temperature: float,
    moisture: float,
    temperature_low: float = 10,
    temperature_high: float = 65,
    moisture_low: float = 30,
    moisture_high: float = 60,
) -> str | None:
    # Describe readings outside the configured ranges; defaults preserve the original rule.
    # Inputs: readings and four range bounds. Return: warning text or None. Errors: none for numeric values.
    warnings = []
    if temperature < temperature_low or temperature > temperature_high:
        warnings.append(f"Temperature is outside {temperature_low:g} to {temperature_high:g} C.")
    if moisture < moisture_low or moisture > moisture_high:
        warnings.append(f"Moisture is outside {moisture_low:g} to {moisture_high:g} percent.")
    if warnings:
        return " ".join(warnings)
    return None
