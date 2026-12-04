# AGRI-AI v0.11.0 — Start after turning on the laptop

## Before starting (Windows 11)
1. Open **Docker Desktop**. Wait for Docker Engine to start.
2. Open **VS Code** at your actual project folder (`D:\classies\DOAN\AGRI-AI-WEB` in the provided conversation).
3. Verify your existing `.env` and `mqtt/private/` files are still in place. **Do not recreate/overwrite them**.
4. Open a PowerShell terminal.

## First startup after the v0.11.0 update
- Back up PostgreSQL and apply migration 006 following `UPDATE_v0.11.0.md`.
- Ensure the existing Mosquitto `agri_adapter` user is authorized for `command`, `ack`, and `state` topics using the updated `mqtt/config/acl`.
- Start the default services:

```powershell
.\scripts\START_V11.ps1
```

Run this to see containers:

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml ps
```

Open **http://localhost:8000**. Login, choose a greenhouse, and open **MQTT debug**, **Alerts**, **Plant health**, and **Device control**.

## Optional virtual ESP32 service
The DB-only Simulator Greenhouse works without it. For **MQTT full-path demo**, first pair `ESP32-SIM-001` to an ordinary **Real Greenhouse** using the existing pairing procedure. Provision its one-time device key into the existing private `mqtt/private/device_keys.json` adapter mapping and configure its existing broker account `agri_sim_001` with an individual MQTT password. Create `mqtt/private/simulator_password` containing the broker password locally (not the device key).

The provided sample ACL only authorizes `ESP32-SIM-001`; additional hardware needs its own MQTT identity + ACL entry. Do not use the same broker password for every production device.

Then run:

```powershell
.\scripts\START_V11.ps1 -WithMqttSimulator
```

On the **MQTT Debug Terminal** page, enable the paired simulator and select scenario + interval. The service uses the saved settings. A normal Real Greenhouse cannot run the database-only simulator.

## Monitor logs in a new PowerShell window

```powershell
.\scripts\WATCH_LOGS.ps1 -Service adapter
.\scripts\WATCH_LOGS.ps1 -Service control
.\scripts\WATCH_LOGS.ps1 -Service mqtt_simulator
```

Or open log windows automatically:

```powershell
.\scripts\START_V11.ps1 -WithMqttSimulator -OpenTerminals
```

**The MQTT Debug Terminal only shows real recorded application events**, not fabricated messages. MQTT passwords, cookies and device keys are never displayed there.

## Public teacher demo (optional)

```powershell
cloudflared tunnel --url http://localhost:8000
```

The Quick Tunnel changes URL after restarting; do not expose admin/demo device controls to the public before security hardening. Stop the tunnel using `Ctrl+C`. Laptop must remain awake and connected.

## Every subsequent laptop startup

```powershell
cd 'D:\classies\DOAN\AGRI-AI-WEB'
.\scripts\START_V11.ps1
```

## Stop

```powershell
.\scripts\STOP_V11.ps1
```

This does not stop PostgreSQL or delete data. For regular daily usage simply shut down after stopping the tunnel and letting Docker Desktop stop safely. **Never run `docker compose down -v`**.

## Common failures
- **Website not loading:** `docker compose ps`, inspect `web` logs, check port 8000.
- **MQTT adapter cannot subscribe/publish:** inspect `mqtt` and `adapter` logs, check broker credentials and ACL permissions.
- **No command feedback:** confirm device paired, adapter key map, `ack` topic ACL, simulator running; **Published != Applied**.
- **Command blocked:** actuator must be explicitly authorized, in Manual mode, and have fresh device telemetry.
- **No sensor values:** check the gateway worker or MQTT hardware simulator, correct greenhouse, send interval, and adapter logs.
- **No alarms yet:** normal readings do not create warning alerts; trigger a warning/critical/invalid scenario to verify.
- **Browser page changes not visible:** press `Ctrl+Shift+R` once after rebuilding.
- **PostgreSQL errors:** confirm migration 006 and all previous migrations/schema were installed; never reset the volume to fix a migration error.
