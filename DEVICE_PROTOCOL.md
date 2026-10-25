# AGRI-AI device pairing and layout protocol

1. Owner logs in, opens their greenhouse overview, and clicks **Generate device pairing code**. The code expires in 10 minutes.
2. During provisioning, device calls `POST /api/device/pair` with header `X-Agri-Client: web` and JSON `{"code":"<ONE_TIME_CODE>","hardware_id":"ESP32-001"}`. Store the returned `device_key` securely. Only provision over HTTPS on real networks.
3. Device submits measurements and layout to `POST /api/device/ingest` with `X-Device-Key: <DEVICE_KEY>` and JSON:

```json
{
  "zones": [
    {"id":"zone-1","name":"Zone 1","plots":[
      {"id":"plot-1","name":"Tomatoes","metrics":[
        {"metric":"air_temperature","value":27.5,"unit":"C"},
        {"metric":"soil_moisture","value":54,"unit":"%"}
      ]},
      {"id":"plot-2","name":"Lettuce","metrics":[]}
    ]},
    {"id":"zone-2","name":"Zone 2","plots":[
      {"id":"plot-1","name":"Basil","metrics":[]}
    ]}
  ]
}
```

4. The backend resolves greenhouse ownership **from the device credential**, never from a greenhouse ID inside the message. A device cannot self-assign to another greenhouse. New zone/plot identifiers are created, existing ones updated. Identifiers are scoped to greenhouse/zone; omit a greenhouse claim in device payload.
5. Browser loads `GET /api/greenhouses/{id}/layout` (owner session required) and draws the zone/plot cards. Refresh the page to see an updated layout.

**Production follow-ups:** use authenticated provisioning (e.g. hardware attestation or manufacturer credentials), HTTPS, per-device revocation/rotation, request quotas, payload size limits, telemetry retention, migrations and auditing. This version does not yet include a device management/revocation interface; protect provisioned credentials. This layout is logical only; there are no physical coordinates unless future messages include them.
