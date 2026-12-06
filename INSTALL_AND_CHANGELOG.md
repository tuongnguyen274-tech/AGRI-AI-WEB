# AGRI-AI: Real Sensor Freshness Maximum = 1h45m

## Change
- **Modified** `app.py`: API upper bound from 600 to 6300 seconds.
- **Modified** `static/settings.html`: numeric input max 6300, cache-busting JS query.
- **Modified** `static/js/settings_page.js`: saved-setting caption, validation, and error text now allow 30–6300.
- **No removals.** No database migrations or device changes.

## Installation (Windows PowerShell)
1. Use your original `D:\classies\DOAN\AGRI-AI-WEB` folder; keep the Docker database and `.env` untouched.
2. Back up or commit the three target files before applying the patch.
3. Extract patch ZIP *into that folder*, preserving paths, replacing exactly those three files plus optional documentation.
4. Rebuild web only:

```powershell
cd "D:\classies\DOAN\AGRI-AI-WEB"
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build web
```

5. In the browser hard refresh (`Ctrl+Shift+R`), open Real Greenhouse → Settings, set `6300`, and click **Save reading timeout**.
6. Verify `Currently 6300 seconds (30–6300 allowed)` and reload the page. Do not presume settings saved until server confirms.

## Caveat
This setting affects reading presentation; increasing it to 105 minutes can make obsolete readings look live. MQTT ingestion does not become faster and actuator safety must not rely on this visual freshness setting. In the current backend, `disconnected_after=max(180,freshness_limit*3)` also affects UI device-status labels when the setting is increased; at 6300 seconds the disconnected label may be delayed up to 18900 seconds (5h15m). This patch deliberately preserves that existing formula rather than broadening scope. Test this behavior before relying on connectivity status.

## Tests
Python syntax and JS syntax checked in artifact environment. No live Docker/PostgreSQL/ESP32 acceptance test performed.
