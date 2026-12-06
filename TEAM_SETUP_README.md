\# AGRI-AI — Teammate Setup Guide (Windows 11)

**Purpose:** Clone and run your own local AGRI-AI website without receiving anyone else's `.env`, PostgreSQL database, MQTT passwords, or device keys.

> **Current limitation (read before setup):** The reviewed source archive contains migrations 001 and 003–007, but **does not contain migration 002**. Some features may require tables/columns established by that missing migration. A new clone is **not yet verified as a fully working one-command installation**. Do not delete a database or improvise missing tables to get around this. Ask the project maintainer for a reviewed fresh-install schema/migration before completing all features.

## 1. Requirements

Install:
- Git
- Docker Desktop (start Docker Engine)
- VS Code or PowerShell

Make sure TCP port **8000** is free on your computer. The MQTT port 1883 is needed only for MQTT testing.

## 2. Clone the code

Open PowerShell:

```powershell
cd "$HOME\Documents"
git clone https://github.com/tuongnguyen274-tech/AGRI-AI-WEB.git
cd AGRI-AI-WEB
```

You can use any directory. Keep **one working project folder**; do not create an extra GitHub copy just to run Docker.

## 3. Create your own private `.env` (first time only)

```powershell
Copy-Item .env.example .env
```

Generate **two independent random secrets**:

```powershell
Add-Type -AssemblyName System.Security
$dbPassword = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
$appSecret = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
```

Open `.env` in VS Code and set:

```dotenv
POSTGRES_PASSWORD=PASTE_DB_PASSWORD_HERE
SECRET_KEY=PASTE_APP_SECRET_HERE
SENSOR_MODE=dummy
```

Replace the placeholders with the generated values, which can also be copied from `$dbPassword` and `$appSecret` *on your own computer*. Do not paste passwords into GitHub, screenshots, group chat, or commits. **Never overwrite an existing working `.env`.**

**Database note:** The password initializes a *new* PostgreSQL volume. Changing `.env` later does not automatically change the password in an existing PostgreSQL database.

## 4. Start the basic website (no MQTT passwords needed)

```powershell
docker compose up -d --build
```

Check services:

```powershell
docker compose ps
curl.exe http://localhost:8000/api/health
```

Open **http://localhost:8000** and try registering a local test account. If the app cannot access a required database table, see **Section 7**; the missing migration must be resolved first.

To run the database-backed IoT Gateway Simulator worker:

```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml up -d --build
```

**This simulator does not require MQTT**, because it writes simulated readings through the application/database path. It is different from the virtual ESP32 MQTT hardware simulator.

## 5. MQTT and real-device testing (optional, extra setup)

Do this **only after** the website and database work locally.

The broker uses Mosquitto password authentication and ACL permissions. GitHub intentionally **does not** include the password file or device keys. Do not change `allow_anonymous` to `true` just to get it running.

Expected local private files/configuration:

```text
mqtt/config/passwords           # Mosquitto hashed password file; generate locally
mqtt/private/adapter_password  # Plaintext broker password matching adapter account
mqtt/private/device_keys.json  # Device keys issued by authorized pairing
```

The adapter broker identity in `compose.adapter.yml` is `agri_adapter`. Your device identity is different and must have its own Mosquitto account and topic permissions. The example ACL under `mqtt/config/acl` includes `agri_sim_001`/`ESP32-SIM-001`; do not reuse that identity for actual hardware.

Example: **Generate a fresh adapter broker password and password file locally** (PowerShell; never share the generated value):

```powershell
New-Item -ItemType Directory -Force .\mqtt\private | Out-Null
$adapterPassword = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'mqtt\private\adapter_password'), $adapterPassword, (New-Object System.Text.UTF8Encoding($false)))
# Create Mosquitto password-file entry for this same password:
docker run --rm --entrypoint mosquitto_passwd eclipse-mosquitto:2 -b -c /dev/stdout agri_adapter $adapterPassword
```

The last command is shown for learning the `mosquitto_passwd` utility; **do not redirect its output to a shared log**. To generate the file reliably on Windows, follow the project MQTT setup runbook or ask the maintainer for the approved bootstrap script. The existing broker expects `mqtt/config/passwords`, and `mqtt/private/device_keys.json` must be populated through the device-pairing process. Do not fabricate a device key.

After provisioning the broker and adapter credentials, run:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build
```

For tests with a *physical* ESP32, the broker currently publishes `1883` to localhost only (`127.0.0.1:1883`). This is fine for PC-local programs but **not reachable from another board on the LAN**. To connect a real board, configure a secure LAN-only listener, firewall and per-device ACL credentials. Never expose MQTT credentials or port 1883 directly to the public internet.

## 6. Everyday startup / shutdown

After first-time setup:

```powershell
cd "$HOME\Documents\AGRI-AI-WEB"
docker compose -f docker-compose.yml -f compose.gateway.yml up -d --build
```

For the full MQTT-enabled stack, use the longer Compose command from Section 5, but only after local MQTT secrets have been provisioned.

To stop website and database containers **without deleting data**:

```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml stop
```

**Never use `docker compose down -v`**, which removes named volumes and can delete your local PostgreSQL data.

## 7. Common issues

| Symptom | Check / fix |
|---|---|
| `POSTGRES_PASSWORD` or `SECRET_KEY` missing | Make sure `.env` exists beside `docker-compose.yml` and both fields are set |
| Port 8000 already allocated | `docker ps --format "table {{.Names}}\t{{.Ports}}"` to find the other server. Stop only the conflicting container |
| Website opens but login / API errors mention missing tables | **Fresh-install migration gap**: migration 002 is not in the reviewed archive. Ask maintainer for the complete schema; do not reset volumes blindly |
| Gateway readings not changing | `docker compose -f docker-compose.yml -f compose.gateway.yml logs -f gateway` |
| MQTT broker won't start | Check `mqtt/config/passwords`, ACL, and `docker compose -f docker-compose.yml -f compose.mqtt.yml logs mqtt` |
| Adapter can't authenticate | Check that `agri_adapter` password matches its Mosquitto hashed password entry and the local adapter_password file |
| Real device can't connect | Check PC IP, LAN isolation, local MQTT-only binding, firewall, device user and ACL |

General logs:

```powershell
docker compose logs --tail=100 web db
```

## 8. Sharing and collaboration rules

**Commit:** Python source, HTML/CSS/JS, Docker Compose files, `.env.example`, sanitized MQTT config, tests, docs, reviewed migrations.

**Never commit:** `.env`, `mqtt/config/passwords`, `mqtt/private/`, device keys, `*.dump`, tokens, or local database files.

Before any commit:

```powershell
git status --short
git ls-files .env mqtt/private mqtt/config/passwords
```

If the second command lists secrets, stop: those files were already tracked and `.gitignore` alone cannot protect them.

After edits, use your existing branch; fetch remote changes before pushing:

```powershell
git fetch origin
git status -sb
git add .
git diff --cached --name-only
# Review for secrets first
git commit -m "Describe the change"
git push origin main
```

Use the actual branch name if it is not `main`, and **do not force-push**.

## 9. What the project maintainer still needs to provide

1. The missing migration 002 or a **verified clean-install database bootstrap** for all current features.
2. A safe first-time MQTT credentials provisioning script (or written runbook) tested on Windows.
3. An end-to-end fresh clone test on a computer with no existing AGRI-AI database volume.

Until then, website startup and database creation can be tested independently, but full feature readiness on a brand-new laptop is **not guaranteed**.
