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
