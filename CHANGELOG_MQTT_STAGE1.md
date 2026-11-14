# MQTT Stage 1 changelog — additive preview

**Added:** `telemetry.py`, `mqtt_adapter.py`, `compose.adapter.yml`, `mqtt/config/acl`, `mqtt/private/.gitignore`, `migrations/001_mqtt_telemetry.sql`, `migrations/001_mqtt_telemetry_rollback.sql`, `tests/test_telemetry.py`, `MQTT_STAGE1_SETUP.md`, this changelog.

**Modified (replace with ZIP copies):** `app.py`, `database.py`, `requirements.txt`, `static/js/greenhouse.js`, `mqtt/config/mosquitto.conf`, `esp32_simulator.py` (simulator username default changed).

**Removed:** none. The user must **manually** retire the legacy `mqtt_test` MQTT login and rotate its password on their PC (instructions in setup guide).

**Unchanged:** `docker-compose.yml`, all individual `static/*.html` files, `static/styles.css`, v0.6.3 floor-plan rendering/24-slot arrangement, `sensor_database.py`, `analytics_api.py`, `dummy_database.py`, `DEVICE_PROTOCOL.md`, existing user accounts, greenhouse/plot records, volumes, `.env` (not included), and all preexisting secrets (not included).

**Known limits:** No live broker or existing PostgreSQL instance was available in the build workspace. The ZIP is a development deliverable requiring local migration, provisioning, scenario tests, ACL password rotation and restart verification. The adapter does not yet queue MQTT messages if FastAPI is unreachable; broker QoS 1 alone is not end-to-end exactly-once delivery. Invalid readings are omitted from numeric measurements rather than stored as a full invalid-event log. Historical Real Mode analytics still aggregate recorded readings by UTC day; the Overview shows the new freshness-aware latest measurements.
