# Install session + gateway worker fix (Windows PowerShell)

## 1. Make a safe code backup

Keep Docker Desktop and your existing PostgreSQL volume. Do **not** delete or copy `.env`, MQTT credentials, device keys or database volumes. Extract this patch to a temporary directory first, inspect the file list, then copy/replace the listed files at your existing project root:

`D:\classies\DOAN\AGRI-AI-WEB`

The ZIP contains only the following project-relative paths:

```text
app.py
database.py
gateway.py
gateway_api.py
gateway_worker.py
static/js/gateway_ui.js
START_DEMO.ps1
tests/test_session_gateway_continuity.py
tests/test_gateway_60_seconds.py
CHANGELOG_SESSION_GATEWAY_FIX.md
INSTALL_SESSION_GATEWAY_FIX.md
```

**Do not extract the patch into a second AGRI-AI-WEB project folder.** Do not remove the existing source files not listed above. Optionally commit or copy the existing modified source files to a backup directory first. If your database is valuable, take a normal `pg_dump` backup separately before deployment.

## 2. Apply to the ORIGINAL directory

From PowerShell, if you downloaded the ZIP to Downloads:

```powershell
$project = 'D:\classies\DOAN\AGRI-AI-WEB'
$patch = Join-Path $env:USERPROFILE 'Downloads\AGRI-AI-SESSION-GATEWAY-FIX.zip'
Expand-Archive -LiteralPath $patch -DestinationPath $project -Force
Set-Location $project
```

Ensure `$patch` points to where the ZIP was actually downloaded.

## 3. Rebuild the two affected Docker services

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build web gateway

docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml ps
```

Your existing MQTT credentials must already be provisioned if you use the full stack; no credentials are included here.

## 4. Verify the fix

1. Sign in again (the previous cookie was intentionally invalidated by the new session scheme).
2. Open your **permanent Simulator Greenhouse**, choose **Enable**, set interval to **5 seconds**, adjust the Min/Max values, and click **Save** once.
3. Do **not** repeatedly click Generate Sample. Watch plot colors and new sensor readings for at least **60 seconds**. The simulator should keep adding batches.
4. Open another terminal and run:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml logs -f --tail 40 gateway
```

Look for `Gateway <id>: generated 48 sensor readings` (48 is for the default 2-zone, 3-connected-plots-per-zone, 8-metric fixture; custom fixtures may differ).

5. Close the entire browser for 60 seconds. Reopen and verify measurements continued (you may need to sign in again). Note: browser session-restore settings can preserve browser-session cookies.
6. Change interval from 5 to 10 seconds **and save**; inspect generation timestamps. Disable and save; ensure no new samples arrive. Re-enable and save.
7. Stop just the gateway worker to test the UI error display:

```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml stop gateway
```

Wait about 15–25 seconds on the Overview page; it should say the gateway worker is offline. Restart it:

```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml up -d gateway
```

Verify that generation resumes automatically. Do not stop PostgreSQL.

8. Log out, then visit a protected page. You should receive a login redirect or HTTP 401. Refreshing while logged in should keep the session.
9. Test with another account: its simulator configuration and data must stay independent.

## 5. Test from local Python (optional)

```powershell
python tests/test_session_gateway_continuity.py
python tests/test_gateway_60_seconds.py
```

These scripts use temporary SQLite databases. The 60-second test takes a full minute. The running Docker services remain unaffected.

## 6. Roll back code if necessary

Restore the seven existing source/script files from the backup or previous Git commit, then rebuild `web gateway`. Keep the new `auth_sessions` and `gateway_worker_status` tables; old code ignores them. Do **not** drop or truncate any database tables. After rollback users may have to log in again. Never run `docker compose down -v`.
