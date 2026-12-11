# AGRI-AI cleanup report — 2026-12-06

This is a **cleaned copy** of the uploaded `AGRI-AI-WEB-main.zip`. The original upload and local machine were **not** modified. The clean ZIP is intended to be reviewed and copied into the EXISTING project, never as a new second Docker project.

## Modified
- `README.md`: completely rewritten as the single cold-start, two-laptop/one-laptop, real MQTT, safe actuator, Wi-Fi change, and shutdown guide.
- `compose.mqtt.yml`: removed fixed `192.168.1.39` host binding; uses `${AGRI_MQTT_BIND_IP:-127.0.0.1}` instead.
- `.gitignore`: added MQTT backup/secret patterns.

## Added
- `DEMO_REAL_START.ps1`: detects active LAN interface at every start, checks local private-file prerequisites, confirms selected address and starts the full six-service stack, recreating MQTT for a changed IP.
- `DEMO_REAL_START.cmd`: clickable wrapper (process-scoped PowerShell bypass).
- `DEMO_REAL_STOP.cmd`: safely stops all six services without deleting volumes.
- `CLEANUP_REPORT.md`: this report.

## Moved
- `DEVICE_PROTOCOL.md` → `docs/DEVICE_PROTOCOL.md`.
- `MQTT_PROTOCOL_v0.11.0.md` → `docs/MQTT_PROTOCOL_v0.11.0.md`.

## Excluded as obsolete/redundant from the CLEAN distribution
- `README_SIMPLE.md` — old release/startup documentation superseded by README.md.
- `README_START_v0.11.0.md` — old release/startup documentation superseded by README.md.
- `TEAM_SETUP_README.md` — old release/startup documentation superseded by README.md.
- `DEMO_v0.11.0.md` — old release/startup documentation superseded by README.md.
- `MQTT_STAGE1_SETUP.md` — old release/startup documentation superseded by README.md.
- `INSTALL_FRESHNESS.md` — old release/startup documentation superseded by README.md.
- `INSTALL_SESSION_GATEWAY_FIX.md` — old release/startup documentation superseded by README.md.
- `INSTALL_AND_CHANGELOG.md` — old release/startup documentation superseded by README.md.
- `CHANGELOG_SESSION_GATEWAY_FIX.md` — old release/startup documentation superseded by README.md.
- `CHANGELOG_FRESHNESS.md` — old release/startup documentation superseded by README.md.
- `static/mqtt-debug.html` — unreferenced HTML file; legacy `/mqtt-debug` URL in `page_routes.py` instead renders `static/operations.html`. **The URL compatibility route is kept**.
- `mqtt/config/acl.bak` — local backup snapshot, not source configuration.

## Sensitive file deliberately excluded
- `.env` **WAS PRESENT in the uploaded ZIP**. It is excluded from this distribution. **If the uploaded ZIP was shared publicly or uploaded to GitHub, consider those credentials exposed, rotate the affected secrets, and inspect repository history.** Avoid repeating this exposure.
- `mqtt/config/passwords`, `mqtt/private/*` were not in the provided ZIP; the clean ZIP continues to omit them. Never distribute them or overwrite local copies.

## Intentionally retained
- All Python application and worker source, JavaScript/CSS, active routes and legacy page HTML files still mapped by `page_routes.py`, Docker files, database migrations and rollback SQL, tests, simulation tooling, and MQTT ACL.
- Historical `CHANGELOG_v0.11.8.md` is retained for release history; older patch changelogs were excluded from the clean root.
- v0.6.3 24-position floor plan and database schema/data are untouched.

## Apply to EXISTING project — safe procedure
1. Make a full source backup of `D:\classies\DOAN\AGRI-AI-WEB` (store it outside the repo). Back up PostgreSQL separately if you will run migrations. **Never run `down -v`**.
2. Extract the clean ZIP to a temporary folder for inspection. **Do not replace your whole project folder blindly**; ZIP intentionally contains no `.env` or private files.
3. Copy `README.md`, `compose.mqtt.yml`, `.gitignore`, `DEMO_REAL_START.ps1`, `DEMO_REAL_START.cmd`, `DEMO_REAL_STOP.cmd`, `CLEANUP_REPORT.md`, and `docs/` into their respective paths. No other application code needs replacing for this documentation cleanup.
4. Check code/docs references and Git changes, then remove old root docs listed above and `static/mqtt-debug.html` only if you agree with the cleanup; archive old docs separately outside repo if needed. Do not delete any migration or live credentials.
5. Verify `git status`, `git ls-files .env mqtt/private mqtt/config/passwords`, and `docker compose ... config --quiet`; only then commit/push.

## Validation
- Static checks: ZIP integrity, Python syntax, links and references to moved docs, source file retention, missing secrets. No hardware or live PostgreSQL test was executed here.
- The new PowerShell launcher could not be executed on this Linux sandbox; run it once on your Windows 11 laptop before relying on it for teacher demo.
