"""Editable, broad greenhouse demo starting points; NOT crop-specific prescriptions.

Each tuple is (warning_min, warning_max, critical_min, critical_max).
None means that a sensor requires calibration or a time/crop-specific rule.
Values are copied to each greenhouse when it is created; they are never shared.
"""

DEFAULT_THRESHOLDS = {
    'air_temperature': (18.0, 30.0, 12.0, 35.0),     # °C
    'air_humidity': (50.0, 80.0, 35.0, 90.0),       # %RH
    'soil_moisture': (30.0, 75.0, 15.0, 90.0),      # sensor-specific %, demo starting point
    'light_lux': (None, None, None, None),           # night-time needs different limits
    'soil_temperature': (18.0, 29.0, 12.0, 34.0),   # °C
    'ph': (5.8, 7.0, 5.0, 7.8),                     # depends on media and crop
    'ec': (1.0, 2.5, 0.5, 3.5),                     # mS/cm, measurement-method dependent
    'air_quality': (None, None, None, None),        # MQ135 raw ADC is not calibrated
}

THRESHOLD_FIELDS = ('warning_min', 'warning_max', 'critical_min', 'critical_max')


def add_missing_default_profiles(db, greenhouse_id, mode):
    """Add only missing metric rows. Never overwrite values the owner saved."""
    from sqlalchemy import select
    from gateway import MonitoringProfile

    existing = set(db.scalars(
        select(MonitoringProfile.metric).where(
            MonitoringProfile.greenhouse_id == greenhouse_id,
            MonitoringProfile.mode == mode,
        )
    ).all())
    for metric, bounds in DEFAULT_THRESHOLDS.items():
        if metric in existing:
            continue
        values = dict(zip(THRESHOLD_FIELDS, bounds))
        db.add(MonitoringProfile(
            greenhouse_id=greenhouse_id,
            mode=mode,
            metric=metric,
            **values,
        ))
