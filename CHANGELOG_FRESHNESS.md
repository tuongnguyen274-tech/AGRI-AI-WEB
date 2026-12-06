# Real greenhouse sensor freshness setting

## Added
- `real_telemetry_display_configs` table (new table; existing readings remain untouched).
- Authenticated, owner-scoped `GET`/`PUT /api/greenhouses/{id}/telemetry/freshness` (30–600 seconds, default 45).
- A **Real sensor reading freshness** control on greenhouse Settings (real greenhouses only).
- Optional reviewed SQL migration `migrations/008_real_telemetry_freshness.sql`.

## Modified
- `database.py`: new separate configuration model.
- `app.py`: freshness endpoint and consistent real Overview display timeout; disconnected status follows `max(180, 3 × freshness)` seconds.
- `health_api.py`: Plant Health real reading freshness uses the same saved duration.
- `static/settings.html`, `static/js/settings_page.js`: settings control and feedback.
- `page_routes.py`: allowlist `settings_page.js` (needed by Settings page).

## Unchanged
- ESP32 firmware, broker, adapter, MQTT, telemetry ingestion, real sensor quality, sensor values, historical data, alerts, command authorization and actuator safety.
- Simulator greenhouse and fixed 24-position floor plan.

## Meaning
- Setting 120 seconds tolerates a delayed/lost 60-second device update, but data may be as much as two minutes old while still shown as fresh. This is DISPLAY policy, not proof a device is connected or a sensor healthy.
- INVALID/MISSING measurements still display unavailable immediately, even within timeout.
- This does not make the ESP32 publish any faster or repair network outages.
