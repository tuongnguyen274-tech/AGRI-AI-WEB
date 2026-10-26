## v0.7.1 — 2026-10-25
- Added pH and EC to dummy plot readings (already supported as analytics metrics).
- Expanded air quality metrics with CO2, PM2.5 and TVOC; no AQI claim.
- Sensor Analytics, Plant Health and Alerts automatically include the additional metrics in plot, zone, greenhouse, and 30-day views.
- No database migration or change to the v0.6.3 floor plan.

## v0.6.3 — Floor plan overview
- Replaced inline sensor metrics in zone/plot cards with numbered status tiles.
- Added green/yellow/red/gray legend and responsive two-zone layout.
- Clicking a plot opens a detail dialog; dummy readings are shown there.
- Real statuses are gray (unknown) until a trusted status computation is implemented.
- 24 positions per zone are UI placeholders, not physical geometry reported by hardware.
- No backend/database changes.

## v0.6.2 — Display verification and cache busting
- Updated `static/styles.css`: high-specificity metric tile grid, responsive layout.
- Updated `static/js/greenhouse.js`: marks plot cards with `data-layout-version="0.6.2"` for verification.
- Updated `static/greenhouse.html`: versioned CSS/JS URLs to bypass stale browser assets.
- No backend or database changes.

## v0.6.1 — Plot card readability fix
- Modified `static/styles.css`: responsive zone/plot grid, vertical cards, metric tiles.
- Modified `static/js/greenhouse.js`: render each sensor with separate label and value elements.
- No API or database changes. Real-mode sensor values remain a future feature.

# AGRI-AI Changelog

## v0.6.0 — Dummy greenhouse and live source selection
- Added `DummyLayout` model and reproducible zone / plot fixture (`dummy_database.py`).
- Added authenticated `POST /api/greenhouses/{id}/dummy/generate`.
- Extended `GET /api/greenhouses/{id}/layout?mode=dummy|real` and `/readings?mode=dummy|real` with an explicit source selector.
- Added a greenhouse dashboard data source switch, Generate / Reset Demo button and plot readings.
- Kept real device ingestion and pairing separate from dummy layout.
- Mode selection is stored per user and greenhouse in browser session storage, not globally on the server.
- Existing tables are preserved; `dummy_layouts` is added automatically on application startup.
- Tests: Python compilation; smoke API tests where dependencies are available. Full Docker and hardware tests are not performed.

## Previous changes
See repository history or prior release archives for v0.5.0 and earlier.


## v0.7.0 — Analytics, health, and alerts
- ADD `analytics_api.py`: scoped last-30-day readings, per-plot daily mean aggregation, greenhouse and zone averages; owner checks.
- ADD separate HTML pages: `plant-health.html`, `sensor-analytics.html`, `alerts.html` and `js/analytics.js`.
- MODIFY `app.py`: API router, page routing, JavaScript allowlist.
- MODIFY `static/greenhouse.html`, `static/js/greenhouse.js`: navigation only; v0.6.3 fixed floor plan preserved.
- MODIFY `static/styles.css`: responsive page layout.
- No database schema changes. Alerts are calculated threshold events, not durable notifications. Vision detection is not implemented.
