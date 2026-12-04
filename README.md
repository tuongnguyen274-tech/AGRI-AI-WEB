# AGRI-AI Web

**Start here:** `README_SIMPLE.md` explains the simplified five-section website, which files to edit, and the daily startup command. For v0.11.2 installation, see `UPDATE_v0.11.2.md`.

---

> **v0.11.0 startup:** See [`README_START_v0.11.0.md`](README_START_v0.11.0.md) for daily Docker startup, MQTT debug/virtual hardware, command worker and PowerShell instructions. See [`UPDATE_v0.11.0.md`](UPDATE_v0.11.0.md) before applying migration 006. Do not overwrite `.env`, device keys, or PostgreSQL data.

# AGRI-AI — cloud-ready starter

Responsive homepage based on the supplied AGRI-AI mockup. Includes sign up, login, logout, current user name/avatar, protected multi-greenhouse selection, create/delete greenhouse, account view, help page, and overview placeholders. No fabricated sensor measurements.

## Run locally (Docker + PostgreSQL)
1. Install Docker Desktop.
2. Copy `.env.example` to `.env` and **replace both values with strong secrets**.
3. Run `docker compose up --build -d`.
4. Open http://localhost:8000.
5. Stop with `docker compose down` (keeps the database volume).

## Run without Docker (SQLite for development)
```
python -m pip install -r requirements.txt
uvicorn app:app --reload
```
Open http://127.0.0.1:8000. No env file is required for local development.

## Cloud deployment
Deploy the same Docker image to a container provider (e.g. Render, Railway, Fly.io, or an AWS service). Provision **managed PostgreSQL** separately, set `DATABASE_URL`, `SECRET_KEY` (32+ random characters), and `ENVIRONMENT=production`; expose port 8000 behind the platform HTTPS endpoint. Never publish PostgreSQL port 5432. Configure backup/restore and use a persistent managed database. The included compose file runs **development** mode, not secure public production mode. When deploying behind a reverse proxy, restrict trusted proxies and ensure TLS/proxy headers are configured correctly before relying on HTTPS cookie detection.

## Current security boundaries
- Passwords hashed with salted scrypt; parameterized SQL via SQLAlchemy.
- HTTP-only, SameSite session cookie, signed and expires after seven days. Secure cookie enforced for production.
- Greenhouse queries are scoped to the authenticated owner.
- Same-origin mutation header and origin check, no permissive CORS, security headers.
- Passwords and DB credentials aren't committed to the image.

**Before a real public launch:** add rate limiting / login throttling, email verification, password reset, CSRF defense hardened for your reverse proxy, account deletion, persistent session revocation, audit logging, monitoring, database migrations (Alembic), automated backups, automated tests and dependency scanning. This starter is not yet production-hardened.

## Suggested next modules
`devices`, `sensor_readings` (time-series), `alerts`, `camera_images`, `vision_results`, `simulations`, `ai_conversations`, `actuator_commands` with explicit device authentication and per-greenhouse authorization. Store camera images in cloud object storage, not the database. IoT ingest via MQTT broker + secure device identity. Never expose pump/light actions directly without permissions and safeguards.


## Database files and editing

- **`database.py`** contains the database URL setup, SQLAlchemy engine/session and all table models (`User`, `Greenhouse`). This is the main file to edit when designing your schema.
- **`app.py`** contains the API endpoints, queries, authentication and business logic.
- **`docker-compose.yml`** defines the PostgreSQL container and its persistent named volume `pgdata`.
- **`.env`** holds your local database password and app secret. Never commit or share this file.

`database.py` runs `create_all()` on startup to create **missing tables only**. Changing or deleting an existing model field does **not** modify an existing PostgreSQL table. For existing installations, use a reviewed SQL migration or add Alembic before schema changes. Back up production data first.

To list the tables in the Docker database:

```bash
docker compose exec db psql -U agri -d agri -c "\dt"
```

To inspect users (do not share password hashes):

```bash
docker compose exec db psql -U agri -d agri -c "SELECT id, name, email FROM users;"
```

Data persists in the Docker `pgdata` volume, not in `database.py`. Do not run `docker compose down -v` unless you intend to delete that data.


## Two sensor-data modules

- `dummy_database.py`: `dummy_sensor_readings` table for UI/demo/test measurements.
- `sensor_database.py`: `sensor_readings` table for real device measurements.
- `database.py`: shared PostgreSQL engine, authentication users, and greenhouses.

These are **two separate tables in the same PostgreSQL database**, not two separate PostgreSQL servers. This keeps accounts and greenhouse ownership consistent while isolating demonstration data from real measurements.

Set `SENSOR_MODE=dummy` in `.env` while developing your UI, or `SENSOR_MODE=real` when real devices are ready, then restart Docker with `docker compose up -d --build`.

Authenticated endpoints:

- `GET /api/greenhouses/{id}/readings` returns the most recent readings from the selected source with explicit `source` and `is_demo` fields.
- `POST /api/greenhouses/{id}/demo-reading` adds a clearly labeled fixed sample in dummy mode only; requires the `x-agri-client: web` header.

**Important:** Real mode does not yet have a device ingestion API. The real data table stays empty until you implement secure sensor ingestion. Do **not** enable a publicly writable endpoint for raw sensor readings without device authentication and input validation.

Changing model fields later requires a database migration (e.g., Alembic); `create_all` only creates missing tables. Do not delete your existing PostgreSQL volume to update schemas.


## Editing the multipage frontend (v0.4.0)

Each page is a normal HTML file inside `static/`:

| URL | Page HTML | Behavior JavaScript |
|---|---|---|
| `/` | `static/index.html` | `static/js/home.js` |
| `/login` | `static/login.html` | `static/js/auth.js` |
| `/register` | `static/register.html` | `static/js/auth.js` |
| `/greenhouses` | `static/greenhouses.html` | `static/js/greenhouses.js` |
| `/greenhouses/1` | `static/greenhouse.html` | `static/js/greenhouse.js` |
| `/profile` | `static/profile.html` | `static/js/profile.js` |
| `/help` | `static/help.html` | Shared `static/js/common.js` |

Change headings, cards, and page text directly in the matching HTML file. Change colors/layout in `static/styles.css`. Change login/API interactions in the relevant `static/js/*.js`. The shared navigation appears on all pages via `static/js/common.js` so username and logout stay in sync. The backend and PostgreSQL are unchanged.

Run `docker compose up --build -d` to rebuild after changes. If your container uses a bind mount for sources, a refresh may be enough, but rebuilding is always safe. Do not use `docker compose down -v` unless you wish to delete saved data.


## v0.6.0 — Try dummy zones/plots without hardware
1. Run `docker compose up --build -d` with your existing `.env` file.
2. Register/login and create or open a greenhouse.
3. Pick **Dummy — simulated greenhouse**, click **Generate / Reset demo zones and plots**.
4. Change the selector to **Real — paired hardware** to view only real device-discovered layout.
5. Pair an ESP32 and ingest data per `DEVICE_PROTOCOL.md` for real mode.

Dummy records live in the `dummy_layouts` and `dummy_sensor_readings` tables; real device layout and measurements live in `zones`, `plots`, and `plot_measurements`. The selector is a browser view choice and does not change the device ingestion pipeline. Demo regeneration updates only dummy layout. No data volumes need to be deleted.

Note: `SENSOR_MODE` in `.env` is still the default for old API clients that omit the `mode` query argument. The dashboard sends an explicit `mode` value.
