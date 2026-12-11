"""Strict MQTT telemetry contract and authenticated, idempotent database ingestion."""
import math
import re
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database import Greenhouse, IoTDevice, Zone, Plot, PlotMeasurement, TelemetryReceipt, SensorQualityEvent

IDENT = r'^[A-Za-z0-9_-]+$'
METRICS = {
    'air_temp_c': ('air_temperature', 'C', -20, 80),
    'rh_pct': ('air_humidity', '%', 0, 100),
    'soil_moisture_pct': ('soil_moisture', '%', 0, 100),
    'light_lux': ('light_lux', 'lux', 0, 200000),
    'soil_temp_c': ('soil_temperature', 'C', -20, 80),
    'mq135_raw': ('air_quality', 'ADC', 0, 4095),
}

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')

class Reading(Strict):
    value: float | None
    unit: str
    quality: str

class Telemetry(Strict):
    schema_version: int = Field(alias='schema')
    message_id: str = Field(min_length=1, max_length=100, pattern=IDENT)
    device_id: str = Field(min_length=3, max_length=100, pattern=IDENT)
    timestamp: datetime
    sequence: int = Field(ge=0)
    simulated: bool
    zone_id: str = Field(min_length=1, max_length=80, pattern=IDENT)
    plot_id: str = Field(min_length=1, max_length=80, pattern=IDENT)
    metrics: dict[str, Reading] = Field(min_length=1, max_length=12)

    @model_validator(mode='after')
    def validate_payload(self):
        if self.schema_version != 1: raise ValueError('Unsupported schema')
        if self.timestamp.tzinfo is None: raise ValueError('Timezone required')
        now = datetime.now(timezone.utc)
        if not now - timedelta(days=7) <= self.timestamp <= now + timedelta(minutes=5):
            raise ValueError('Timestamp outside accepted window')
        for name, r in self.metrics.items():
            if name not in METRICS: raise ValueError(f'Unknown metric {name}')
            _, unit, low, high = METRICS[name]
            if r.unit != unit: raise ValueError(f'Invalid unit for {name}: expected {unit}')
            if r.quality not in ('OK', 'INVALID', 'MISSING'): raise ValueError('Invalid quality')
            if r.quality == 'OK':
                if r.value is None or not math.isfinite(r.value) or not low <= r.value <= high:
                    raise ValueError(f'Invalid value for {name}')
                if name == 'mq135_raw' and not r.value.is_integer():
                    raise ValueError('MQ135 ADC must be an integer')
            elif r.value is not None:
                raise ValueError('Invalid or missing readings must have null value')
        return self

def save_telemetry(db, device: IoTDevice, incoming: Telemetry):
    if incoming.device_id != device.hardware_id:
        raise HTTPException(403, 'MQTT device identity does not match paired credential')
    if device.hardware_id.upper().startswith('ESP32-SIM-') and not incoming.simulated:
        raise HTTPException(422, 'Simulator device must remain SIMULATED')
    if not db.get(Greenhouse, device.greenhouse_id):
        raise HTTPException(403, 'Paired greenhouse not found')
    # Do not let virtual MQTT hardware impersonate or mix with physical devices.
    if incoming.simulated != device.hardware_id.startswith('ESP32-SIM-'):
        raise HTTPException(422, 'SIMULATED provenance must match provisioned hardware identity')
    others = db.scalars(select(IoTDevice.hardware_id).where(
        IoTDevice.greenhouse_id == device.greenhouse_id, IoTDevice.id != device.id)).all()
    if any(other.startswith('ESP32-SIM-') != incoming.simulated for other in others):
        raise HTTPException(409, 'Do not mix virtual ESP32 and physical devices in one greenhouse')
    already = db.scalar(select(TelemetryReceipt.id).where(
        TelemetryReceipt.device_id == device.id, TelemetryReceipt.message_id == incoming.message_id))
    if already is not None:
        return {'ok': True, 'duplicate': True, 'measurements_saved': 0}
    try:
        db.add(TelemetryReceipt(device_id=device.id, message_id=incoming.message_id, sequence=incoming.sequence))
        db.flush()  # Database unique constraint wins concurrent QoS 1 redelivery races.
        zone = db.scalar(select(Zone).where(Zone.greenhouse_id == device.greenhouse_id,
                                            Zone.external_id == incoming.zone_id))
        if zone is None:
            zone = Zone(greenhouse_id=device.greenhouse_id, external_id=incoming.zone_id, name=incoming.zone_id)
            db.add(zone); db.flush()
        plot = db.scalar(select(Plot).where(Plot.zone_id == zone.id, Plot.external_id == incoming.plot_id))
        if plot is None:
            plot = Plot(zone_id=zone.id, external_id=incoming.plot_id, name=incoming.plot_id)
            db.add(plot); db.flush()
        count = 0
        for name, reading in incoming.metrics.items():
            canonical, _, _, _ = METRICS[name]
            db.add(SensorQualityEvent(device_id=device.id, plot_id=plot.id, metric=canonical,
                value=reading.value, unit=reading.unit, quality=reading.quality,
                provenance='SIMULATED' if incoming.simulated else 'REAL',
                message_id=incoming.message_id, recorded_at=incoming.timestamp))
            if reading.quality != 'OK': continue  # Invalid/missing stay null in event log.
            db.add(PlotMeasurement(device_id=device.id, plot_id=plot.id, metric=canonical,
                value=reading.value, unit=reading.unit, recorded_at=incoming.timestamp,
                provenance='SIMULATED' if incoming.simulated else 'REAL', quality=reading.quality,
                message_id=incoming.message_id, received_at=datetime.now(timezone.utc)))
            count += 1
        device.last_seen_at = datetime.now(timezone.utc)
        # Persist actual threshold/quality alerts in the same transaction.
        from alert_service import measurement_alert
        from operations import MqttEvent
        for key, reading in incoming.metrics.items():
            metric_id = METRICS[key][0]
            measurement_alert(db, device.greenhouse_id, 'real', metric_id,
                              reading.value, reading.quality,
                              incoming.zone_id, incoming.plot_id, device.id,
                              'SIMULATED' if incoming.simulated else 'REAL')
        db.add(MqttEvent(greenhouse_id=device.greenhouse_id, device_id=device.id,
             direction='RX', topic=f'agri/v1/devices/{device.hardware_id}/telemetry',
             event_type='sensor_telemetry', qos=1, message_id=incoming.message_id,
             source='SIMULATED' if incoming.simulated else 'REAL',
             processing_status='accepted', payload={'zone_id':incoming.zone_id,
             'plot_id':incoming.plot_id,'quality':{k:r.quality for k,r in incoming.metrics.items()},
             'sequence':incoming.sequence}))
        db.commit()
        return {'ok': True, 'duplicate': False, 'measurements_saved': count, 'greenhouse_id': device.greenhouse_id}
    except IntegrityError:
        db.rollback()
        exists = db.scalar(select(TelemetryReceipt.id).where(
            TelemetryReceipt.device_id == device.id, TelemetryReceipt.message_id == incoming.message_id))
        if exists is not None: return {'ok': True, 'duplicate': True, 'measurements_saved': 0}
        raise
