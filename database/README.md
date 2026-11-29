# Database tables and reset

`init.sql` creates the PostgreSQL application role and database on the first container start. The backend uses SQLModel to create missing application tables and default sensor settings; normal startup does not drop existing data.

| Table | What it stores |
|---|---|
| `user` | Email, PBKDF2 password hash, working role, display name, account state, and optional organisation/nursery association. |
| `recipientorganisation` | Recipient name, registration status, and contact detail. |
| `foodrecord` | Kind, item, amount, notes, status, owner, donation confirmations, organisation, and batch link. |
| `batch` | Unique compost batch code, status, and creator email. |
| `labresult` | Batch lab measurements, pass/fail result, creator, and timestamp. |
| `sensorreading` | Batch temperature/moisture samples with a compound batch/time index. |
| `nursery`, `farm`, `compostrequest` | Nursery and farm locations plus allocation/delivery workflow state. |
| `settings` | Sensor warning ranges and offline interval. |
| `alert` | Open sensor threshold or outage alerts and their acknowledgement time. |
| `activity` | Actor email, action, detail, and time written by the Redis worker. |

For an intentional reset while services are available, run `docker compose run --rm backend python reset_db.py` and type `RESET` at the prompt. The script drops and recreates application tables only after that confirmation.

For a clean local rebuild, `docker compose down -v` removes the project-specific `food_waste_postgres_data` volume and all data in it. Run it only when that destructive reset is intended, then rebuild with `docker compose up -d --build`.
