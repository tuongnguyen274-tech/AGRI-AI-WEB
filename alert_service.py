"""Create and update greenhouse alerts.

The same problem should update one existing alert instead of making many copies.
An alert only resolves after two normal observations.
"""

from datetime import datetime, timezone

from sqlalchemy import select

from gateway import describe_threshold, evaluate, profile_for
from database import Greenhouse
from operations import Alert



ACTIVE_STATES = ('active', 'acknowledged')
NORMAL_READINGS_TO_RESOLVE = 2


def find_open_alert(db, greenhouse_id, fingerprint):
    """Find the current alert for one specific greenhouse problem."""
    query = (
        select(Alert)
        .where(
            Alert.greenhouse_id == greenhouse_id,
            Alert.fingerprint == fingerprint,
            Alert.lifecycle.in_(ACTIVE_STATES),
        )
        .order_by(Alert.id.desc())
        .with_for_update()
    )
    open_alerts = db.scalars(query).all()
    if not open_alerts:
        return None

    # Reconcile older duplicate open rows without deleting alert history.
    # The newest record remains the one ongoing problem.
    latest = open_alerts[0]
    for duplicate in open_alerts[1:]:
        duplicate.lifecycle = 'resolved'
        duplicate.resolved_at = latest.last_seen_at
    return latest


def update_alert(
    db,
    *,
    greenhouse_id,
    fingerprint,
    severity,
    metric,
    message,
    source,
    zone_id=None,
    plot_id=None,
    device_id=None,
    value=None,
    threshold=None,
    occurred_at=None,
):
    """Create, update or resolve one alert; the caller commits the transaction."""
    now = occurred_at or datetime.now(timezone.utc)
    # Serialize alert updates for one greenhouse. On PostgreSQL this row lock
    # prevents two workers from inserting the same open problem together.
    db.scalar(
        select(Greenhouse.id)
        .where(Greenhouse.id == greenhouse_id)
        .with_for_update()
    )
    alert = find_open_alert(db, greenhouse_id, fingerprint)

    # severity=None means the monitored condition was normal this time.
    if severity is None:
        if alert is None:
            return None

        alert.recovery_streak += 1
        if alert.recovery_streak >= NORMAL_READINGS_TO_RESOLVE:
            alert.lifecycle = 'resolved'
            alert.resolved_at = now
        return alert

    # The problem is still present: update the same alert.
    if alert is not None:
        prev_severity = alert.severity
        alert.last_seen_at = now
        alert.recovery_streak = 0
        alert.occurrences += 1
        alert.value = value
        alert.threshold = threshold
        alert.message = message
        alert.severity = severity
        db.flush()
        # Chỗ alert đã tồn tại và chuyển sang critical:
        if prev_severity != 'critical' and severity == 'critical':
            from proactive_ai_service import trigger_proactive_alert_analysis
            trigger_proactive_alert_analysis(alert.id)
        return alert

    # This is a new problem, or a new occurrence after an old one resolved.
    alert = Alert(
        greenhouse_id=greenhouse_id,
        fingerprint=fingerprint,
        severity=severity,
        metric=metric,
        message=message,
        source=source,
        zone_id=zone_id,
        plot_id=plot_id,
        device_id=device_id,
        value=value,
        threshold=threshold,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(alert)
    db.flush()
    from proactive_ai_service import trigger_proactive_alert_analysis
    trigger_proactive_alert_analysis(alert.id)
    return alert


def measurement_alert(
    db,
    greenhouse_id,
    mode,
    metric,
    value,
    quality,
    zone_id,
    plot_id,
    device_id,
    source,
):
    """Classify one sensor measurement and update its corresponding alert."""
    fingerprint = f'sensor:{zone_id}:{plot_id}:{metric}'
    threshold = profile_for(db, greenhouse_id, mode).get(metric)

    classification = 'unknown'
    if quality == 'OK':
        classification = evaluate(value, threshold)

    if quality in ('INVALID', 'MISSING'):
        severity = 'warning'
        message = f'{metric}: {quality.lower()} sensor data'
    elif classification in ('warning', 'critical'):
        severity = classification
        message = f'{metric}: {describe_threshold(value, threshold, classification)}'
    else:
        severity = None
        message = ''

    return update_alert(
        db,
        greenhouse_id=greenhouse_id,
        fingerprint=fingerprint,
        severity=severity,
        metric=metric,
        message=message,
        source=source,
        zone_id=zone_id,
        plot_id=plot_id,
        device_id=device_id,
        value=value,
    )

