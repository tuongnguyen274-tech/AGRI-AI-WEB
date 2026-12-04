# AGRI-AI v0.11.8 — Settings cleanup + Delete crop

## Installation

Source baseline: v0.11.7 (includes all prior patches).

1. Back up the existing project folder and PostgreSQL data.
2. Extract the patch into `D:\classies\DOAN\AGRI-AI-WEB` and replace matching files, preserving paths.
3. Run in PowerShell:

```powershell
cd "D:\classies\DOAN\AGRI-AI-WEB"
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml up -d --build web
```

4. Open `http://localhost:8000` and press Ctrl+Shift+R once.

## Files

- REPLACE `static/settings.html` — remove Personal display preferences and Connected greenhouse / Sensor status panels, retaining the threshold editor.
- ADD `static/js/settings_page.js` — small, Settings-only heading and badge loader (instead of the obsolete `workspace.js` on Settings).
- REPLACE `static/growth-simulation.html` — adds Delete crop button next to Save stage.
- REPLACE `static/js/growth.js` — confirms then deletes the selected crop; refreshes the list.
- REPLACE `growth_api.py` — owner-checked `DELETE /api/greenhouses/{greenhouse_id}/growth/batches/{batch_id}`.
- ADD `tests/test_growth_delete.py` — isolated ownership/cascade test.

## Deletion behavior

Deleting a planting batch also deletes only its associated weekly check-ins and farming notes, due to existing ON DELETE CASCADE constraints in migration 005. It does not delete a greenhouse, plots, sensors, or sensor history. There is no recovery button; restore from a DB backup if you deleted a batch by mistake.

## No migration

No new database tables or schema changes; existing migration 005 already sets cascades.

## Verification

- Settings should show the monitoring threshold editor, without either removed info panel.
- Plant Growth > Current crop: select a crop, click Delete crop, and confirm.
- The chosen crop should disappear, and other crops should remain.
- Try canceling the confirmation: the crop should remain.

## Rollback

Restore the five modified/added application files from your project backup, then rebuild `web`. Crop deletions cannot be undone by rolling back code; recover them from a database backup if needed.

## Safety

Do not overwrite `.env` or private MQTT files; do not use `docker compose down -v`.
No change to MQTT, greenhouse layout, the v0.6.3 floor plan, thresholds, or PostgreSQL sensor readings.
