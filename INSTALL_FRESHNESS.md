# Install — real hardware display timeout

1. **Backup** project source and PostgreSQL first. Never overwrite `.env`, `mqtt/private`, `mqtt/config/passwords`, or volumes.
2. Extract only these changed source files into `D:\classies\DOAN\AGRI-AI-WEB` at the same relative paths. No other files need replacing.
3. Open Docker Desktop and PowerShell in that directory.
4. Rebuild web (no MQTT, adapter, gateway or control rebuild needed):

```powershell
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build web
```

5. `database.py` imports the new table model before `init_db()`, so SQLAlchemy creates the **new table only** on startup. If DB permissions prohibit automatic table creation, apply the supplied `008` migration once with approved change procedure. Do not run both blindly.
6. Open a REAL greenhouse → Settings → Real sensor reading freshness. Choose **120 seconds** to start because your ESP32 has been sending about once per 60 seconds. Click Save.
7. Keep the ESP32 sending; open Overview. After one received sample, verify values remain for at least 60 seconds. After >120 seconds without a new sample, readings should go gray and show stale/unavailable. Reconnect and confirm fresh readings return.
8. Check Plant Health status follows the same timeout. Simulator and MQTT command paths must behave as before.
9. Use `Ctrl+Shift+R` once after rebuild if the old Settings JavaScript is cached.

## Rollback
Restore the six original source files from backup and rebuild `web`. You can leave the new configuration table in place; it is inert with old code. **Do not drop any database table or reset the volume.**

## Limitations
Not yet verified with user's live PostgreSQL, ESP32 or browser. Setting affects display freshness and device status shown by `telemetry/latest`, not other independent safety controllers or background alerts.
