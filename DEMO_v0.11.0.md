# AGRI-AI v0.11.0 — Teacher Demonstration (Windows 11)

## Demo A — Browser / database simulator (no MQTT hardware)
1. Start Docker Desktop, run `.\scripts\START_V11.ps1`.
2. Login as a demo account. Choose the **permanent IoT Gateway Simulator** greenhouse.
3. On Overview, enable the database simulator and select sensor ranges and Send interval (e.g. 5–10 sec).
4. Show the 24-position floor plan and open a plot: the eight current sensors show configured status colors; MQ135 remains raw ADC.
5. Open Plant Health. Show current environmental assessment and plot/zone status (not camera disease prediction).
6. Open Alerts. Set a temperature range high enough to exceed its warning/critical thresholds, produce readings, and show a persistent alert. Acknowledge it, then normalize the range and generate two normal samples to resolve it.
7. Open Sensor Analytics. Explain that the 30-day view uses **per-day means only**, with missing dates as gaps and today's mean provisional.
8. Open Growth Analytics. Add a planting batch and manual weekly check-in; show notes and math-only estimators.

## Demo B — MQTT hardware simulator (requires private provisioning)
1. In a separate **Real Greenhouse** without physical devices, generate a pairing code and pair `ESP32-SIM-001` via `/api/device/pair` (existing method). Keep the returned device key private.
2. In the existing `mqtt/private/device_keys.json`, associate `ESP32-SIM-001` with its private HTTP device key (never check this into Git).
3. Configure the broker password for user `agri_sim_001`, and save it as `mqtt/private/simulator_password` for the virtual device. Restart Mosquitto to load the ACL.
4. Run `.\scripts\START_V11.ps1 -WithMqttSimulator -OpenTerminals`.
5. Open that Real Greenhouse → **MQTT debug**. Enable the simulator, scenario `normal`, interval 5 sec, and save.
6. Confirm terminal RX `sensor_telemetry` events; view the matching live readings on the Real Greenhouse Overview and Plant Health.
7. Switch scenario to `warning`, `critical` or `invalid`. Observe genuine backend threshold alerts; choose `duplicate` to test message-id deduplication.
8. Go to Device Control. Register `fan01` (type `fan`) against the paired simulator device. It starts unauthorized. Explain that it cannot be controlled until explicitly authorized.
9. Enable authorization, keep mode `manual`, press `ON`.
10. Show lifecycle `pending → published → acknowledged → applied` (intermediate steps may be quick), and verify the virtual device reports `ON`. **Do not say it worked just because the browser says published.**
11. Enable `fail_commands` or scenario `offline` in MQTT debug. Issue an allowed control command, and show `failed` or `timed_out` based on actual feedback/expiry.
12. Set mode `auto` for a fan with air temperature rule: trigger above 30°C, recover below 28°C. Enable the rule. Demonstrate that configured simulator values crossing each limit trigger ON then OFF, provided the device stays fresh.
13. Open a second account. Show that access to the first account's device, alerts or logs fails.

## PowerShell quick logs

```powershell
.\scripts\WATCH_LOGS.ps1 -Service mqtt_simulator
.\scripts\WATCH_LOGS.ps1 -Service adapter
.\scripts\WATCH_LOGS.ps1 -Service control
```

## Explain to the teacher
- **Telemetry**: simulated ESP32 → authenticated MQTT → adapter → FastAPI → PostgreSQL → website.
- **Control**: website → owner-protected API → queued command → publisher → MQTT → simulator/device.
- **Feedback**: device ack/state → authenticated adapter → backend → DB → website.
- **Separation**: the database-only Simulator Greenhouse and the MQTT test greenhouse are distinct; no fake disease predictions, no fake applied commands.
- **Remaining work**: physical device firmware ACK, actuator safety hardware, full stress/network tests, and actual outdoor deployment are not completed.
