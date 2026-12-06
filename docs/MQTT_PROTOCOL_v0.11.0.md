# AGRI-AI MQTT protocol v0.11.0 — teammate implementation contract

## Identity and access
- MQTT broker: `mqtt:1883` inside Docker (host-mapped to `127.0.0.1:1883`). Never expose port publicly.
- Give each physical ESP32 a separate MQTT username/password and **broker ACL restricted to its own device ID**.
- Pair the physical device through `/api/device/pair` and provision its **device key** into the existing adapter's private mapping on the backend. The MQTT broker password is **not** the HTTP device key.
- Topic device ID must exactly match `payload.device_id` and the provisioned adapter mapping. No arbitrary topic publishing from the browser.
- QoS 1, retain **false**; application deduplicates by message/command ID.

## Telemetry: device → broker → adapter → FastAPI
Topic: `agri/v1/devices/<DEVICE_ID>/telemetry`

```json
{
  "schema": 1,
  "message_id": "device1-101",
  "device_id": "ESP32-SIM-001",
  "timestamp": "2026-12-03T00:00:00Z",
  "sequence": 101,
  "simulated": true,
  "zone_id": "zone-1",
  "plot_id": "plot-1",
  "metrics": {
    "air_temp_c": {"value": 28.3, "unit": "C", "quality": "OK"},
    "rh_pct": {"value": 65.0, "unit": "%", "quality": "OK"},
    "soil_moisture_pct": {"value": 45, "unit": "%", "quality": "OK"},
    "light_lux": {"value": 12000, "unit": "lux", "quality": "OK"},
    "soil_temp_c": {"value": 26.0, "unit": "C", "quality": "OK"},
    "mq135_raw": {"value": 780, "unit": "ADC", "quality": "OK"}
  }
}
```

Use `simulated=false` for actual hardware, `true` for the virtual ESP32. An `INVALID` or `MISSING` metric must use `value:null`; never substitute zero. MQ135 remains **raw ADC**, NOT CO₂/PM2.5/TVOC ppm.

## Control command: backend → broker → device
Topic: `agri/v1/devices/<DEVICE_ID>/command`

```json
{
  "schema": 1,
  "command_id": "b0c89535-4978-4d7a-886d-f8506cf59cae",
  "device_id": "ESP32-SIM-001",
  "actuator_key": "fan01",
  "action": "ON",
  "expires_at": "2026-12-03T00:00:20+00:00",
  "max_runtime_seconds": null
}
```

`actuator_key` must be pre-registered and authorized, and actions allowed by type:
- Fan, pump, light: `ON`, `OFF`
- Roof/window: `OPEN`, `CLOSE`, `STOP`

**Device requirements:** reject expired commands; keep a bounded dedup cache keyed by `command_id`; apply commands idempotently; implement local motor limit-switch protection and independent pump max-runtime cutoff; fail safely when disconnected. Never replay a retained command.

## Command acknowledgement: device → broker → adapter → backend
Topic: `agri/v1/devices/<DEVICE_ID>/ack`

```json
{
  "schema": 1,
  "command_id": "b0c89535-4978-4d7a-886d-f8506cf59cae",
  "device_id": "ESP32-SIM-001",
  "actuator_key": "fan01",
  "status": "applied",
  "reported_state": "ON",
  "timestamp": "2026-12-03T00:00:03Z",
  "error": null
}
```

Allowed status: `acknowledged`, `applied`, or `failed`. Only `applied` plus the matching `reported_state` confirms execution; `acknowledged` alone is NOT success. On failure set `status=failed`, `error` message. Also publish the **state-report** JSON on `agri/v1/devices/<DEVICE_ID>/state` to keep reported actuator state synchronized. The state topic uses this schema:

```json
{
  "schema": 1,
  "device_id": "ESP32-SIM-001",
  "actuator_key": "pump01",
  "reported_state": "OFF",
  "timestamp": "2026-12-03T00:00:12Z",
  "reason": "local_max_runtime",
  "last_command_id": null
}
```

This can represent a spontaneous hardware safety cutoff, even without a new backend command. It updates **reported state only**, not command-applied status. It must be device-authenticated, timely, and not older than the previous state report.

## Command lifecycle
`pending` (queued) → `published` (broker accepted) → `acknowledged` (optional) → `applied` / `failed` / `timed_out`. Published status does not claim an actuator switched. Commands older than TTL must not be acted on. Backend maintains requested and last reported states separately.

## Additional notes
- Heartbeat/connection: the current backend infers connectivity from recent telemetry (45 sec fresh; >180 sec disconnected). A dedicated heartbeat schema is not implemented in this release.
- New event types in MQTT Debug: telemetry, command TX, command ack, reported state. Known-device adapter validation rejects are saved as sanitized events; unknown pre-auth messages and broker connection events remain in service logs.
- This document is a protocol for your hardware teammate; it is NOT a claim that physical firmware has been modified or tested.
