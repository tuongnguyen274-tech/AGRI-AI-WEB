# AGRI-AI — Session Cookie + Continuous Gateway Fix

Scope: narrow patch for the uploaded `AGRI-AI-WEB(4).zip`, tested on 2026-12-05. No existing database rows/volumes are deleted. This patch does not change MQTT protocols, physical actuator control, or the v0.6.3 floor-plan fixture.

## Changed files

- `database.py` — adds `auth_sessions` table for revocable server-side sessions. Existing tables stay intact.
- `app.py` — changes `agri_session` from 7-day persistent cookie to a browser-session cookie (no `Expires`/`Max-Age`), with random per-login session ID hashed in the DB. Protected APIs reject revoked sessions. Logout deletes the server-side session and expires the cookie. Existing pre-patch sessions will need to log in again.
- `gateway.py` — adds `gateway_worker_status` heartbeat table. Existing measurement and rollup tables stay intact.
- `gateway_worker.py` — writes a heartbeat, loads enabled simulator greenhouses from DB on every cycle, locks each `gateway_configs` row before checking the interval, and generates only when due; one-second poll resolution supports the 5-second interval. Retains error logging and daily rollup code.
- `gateway_api.py` — returns `worker_healthy` and `worker_last_seen_at` in `GET /gateway`, and locks the simulator configuration for manual samples, to serialize against the worker.
- `static/js/gateway_ui.js` — shows a truthful worker-offline warning when enabled but the worker heartbeat is stale; polls backend worker status every 10 seconds without resetting fields being edited. Generates a separate one-shot manual sample only on explicit button press.
- `START_DEMO.ps1` — adds a visible `gateway` logs window to the demo launcher.
- `tests/test_session_gateway_continuity.py` — targeted SQLite auth/gateway regression.
- `tests/test_gateway_60_seconds.py` — 60-second 5-second cadence integration check on isolated SQLite DB.

## Confirmed test results (in this execution environment)

- `python tests/test_session_gateway_continuity.py`: **PASS** — session cookie contains `HttpOnly`, `SameSite=Lax`, has no `Max-Age`/`Expires`; logout revokes stolen/remembered cookie; new login works; active status heartbeat, enable/disable, interval changes, repeated worker calls, cross-account API denial.
- `python tests/test_gateway_60_seconds.py`: **PASS** — 12 actual generated batches in a 60-second run on isolated SQLite database, fresh final measurements, sample timestamps change.
- `PYTHONPATH=. pytest -q tests/test_alert_view_current.py tests/test_operations_v11.py tests/test_site_navigation.py tests/test_session_gateway_continuity.py`: **14 passed**.
- `python tests/test_permanent_simulator.py`, `python tests/test_default_thresholds.py`, `python tests/test_growth_tracker.py`, `python tests/test_growth_delete.py`: **PASS**.
- `python -m compileall` on changed Python modules, `node --check static/js/gateway_ui.js`: **PASS**.

## Not verified here

- Docker/real PostgreSQL behavior, especially row-lock concurrency with multiple running gateway replicas; those services were not available in this execution environment.
- Full browser close/open for 60 seconds, refresh, session restore, and actual Docker gateway restart (manual validation required on your PC).
- Physical MQTT unchanged and not tested. One existing `test_telemetry.py` could not run because `paho-mqtt` was unavailable in this execution environment.
- The browser can restore session cookies using the “restore previous session” option. Browser-session cookies normally expire when the browser closes, but browsers do not universally guarantee this. Stronger guaranteed close-detection cannot be implemented reliably by web servers alone.

## New tables

`auth_sessions` and `gateway_worker_status` are added automatically by existing `init_db()` (`Base.metadata.create_all`) when the rebuilt web service starts. No destructive migration. Back up your database before deploying if it contains important records. Do not run `docker compose down -v`.

## Operational note

Continuous simulation requires the **gateway Docker service** to be running. Starting only `web` will not generate ongoing readings. The UI now reports this failure instead of incorrectly saying Running. Use the full stack compose command from the installation guide.
