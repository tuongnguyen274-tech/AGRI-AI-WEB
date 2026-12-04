"""Device command safety checks and feedback processing.

Important difference:
    published = MQTT message sent
    applied   = the actual device reported that it performed the command
"""

import uuid
from datetime import timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from alert_service import update_alert
from database import IoTDevice
from operations import Actuator, DeviceCommand, now_utc


KINDS = {'fan', 'pump', 'light', 'roof'}
ACTIONS = {
    'fan': {'ON', 'OFF'},
    'pump': {'ON', 'OFF'},
    'light': {'ON', 'OFF'},
    'roof': {'OPEN', 'CLOSE', 'STOP'},
}
TERMINAL = {'applied', 'failed', 'timed_out'}
WAITING_FOR_DEVICE = ('pending', 'published', 'acknowledged')
DEVICE_OFFLINE_AFTER_SECONDS = 45


def utc_datetime(value):
    """PostgreSQL may return a timestamp without timezone information."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def check_no_pending_command(db, actuator_id):
    """Do not send another command before the earlier one finishes."""
    query = select(DeviceCommand.id).where(
        DeviceCommand.actuator_id == actuator_id,
        DeviceCommand.status.in_(WAITING_FOR_DEVICE),
    )
    if db.scalar(query):
        raise HTTPException(409, 'A previous command is still awaiting device feedback')


def check_device_online(db, actuator):
    device = db.get(IoTDevice, actuator.device_id)
    if device is None or device.last_seen_at is None:
        raise HTTPException(409, 'No recent device heartbeat')

    age_seconds = (now_utc() - utc_datetime(device.last_seen_at)).total_seconds()
    if age_seconds > DEVICE_OFFLINE_AFTER_SECONDS:
        raise HTTPException(409, 'Device offline or stale; command blocked')


def enqueue_command(db, actuator: Actuator, action: str, *, source='MANUAL', timeout=20):
    """Validate a requested action, then save it as PENDING (not applied)."""
    if not actuator.authorized:
        raise HTTPException(403, 'Actuator has not been explicitly authorized')

    if action not in ACTIONS[actuator.kind]:
        raise HTTPException(422, 'Invalid action for this actuator')

    if source == 'MANUAL' and actuator.mode != 'manual':
        raise HTTPException(409, 'Set actuator to manual mode first')
    if source == 'AUTO' and actuator.mode != 'auto':
        raise HTTPException(409, 'Actuator is not in auto mode')

    check_no_pending_command(db, actuator.id)
    check_device_online(db, actuator)

    # A pump must always have a configured runtime limit.
    if actuator.kind == 'pump' and action == 'ON':
        if not 1 <= actuator.max_runtime_seconds <= 120:
            raise HTTPException(422, 'Set pump maximum runtime to 1–120 seconds')

    command = DeviceCommand(
        id=str(uuid.uuid4()),
        greenhouse_id=actuator.greenhouse_id,
        actuator_id=actuator.id,
        device_id=actuator.device_id,
        action=action,
        status='pending',
        source=source,
        expires_at=now_utc() + timedelta(seconds=timeout),
    )
    db.add(command)
    actuator.requested_state = action
    return command


def apply_feedback(db, device, body, *, qos=1, topic=''):
    """Process an authenticated device ACK or state report."""
    query = (
        select(DeviceCommand)
        .where(
            DeviceCommand.id == body.command_id,
            DeviceCommand.device_id == device.id,
        )
        .with_for_update()
    )
    command = db.scalar(query)
    if command is None:
        raise HTTPException(404, 'Unknown command/device combination')

    actuator = db.get(Actuator, command.actuator_id)
    if actuator is None or actuator.actuator_key != body.actuator_key:
        raise HTTPException(422, 'Actuator mismatch')

    if command.status in TERMINAL:
        return {'status': command.status, 'duplicate': True}

    if now_utc() > utc_datetime(command.expires_at):
        command.status = 'timed_out'
        command.resolved_at = now_utc()
        return {'status': 'timed_out', 'duplicate': False}

    if body.status == 'acknowledged':
        command.acknowledged_at = now_utc()
        command.status = 'acknowledged'

    elif body.status == 'applied':
        if body.reported_state not in ACTIONS.get(actuator.kind, set()):
            raise HTTPException(422, 'Applied feedback must match requested action')
        if body.reported_state != command.action:
            raise HTTPException(422, 'Applied feedback must match requested action')

        actuator.reported_state = body.reported_state
        actuator.reported_at = now_utc()
        command.acknowledged_at = command.acknowledged_at or now_utc()
        command.resolved_at = now_utc()
        command.status = 'applied'
        update_alert(
            db,
            greenhouse_id=command.greenhouse_id,
            fingerprint=f'command:{command.id}',
            severity=None,
            metric='device_command',
            message='',
            source='SIMULATED' if device.hardware_id.startswith('ESP32-SIM-') else 'REAL',
        )

    elif body.status == 'failed':
        command.status = 'failed'
        command.error = (body.error or 'Device reported failure')[:255]
        command.resolved_at = now_utc()
        update_alert(
            db,
            greenhouse_id=command.greenhouse_id,
            fingerprint=f'command:{command.id}',
            severity='warning',
            metric='device_command',
            message=command.error,
            source='SIMULATED' if device.hardware_id.startswith('ESP32-SIM-') else 'REAL',
            device_id=device.id,
        )

    return {'status': command.status, 'duplicate': False}
