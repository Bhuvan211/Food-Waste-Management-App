# Food Waste Management

A college-kitchen operations prototype built with FastAPI, Jinja2, HTMX, Bootstrap 5, Bootstrap Icons, Chart.js, SQLModel, PostgreSQL, and Redis. Docker Compose runs the API, event worker, database, Redis, and sensor simulator. People record and assess food, confirm donation safety, manage compost batches, review laboratory results, and confirm nursery deliveries. Sensor readings report process conditions only; laboratory results and operator approval control compost release.

## Setup

1. Copy `.env.example` to `.env`.
2. In `.env`, set a unique `SESSION_SECRET`, `DEVICE_KEY`, `ADMIN_EMAIL`, and strong `ADMIN_PASSWORD`. Keep `.env` private; never commit it or share the admin password.
3. Keep `SEED_DEMO=false` for an admin-only initial setup. Set it to `true` only for an isolated demonstration; seeded users share the documented demo password shown on the login page while demo mode is enabled.
4. Build and start the services, then check their state:

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose ps
docker compose logs backend
```

Open http://127.0.0.1:8000 and sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from the private `.env`. New users can select Sign up on the sign-in page and create a general account, then choose a working role. The backend logs account creation but never logs passwords. Change the admin password after first login using Profile.

Normal startup creates missing tables and default sensor settings without dropping data. PostgreSQL uses the project-specific named volume `food_waste_postgres_data`.

## Roles and permissions

| Role | Main capabilities |
|---|---|
| admin | All pages and actions, user accounts, settings, and cross-user Activity |
| kitchen | Record fresh, stale, and organic items; offer donations; confirm kitchen safety; view sensors and own Activity |
| assessor | Review stale items and record compost or rejected decisions with notes |
| operator | Create batches, add eligible waste, save lab results, approve release, allocate released compost, and view sensors |
| recipient | View donations assigned to their registered organisation; confirm recipient safety and pickup |
| nursery | View released batches, request compost for its assigned nursery, and confirm delivery |
| general | Dashboard, Profile, and logout until a working role is selected |

A signed-in general user chooses a working role after signup. The signup page remains available to signed-out new users after the first account exists; duplicate emails are rejected. Any non-admin user can change their working role later from Profile; the same role list is used in both forms.
The admin role is provisioned only for the account matching `ADMIN_EMAIL` and `ADMIN_PASSWORD`; on startup, any other admin-role accounts are deleted, while their existing operational records remain. User-management forms and routes cannot grant admin to another account. If both admin environment values are absent, startup removes admin roles rather than deleting accounts; restore the configured values to provision the administrator and remove other admin accounts. Sidebar links are filtered by permission, and the server checks every protected route and action. Every signed-in user, including the configured administrator, can update their profile photo and change their own password from Profile.

## Privacy and security reports

Signed-in users can use **Privacy & security** to submit a privacy question, an access/correction/deletion request, or a security concern. The form stores the selected category, report text, submission time, and the signed-in account email; it does not ask users to enter separate contact details. Only the configured administrator can view the latest 100 reports. Do not include passwords, reset codes, or other credentials. Submitting a request does not automatically export, correct, or delete account data; an administrator must review and handle it.

## Ownership and administration

Working-role users can edit or delete only records they created. Administrators can edit or delete any record. Deletes require confirmation and write Activity history. Admin tools include account creation, role changes, activation/deactivation, temporary password resets, sensor thresholds, and Activity filters/CSV export. A user with a temporary password must change it before opening other pages. Admins cannot deactivate or demote themselves, or reset their own password from Users; use Profile to change your own password. Every signed-in role can change its own password from Profile using the current password. Forgotten-password resets can only be initiated by an administrator pressing Reset password on the same row as the target user's email in Users; no reset link on the sign-in page starts a reset. The admin privately shares the one-time code shown once, then the user enters their email, code, and new password at `/reset-password`. Reset changes only the password hash, reset flag, and password-change timestamp on the existing account; it does not delete or recreate the user, change their email or role, or alter any food, compost, nursery, or activity records linked to that email. Profile photo uploads accept PNG, JPEG, or WebP files up to 2 MB; each user can update only their own photo, and uploads persist in the ignored `backend/uploads/` directory through the backend Compose bind mount.




## Sensor data and Activity

`POST /api/sensor/readings` accepts `batch_code`, `temperature_c`, `moisture_pct`, and a timezone-aware `timestamp`, with the configured `X-Device-Key` header. The simulator posts every 30 seconds by default. Threshold violations and sensor outages create Alerts; offline alerts are emitted once per outage and marked restored after readings resume. Settings control temperature, moisture, and offline intervals. Redis carries change events to the worker, which writes Activity rows without password values or hashes.

Check service output with:

```powershell
docker compose logs worker
docker compose logs simulator
```

## Reset database

**Destructive:** the first clean build may remove this app's database volume and all data. `docker compose down -v` is intentionally documented here; it removes the project-specific `food_waste_postgres_data` volume, not unrelated project volumes.

```powershell
docker compose down -v
docker compose up -d --build
```

For an intentional reset while services are available, use the confirmation-protected script and type `RESET` when prompted:

```powershell
docker compose run --rm backend python reset_db.py
```

## Tests

Run the built-in `unittest` suite:

```powershell
docker compose run --rm backend python -m unittest discover -s /app/tests -v
```

## Android app

The native Android WebView wrapper is in `android/` and loads this same app; accounts and data remain on the server. Build the debug APK using Java 17 and Android SDK Platform 35 (install the Android SDK Build-Tools 34.0.0 if Android Gradle requests it):

```powershell
cd android
.\gradlew.bat assembleDebug
```

The APK is at `android/app/build/outputs/apk/debug/app-debug.apk`. Install it with `adb install -r android/app/build/outputs/apk/debug/app-debug.apk`, or copy it to an Android device and open it. The app opens directly to the configured server `http://192.168.0.4:8000`, so no address entry is needed on first launch. It rejects `127.0.0.1` and `localhost`, which refer to the phone itself, and replaces a saved loopback address when this app update is installed. Keep the computer and phone on the same trusted Wi-Fi, and allow port 8000 through the computer firewall. This private address can change if the router assigns the computer a new IP; use the in-app Server button to update it. HTTP does not encrypt credentials or traffic; use only trusted Wi-Fi. Use HTTPS for production.

## Phone access on the same Wi-Fi

Use `ipconfig` to find the computer's LAN IP, then open `http://<computer-LAN-IP>:8000` on a phone connected to the same trusted Wi-Fi. Do not expose this prototype on an untrusted network. Plain HTTP does not provide a secure context for service-worker installation on many mobile browsers; use HTTPS for production deployment.

## Look and feel

The interface uses deep green (`#1f6f54`) and ink (`#14201b`) with vivid lime (`#b7e36b`), warm amber (`#f6b73c`), and a light mint page background (`#eef7f1`). Shared styles live in `frontend/static/css/style.css`; Jinja layouts and page-header/splash partials live in `frontend/templates/`. Bootstrap 5, Bootstrap Icons, HTMX, and Chart.js are vendored under `frontend/static/` with no CDN links.

The splash appears once per browser session, has a keyboard-reachable Skip control, closes after about two seconds, and is removed from the DOM. It is omitted again on reloads in the same session by `sessionStorage`. Success and error toast notifications automatically disappear after five seconds and can also be closed manually. Cards reveal gently as they enter the viewport; cards, buttons, and the profile pill get subtle hover movement. Primary actions have a sheen, tables fade on swaps, and the sensor chart draws over 800 ms. One `prefers-reduced-motion` media rule disables scroll reveals and decorative movement.

Measured text and UI-border contrast:

| Pair | Ratio | Requirement |
|---|---:|---|
| Ink on light mint | 15.34:1 | 4.5:1 text |
| White on deep green | 6.07:1 | 4.5:1 text |
| Ink on lime | 11.35:1 | 4.5:1 text |
| Amber-dark on amber-soft | 7.17:1 | 4.5:1 text |
| Muted on light mint | 5.74:1 | 4.5:1 text |
| Blue on blue-soft | 4.94:1 | 4.5:1 text |
| UI border `#7e9187` on white | 3.34:1 | 3:1 UI border |

## Verification

The clean Docker rebuild produced healthy PostgreSQL, Redis, backend, worker, and simulator services. Python syntax checks passed, and the built-in unittest suite passed 11 tests. Admin, kitchen, assessor, operator, recipient, general, and nursery account views were checked in Chrome at 1280 px and 375 px; authorized layouts showed no horizontal overflow. Kitchen routes outside its role returned 403, administrator routes and CSV export returned 200, admin self-deactivation/reset returned 409, and a temporary-password account was blocked until a new password was saved.