# AGRI-AI — Complete cold-start & real ESP32 demo guide

> 📘 **Tài liệu 3 Tính năng AI mới (Auto-Control Hysteresis · Mô phỏng Sinh trưởng LLM · Plug-and-Play Sensor Auto-Discovery):** Xem chi tiết kiến trúc và kịch bản demo tại [README_TINH_NANG_AI.md](README_TINH_NANG_AI.md).

**Use this README every time you switch on the computer.** Nothing is assumed to be running. Wi-Fi, local IP, Windows terminal, Docker and device connections may all have changed since yesterday.

**Working project folder (your Windows PC):** `D:\classies\DOAN\AGRI-AI-WEB`  
**Website:** <http://localhost:8000>  
**Actual hardware device:** `ESP32-REAL-001` (YOLO UNO ESP32-S3)  
**MQTT:** Eclipse Mosquitto, TCP 1883, authenticated, local LAN only.  
**Do not run `docker compose down -v`.** It deletes the project's database volume.

> This clean ZIP does **not contain secrets** (`.env`, `mqtt/config/passwords`, `mqtt/private/`, `iot_secrets.h`) or your PostgreSQL data. **Keep the existing files on your main PC.** The provided ESP32 firmware is not part of this web project ZIP; keep its Arduino sketch and private configuration separately.

## A. One-time prerequisites and safety

1. Install **Docker Desktop** (WSL 2 backend), PowerShell, and optionally Arduino IDE with OhStem YOLO UNO ESP32-S3 support. Use the same firmware already tested on your board.
2. This guide assumes **you already have a working local PostgreSQL database and provisioned Mosquitto credentials** from your prior tests. If this is a completely new computer without those, skip to section **K** and do not expect full real-hardware operation from a fresh GitHub clone yet.
3. Confirm in your existing project that `.env` contains `POSTGRES_PASSWORD` and `SECRET_KEY` (do not share values). Check private files exist: `mqtt/config/passwords`, `mqtt/private/adapter_password`, `mqtt/private/device_keys.json`. The adapter mapping needs `ESP32-REAL-001` and `ESP32-SIM-001` only if you use both. Don't regenerate working keys just because the PC rebooted.
4. Before any physical output test, disconnect powered pump/fan/light loads. The safe firmware mode must keep `ENABLE_REMOTE_RELAYS = false` and `ENABLE_AUTOMATIC_RELAYS = false`. **Do not use ON/OFF browser controls as an emergency-stop system.**
5. In the clean distribution, `compose.mqtt.yml` is **parameterized**, not tied to a Wi-Fi IP. Its port mapping is `${AGRI_MQTT_BIND_IP:-127.0.0.1}:1883:1883`. Don't put a stale fixed IP back into the file.

## B. Every day — start from fully powered OFF

**Do not skip these steps even if everything worked yesterday.**

1. Connect the PC to whatever Wi-Fi is available **today**. For real ESP32 Wi-Fi telemetry, the ESP32 must join a local network that can reach the PC; USB only powers/programs the board, it does not carry MQTT in this firmware. Public/school Wi-Fi can isolate clients.
2. Open **Docker Desktop** and wait for the Engine to show Running.
3. Open PowerShell in **the original folder**:

   ```powershell
   cd "D:\classies\DOAN\AGRI-AI-WEB"
   ```

4. Check your files without printing secrets:

   ```powershell
   Test-Path .env
   Test-Path mqtt/config/passwords
   Test-Path mqtt/private/adapter_password
   Test-Path mqtt/private/device_keys.json
   ```

   All four should be `True` on your existing working laptop. If any are `False`, **stop** and recover your private files from your own secure backup. **Do not** overwrite an existing `.env` with `.env.example`.
5. **Recommended: start with the included network-aware launcher** (it detects today's active Wi-Fi IP and asks you to confirm):

   ```powershell
   .\DEMO_REAL_START.cmd
   ```

   This `.cmd` wrapper starts PowerShell with a **process-only** execution-policy bypass. It never permanently changes Windows script policy. If your school enforces a higher-level policy, see section J for direct Docker commands.
6. The launcher reports the current LAN IP, checks needed private files, validates Docker Compose and starts `web db mqtt adapter gateway control`. It **does not** change `.env` passwords or provision hardware identities. The MQTT binding is only set in that launcher process for Docker Compose. Any printed IP is the **broker host IP** for the ESP32.
7. Check the website at <http://localhost:8000>. Log in. Choose a **Real Greenhouse** for `ESP32-REAL-001`; the separate permanent **Simulator Greenhouse** is for database simulation only.

### If the network has changed since last time

- The **PC IP will likely be different**. The launcher updates Docker's MQTT bind address automatically **for this startup**.
- The ESP32 must still know the current **Wi-Fi SSID/password** and the **PC's current MQTT host IP**. Its present `iot_secrets.h` hardcodes these. **Change the header and reflash**, if needed. No script running on Windows can automatically edit firmware already flashed to the ESP32.
- The ESP32 needs successful UTC time synchronization (currently via NTP) before it publishes. If Serial says `waiting for NTP UTC time`, connect it to a network with working NTP or implement a verified local-time-source firmware change. Do not fabricate a timestamp.
- If Wi-Fi changes **while running**, follow section I. Do not assume Docker dynamically rebinds a published port.

## C. After starting — verify all services

In PowerShell from the original folder:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml ps
docker port agri-ai-web-mqtt-1 1883
curl.exe -s -o NUL -w "HTTP Status: %{http_code}`n" http://localhost:8000/
```

Check `db` is healthy; `web`, `mqtt`, `adapter`, `gateway`, `control` are up. Website HTTP should report `200`. MQTT's mapped IP should match the IP printed by the launcher. **If the binding or network is wrong, stop; don't test Arduino yet.**

The `gateway` is for **automatic database simulator readings**; `adapter` is for **real MQTT telemetry**. Running `docker compose logs -f ...` never starts or drives these services; it merely shows their existing logs.

## D. ESP32 firmware startup (on this PC or another laptop)

1. Connect YOLO UNO ESP32-S3 by USB and open its known-good `AGRI_REAL_MQTT.ino` in Arduino IDE. Use the **OhStem board package** you previously compiled successfully and its bundled PubSubClient (not a conflicting standalone version). Keep `iot_secrets.h` private.
2. Check the board profile, COM port and baud **115200**. If moving Wi-Fi, update `AGRI_WIFI_SSID`, `AGRI_WIFI_PASSWORD`, and `AGRI_MQTT_HOST` to the *current PC IP from the launcher*, port `1883`.
3. Keep `DEVICE_ID` = `ESP32-REAL-001`, MQTT username `agri_real_001` and the **existing valid MQTT password**. **Don't re-pair** unless the device has actually been revoked; rebooting/reflashing doesn't change its identity.
4. Verify compile and upload **only if firmware/Wi-Fi settings changed**; otherwise reconnect power and open Serial Monitor.
5. Confirm sensor lines and `AGRI: MQTT connected (state=0)` plus `AGRI: publish OK seq=...` messages. Your firmware may initially say `waiting for NTP UTC time`; resolve that before expecting database rows.
6. On a **second device laptop**, test `Test-NetConnection <TODAYS_PC_IP> -Port 1883` before flashing; the two laptops have **different local IPs**, which is normal. The MQTT host is always the web PC's IP.

**Warning:** TCP 1883 has no TLS in this setup; use a trusted local network, restricted firewall and device-specific MQTT passwords. Do not expose the broker on a public network or router port-forward.

## E. Verify real telemetry end-to-end (do not assume previous data proves today works)

Run these after the ESP32 is powered and publishing:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml logs --tail 30 adapter
docker compose exec -T db psql -U agri -d agri -c "SELECT device_id, message_id, received_at FROM telemetry_receipts ORDER BY id DESC LIMIT 10;"
```

Look for fresh `Processed kind=telemetry device=ESP32-REAL-001 ... result=accepted` lines, and *new* receipts. SQL `device_id` is the internal numeric ID (e.g. `2`), not the text hardware ID. Run a count twice to confirm ongoing publishing:

```powershell
docker compose exec -T db psql -U agri -d agri -c "SELECT COUNT(*) FROM telemetry_receipts;"
```

In the browser, open the **Real Greenhouse** paired to ESP32-REAL-001 → Overview → `zone-1` → Plot `01`. Verify air temperature, relative humidity, soil moisture and light. The screenshot alone is not proof; compare serial readings with API/database values.

**Soil-moisture caveat:** `ADC dat` is the raw ADC measurement; `Dat=0.0%` currently means the raw value falls past the dry calibration limit, **not** proven absolute dryness. Recalibrate before allowing automated pumping.

**Freshness:** Real Greenhouse → Settings → *Real sensor reading freshness*, range **30–6300 seconds**, e.g. 120 s for a roughly 60-second telemetry cadence. A long display timeout is **not** proof the ESP32 is online; don't use it for actuator safety.

## F. Safe actuator demo (no powered relays)

**Prerequisites:** The ESP32 has the actuator-capable firmware that prints `AGRI CONTROL: command subscribe OK`, the broker ACL has `agri_real_001` permissions for telemetry/ack/state/command, and the `control` worker is running. The plain telemetry-only sketch **cannot receive commands**.

1. In the paired Real Greenhouse choose **Operations → Device Control**.
2. Register `ESP32-REAL-001` with **Fan** / actuator key `fan01` / label `Ventilation fan`. If already registered, **do not add another**.
3. Authorize it explicitly, keep **Manual**, and ensure device telemetry is fresh. Keep safe flags `ENABLE_REMOTE_RELAYS=false` and `ENABLE_AUTOMATIC_RELAYS=false` and powered loads disconnected.
4. Click ON. In Serial Monitor expect `fan01 ON blocked: test mode` and an ACK publish; in backend logs expect `Processed kind=ack ... result=failed`.
5. In **Command history**, expect **ON · failed → physical_outputs_disabled**. This is a **PASS for safe rejection and feedback**, not proof of physical fan switching.
6. Click OFF and confirm **OFF · failed** for the same reason. Observe requested vs reported status (reported may stay `—`).
7. Optionally register `pump01` and `light01` for safe command rejection only. **Never claim physical outputs were tested** until separately verified with appropriate isolated low-voltage loads and protective hardware.

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.control.yml logs --tail 80 adapter control
```

## G. Automatic database Simulator Greenhouse demo

Open the **permanent Simulator Greenhouse** → Overview → IoT Gateway Simulator → enable and set **Send interval (seconds)** and valid ranges; click Save **once**. `gateway` continuously generates records even if you close the browser. **Generate Sample** is a one-off action, not required continuously. Use Monitoring, Alerts and Growth for the educational demonstration.

If plots go gray or readings stop, first check `gateway` container status and logs; do not repeatedly click Generate Sample. The v0.6.3 fixed 24-slot floor plan is intentionally preserved.

```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml logs --tail 30 gateway
```

## H. Correct shutdown (computer can be fully powered off)

1. Stop physical actuators and safely disconnect powered loads. Close Serial Monitor if desired.
2. Run **from the original folder**:

   ```powershell
   .\DEMO_REAL_STOP.cmd
   ```

   Or, without scripts:

   ```powershell
   docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml stop
   ```

3. Close Docker Desktop, then shut down Windows normally. The named PostgreSQL and MQTT data volumes stay intact. At the next boot, **start again from section B**. You do not need to re-register or re-pair devices just because the PC powered off.

## I. Switching Wi-Fi / changing 4G during a demo

1. **Pause control testing** and expect a temporary disconnect; do not leave actuators running on the assumption a remote OFF will work.
2. Connect the laptop to the new Wi-Fi; check it permits local ESP32-to-PC communication. Internet and local MQTT are different; a network with internet may isolate client devices.
3. Stop just the MQTT service before rebinding:

   ```powershell
   cd "D:\classies\DOAN\AGRI-AI-WEB"
   docker compose -f docker-compose.yml -f compose.mqtt.yml stop mqtt
   ```

4. Re-run **`DEMO_REAL_START.cmd`**, which detects the **new** PC IP and recreates the broker as needed. Existing PostgreSQL data and device keys are preserved.
5. Ensure ESP32 joins the new Wi-Fi and points to the newly printed host IP; update/reflash `iot_secrets.h` if changed. Verify NTP and MQTT `publish OK`.
6. Re-run section E database checks. **Do not assume** previous connection or receipts mean the new Wi-Fi works.

## J. Troubleshooting from a cold boot

| Symptom | Check / action |
| --- | --- |
| PowerShell says script not digitally signed | Use `DEMO_REAL_START.cmd`, or direct Docker Compose commands below. Never change machine-wide policy. |
| Docker engine unavailable | Open Docker Desktop and wait; check `docker info`. |
| Port 8000 already in use | `docker ps --format "table {{.Names}}\t{{.Ports}}"`; stop only the conflicting old container. Don't run a duplicate AGRI-AI stack. |
| MQTT bound to stale IP or WSL `172.25.192.1` | Check actual Wi-Fi IP; use the parameterized Compose file and the demo launcher; recreate MQTT. |
| Device not authorized | Check actual `agri_real_001` Mosquitto account and ACL. Never disable `allow_anonymous false`. |
| Adapter subscribed but zero receipts | Check ESP32 Serial publish messages, NTP readiness, MQTT ACL write rights and adapter mapping IDs. |
| Adapter rejects valid-looking JSON | Inspect adapter HTTP response and broker payload (do not leak device key); compare against `docs/MQTT_PROTOCOL_v0.11.0.md`. |
| ACK saved `failed` | With relays disabled, this is the expected safety result; use Command history to verify. |
| Website shows a gray plot | Check saved real freshness timeout and actual data cadence; do not use stale readings for hardware safety. |
| `Dat=0.0%` with raw ADC > dry calibration | Recalibrate the physical soil sensor; don't switch on pump to test this. |
| NTP never synchronizes | Local broker can be available without public NTP. Use network with NTP access or implement verified local time sync; do not bypass timestamp checks with fake values. |

**Direct Docker Compose start (no script):** Determine today's active Wi-Fi IPv4 from `ipconfig` and set the value **only for the current PowerShell session**:

```powershell
cd "D:\classies\DOAN\AGRI-AI-WEB"
$env:AGRI_MQTT_BIND_IP = "REPLACE_WITH_TODAYS_PC_WIFI_IPV4"
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build
```

The compose file must contain `${AGRI_MQTT_BIND_IP:-127.0.0.1}:1883:1883` for this to work. **Never blindly reuse yesterday's value.** For a local-only website without a real ESP32, `127.0.0.1` is sufficient.

## K. New teammate / missing private files

A GitHub clone intentionally **has no `.env`, MQTT password file, adapter password, provisioned device mapping or PostgreSQL volume**. To run the website baseline: copy `.env.example` to `.env` **only on a brand-new install**, generate strong independent values for `POSTGRES_PASSWORD` and `SECRET_KEY`, then run `docker compose up -d --build`. This may not be a complete feature-ready setup: in this reviewed archive, migration **002 is absent**; no clean-install test of every feature was performed. Backend `create_all()` creates missing tables but does not alter existing columns. **Do not delete volumes to 'repair' schema errors.**

For physical MQTT, provision **new local accounts/ACL and a legitimately paired device key**. The MQTT password and device key are different credentials. Never copy another person's `.env`, device key or database to get started. See `docs/DEVICE_PROTOCOL.md` and `docs/MQTT_PROTOCOL_v0.11.0.md` for protocol contracts.

## L. GitHub hygiene / cleanup

This distribution includes a cleanup manifest at `CLEANUP_REPORT.md`. It deliberately omits `.env` and local backups and removes only an unused old HTML page plus redundant historical docs. It preserves the application APIs, compatibility HTML pages, migrations, workers, tests and existing v0.6.3 floor plan. **Do not upload or overwrite your local secrets when applying it.**

Before committing:

```powershell
git status --short
git ls-files .env mqtt/private mqtt/config/passwords
```

If any credentials are already Git-tracked, stop and resolve exposure safely; `.gitignore` cannot untrack previous commits. Never commit an Arduino `iot_secrets.h` or screenshots showing passwords.
