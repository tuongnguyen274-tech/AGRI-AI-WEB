# AGRI-AI — Simple Website Guide (v0.11.2)

This project has **5 main greenhouse sections**, with fewer choices for farmers.

## 1. Where everything is

| Main section | Contains | Primary files to edit |
| --- | --- | --- |
| **Overview** | Floor plan, live sensor cards, database simulator controls | `static/greenhouse.html`, `static/js/greenhouse.js`, `static/js/gateway_ui.js` |
| **Monitoring** | Plant Health + Sensor Charts (one page, two tabs) | `static/monitoring.html`, `static/js/health_ui.js`, `static/js/analytics.js` |
| **Growth** | Planting batches, check-ins, notes; Farming Assistant | `static/growth-simulation.html`, `static/js/growth.js`, `static/ai-assistant.html`, `static/js/workspace.js` |
| **Operations** | Device Control + Alerts (one page, two tabs) | `static/operations.html`, `static/js/operations_ui.js` |
| **Settings** | Per-greenhouse monitoring thresholds and preferences | `static/settings.html`, `static/js/gateway_ui.js` |

### Shared files

- `static/js/common.js`: **the only place for greenhouse navigation labels and destinations**. Find `GREENHOUSE_SECTIONS` and `GREENHOUSE_SUBSECTIONS`.
- `static/styles.css`: colors, sizing, spacing, responsive layout.
- `page_routes.py`: which URL opens which HTML file. HTML pages no longer live among the MQTT/API routes in `app.py`.
- `app.py`: login, greenhouse data, and backend API (do not edit for a text or color change).

## 2. How to edit a small website detail

### Example: Change the "Monitoring" menu label

Open `static/js/common.js`. Find:

```javascript
['Monitoring', '/monitoring'],
```

Change only `Monitoring` to a different label. Do **not** change `/monitoring` unless you also update `page_routes.py`.

### Example: Change a page heading

Open `static/monitoring.html` and change:

```html
<h2>Monitoring</h2>
```

Save, rebuild the web container, and hard-refresh your browser once.

### Example: Change sensor display text

Open `static/js/health_ui.js` and look for:

- `renderSensor()` — one sensor's reading and recommendation
- `renderZones()` — zone status
- `renderPlots()` — plot status
- `renderDevices()` — device connection status
- `renderRecentEvents()` — recent alerts
- `refreshHealth()` — retrieves the newest sensor data

Change labels and content in those functions. **Keep the metric names and JSON keys unchanged**: the backend uses them.

### Changing the current simulator's minimum/maximum values

Use Overview → **IoT Gateway Simulator** and save the range in the website. This is a database setting and does **not** require editing Python.

### Changing threshold ranges

Use **Settings** for the selected greenhouse. Values remain independent for each greenhouse. Do not hardcode plant thresholds in JavaScript.

## 3. What was combined, and what was not

- **Plant Health and Sensor Analytics** are now genuinely shown together inside `/greenhouses/<id>/monitoring`.
- **Device Control, Alerts and MQTT Debug** are now presented through the same `/greenhouses/<id>/operations` HTML page, selected by `?tab=devices`, `?tab=alerts` or `?tab=mqtt`.
- **Growth Analytics and AI Assistant** remain separate implementations because they perform different work, but they now share one **Growth** menu with subtabs.
- The older page URLs still work as compatibility routes. No existing APIs were deleted.
- The fixed **v0.6.3 floor plan** was not redesigned or renumbered.

## 4. Start after opening your laptop

Open Docker Desktop, open PowerShell in your project folder, and run:

```powershell
cd "D:\classies\DOAN\AGRI-AI-WEB"
.\START.ps1
```

Then open **http://localhost:8000** and log in.

If PowerShell refuses to run the script, run this once in that terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

and retry `./START.ps1` (on Windows use `.\START.ps1`).

## 5. Rules to avoid breaking the project

1. Do **not** delete `.env`, MQTT credentials, PostgreSQL volumes, or device keys.
2. Do **not** run `docker compose down -v`.
3. Do **not** change API paths or sensor JSON metric identifiers unless the backend is updated too.
4. Keep the two simulators separate: the database simulator greenhouse is different from the MQTT virtual ESP32.
5. When changing a frontend file, save, rebuild `web`, then use `Ctrl+Shift+R` **once**. The website handles subsequent live updates without manual refresh.

## 6. Areas still technical

This is a UI consolidation and a first meaningful frontend readability refactor, **not a complete rewrite of MQTT/automation internals**. `operations_ui.js` and some backend API files still contain complicated command and security logic. Those parts must be changed cautiously and regression-tested, not simplified by removing important authorization or ACK handling.

## v0.11.3: Easiest daily start

Open Docker Desktop and run from the project folder:

```powershell
.\START_DEMO.ps1
```

This opens the site and three PowerShell windows (backend, adapter and command service logs) for a teacher demo. Browser MQTT terminal has been removed. No `.venv` is required for the Docker launch.

## Farmer-oriented changes

- **Overview:** live readings and layout.
- **Monitoring:** choose Plant Health condition/zone/plot, or charts.
- **Growth:** basic planting, height, plant condition and notes. Advanced calculations are optional.
- **Operations:** compact Alerts and Device Control. The permanent Simulator Greenhouse has virtual devices for safe practice; real hardware must still use pairing and actual feedback.
- **Settings:** greenhouse thresholds.

To edit virtual demo actuator definitions, see `DEVICES` and `ALLOWED` in `virtual_devices.py`. To edit the appearance of those controls, see `loadVirtualDevices()` in `static/js/operations_ui.js`.
