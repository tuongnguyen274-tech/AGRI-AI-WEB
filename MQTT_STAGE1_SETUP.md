# AGRI-AI Stage 1 — MQTT to Real Mode setup (Windows PowerShell)

This is an additive update for the v0.8.2 project snapshot. **Do not remove volumes, overwrite `.env`, or unpair devices.** Run commands in the VS Code PowerShell terminal from the project directory. The old `mqtt_test` account must be retired; credentials cannot be rotated on your running PC by this downloaded ZIP.

## 0. Backup and inspect (MUST)

```powershell
docker compose ps
docker compose exec -T db pg_dump -U agri -d agri -Fc > agri_backup_before_adapter.dump
docker compose exec -T db psql -U agri -d agri -c 'SELECT count(*) FROM iot_devices;'
```

PowerShell 7 supports binary redirection; for Windows PowerShell 5.1 use `cmd /c "docker compose exec -T db pg_dump -U agri -d agri -Fc > agri_backup_before_adapter.dump"` to avoid corrupting the dump. Preserve your older `agri_backup_before_mqtt.dump` separately. Expected: a backup file and a device count, not a specific count.

## 1. Copy changes and migrate (MUST)

Use the ZIP's file list in `CHANGELOG_MQTT_STAGE1.md`. Never copy the ZIP's `.env` or delete `pgdata`. The existing `docker-compose.yml`, static HTML files, and CSS are untouched.

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml config --services
Get-Content .\migrations\001_mqtt_telemetry.sql -Raw | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U agri -d agri
docker compose exec -T db psql -U agri -d agri -c '\d telemetry_receipts'
docker compose -f docker-compose.yml -f compose.mqtt.yml build web
docker compose -f docker-compose.yml -f compose.mqtt.yml up -d db web mqtt
```

Expected: `CREATE TABLE` / `ALTER TABLE` / `COMMIT`, then `db`, `web`, `mqtt` in service status. Migration should be run before starting the updated web image on an existing database.

## 2. Pair one simulator device (MUST)

1. Log in to your website, open your own greenhouse, select **Real**, then click **Generate device pairing code**.
2. Provision it once over a trusted local channel (replace `CODE_SHOWN_ON_WEB`):

```powershell
$body = @{code='CODE_SHOWN_ON_WEB';hardware_id='ESP32-SIM-001'} | ConvertTo-Json
$paired = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/device/pair -Headers @{'X-Agri-Client'='web'} -ContentType 'application/json' -Body $body
$paired.greenhouse_id
```

3. Store the one-time `$paired.device_key` locally in `mqtt/private/device_keys.json` as `{"ESP32-SIM-001":"ACTUAL_DEVICE_KEY"}`. This file MUST NOT be committed or shared. If already paired, retrieve the original device key from your private provisioning record; the API cannot recover its hash. Never silently reassign a paired device.

## 3. Rotate MQTT passwords and enforce ACLs (MUST)

Generate **new random, different** passwords for `agri_adapter` and `agri_sim_001`; do not reuse the previously exposed `mqtt_test` password. `mqtt/config/passwords` must exist locally; the ZIP does not contain it.

```powershell
docker run --rm -it -v "${PWD}/mqtt/config:/work" eclipse-mosquitto:2 mosquitto_passwd -c /work/passwords agri_adapter
docker run --rm -it -v "${PWD}/mqtt/config:/work" eclipse-mosquitto:2 mosquitto_passwd /work/passwords agri_sim_001
New-Item -ItemType Directory -Force mqtt/private | Out-Null
Set-Content -NoNewline -Path mqtt/private/adapter_password -Value 'NEW_ADAPTER_PASSWORD'
docker compose -f docker-compose.yml -f compose.mqtt.yml restart mqtt
```

**Warning:** `-c` recreates the MQTT password file. Only use it if you are intentionally replacing the old test-user configuration and have copied `passwords` to a secure backup first. Do not use `-c` to add a second user. Remove the `mqtt_test` login from the file with `mosquitto_passwd -D /work/passwords mqtt_test` if it remains. Edit `mqtt/config/acl` to add one unique user and one *write-only, per-device* topic for each real ESP32. Keep adapter account read-only. Do not expose port 1883 to the Internet; TLS/VPN is required across untrusted networks. File permissions should restrict secret access to you and Docker.

Use these combined files for the adapter:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml config --services
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml build web adapter
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml up -d db web mqtt adapter
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml logs --tail 30 adapter
```

Expected adapter log: `MQTT adapter subscribed`. If Mosquitto cannot read the password file, inspect ownership/permissions and logs. If the service rejects the subscription, check the ACL and credentials.

## 4. Simulator scenario acceptance (MUST)

Run on your Windows host with `py -m pip install "paho-mqtt>=2,<3"`, then:

```powershell
py .\esp32_simulator.py --host 127.0.0.1 --username agri_sim_001 --device-id ESP32-SIM-001 --scenario normal --zones 2 --plots-per-zone 2 --interval 5 --count 3
py .\esp32_simulator.py --username agri_sim_001 --scenario warning --count 1
py .\esp32_simulator.py --username agri_sim_001 --scenario critical --count 1
py .\esp32_simulator.py --username agri_sim_001 --scenario invalid --count 1
py .\esp32_simulator.py --username agri_sim_001 --scenario disconnected --interval 5 --count 12
```

Each run prompts for the simulator MQTT password. Normal/warning/critical publish 6 metric objects per zone/plot. Invalid publishes `null` with `INVALID` or `MISSING` quality; the backend omits those from numeric rows. Disconnected publishes nothing (watch stale status after 45 seconds). All publishes say `simulated=true` and must display **SIMULATED** in Real Mode.

For an independent subscriber (enter password when prompted):

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml exec mqtt mosquitto_sub -h localhost -u agri_adapter -P 'YOUR_NEW_ADAPTER_PASSWORD' -t 'agri/v1/devices/+/telemetry' -C 1 -v
```

Expected: topic `agri/v1/devices/ESP32-SIM-001/telemetry` followed by JSON with `schema`, `message_id`, `device_id`, `timestamp`, `sequence`, `simulated`, `zone_id`, `plot_id`, and `metrics`. Avoid putting passwords in shared terminal logs; the example `-P` is for local verification only.

## 5. Verify persistence and ownership (MUST)

```powershell
docker compose exec -T db psql -U agri -d agri -c 'SELECT provenance,metric,quality,count(*) FROM plot_measurements GROUP BY 1,2,3 ORDER BY 1,2;'
docker compose exec -T db psql -U agri -d agri -c 'SELECT device_id,message_id FROM telemetry_receipts ORDER BY id DESC LIMIT 10;'
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml restart web adapter
```

Expected: `SIMULATED` rows from your simulator, receipt IDs, and retained counts after restart. Test redelivery by publishing exactly the same JSON/message ID twice: second API response must have `duplicate:true`, with **no** added measurements. Attempt a different device ID on the same topic, a wrong `X-Device-Key`, a missing zone, `mq135_raw` in ppm, and a second user's greenhouse API URL: expect rejection (401/403/422/404), no cross-owner data exposure. Pairings and owner sessions are mandatory for these tests. Check `/api/greenhouses/{id}/telemetry/latest` while signed in.

## 6. Rollback (if required)

1. Stop only the new adapter: `docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml stop adapter`.
2. Restore the previous `app.py`, `database.py`, `requirements.txt`, and `static/js/greenhouse.js` from your own project backup; keep the database and MQTT volumes.
3. **Only after backing up the new data**, if you intentionally want to remove all new telemetry metadata and receipts: `Get-Content .\migrations\001_mqtt_telemetry_rollback.sql -Raw | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U agri -d agri`. This deletes the new receipt history and metadata columns, not historical measurement rows. Prefer retaining the additive schema if in doubt.
4. `docker compose -f docker-compose.yml -f compose.mqtt.yml up -d --build web`.

Never run `docker compose down -v`, delete `pgdata`, or re-create `.env`.

## Staging boundaries

- **MUST (Stage 1, backend):** paired MQTT-to-DB telemetry, 4 KPIs, null/invalid/stale handling, provenance, ACLs, tests.
- **SHOULD:** bounded durable adapter retry queue, detailed audit/monitoring, hourly/24h/7d aggregation, TLS via secure gateway. The adapter currently logs HTTP outages but does **not** persist a retry spool; do not claim lossless delivery when FastAPI is down.
- **STRETCH:** SSE live updates, advanced analytics performance, automated provisioning.
- **Phase 2 / hardware team:** real sensors, safety-gated controls, controller design, roof and actuators, outdoor greenhouse scaling. Blueprint v5.0 makes sensor-to-web and safe control a *team-level* Stage 1 MUST, but the current package deliberately does not implement actuation.
