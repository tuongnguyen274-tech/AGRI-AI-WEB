"""Demo sensor readings for UI development. Never presented as live sensor data."""
from datetime import datetime, timezone
from sqlalchemy import ForeignKey, DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column
from database import Base

class DummyReading(Base):
    __tablename__ = 'dummy_sensor_readings'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    temperature_c: Mapped[float] = mapped_column(Float)
    humidity_pct: Mapped[float] = mapped_column(Float)
    soil_moisture_pct: Mapped[float] = mapped_column(Float)
    ph: Mapped[float] = mapped_column(Float)
    ec_ms_cm: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

def create_demo_reading(greenhouse_id: int):
    """Deterministic sample values; user can replace them for UI previews."""
    return DummyReading(greenhouse_id=greenhouse_id, temperature_c=26.4,
                        humidity_pct=71.0, soil_moisture_pct=52.0, ph=6.2, ec_ms_cm=1.6)


# Demo layouts are separate from authenticated hardware-discovered zones/plots.
from sqlalchemy import JSON, UniqueConstraint

class DummyLayout(Base):
    __tablename__ = 'dummy_layouts'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), unique=True, index=True)
    zones: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

def build_dummy_zones():
    """Edit this fixture to customize example zones, plots and measurements."""
    plants = [('Tomato', 'Lettuce', 'Basil'), ('Pepper', 'Strawberry', 'Cucumber')]
    zones = []
    for zone_index, crops in enumerate(plants, 1):
        plots = []
        for plot_index, crop in enumerate(crops, 1):
            plots.append({
                'id': f'plot-{plot_index}', 'name': f'Plot {plot_index} · {crop}',
                'metrics': [
                    {'metric': 'air_temperature', 'value': round(24.0 + zone_index + plot_index * 0.6, 1), 'unit': '°C'},
                    {'metric': 'air_humidity', 'value': 60 + zone_index * 3 + plot_index, 'unit': '%'},
                    {'metric': 'soil_moisture', 'value': 45 + plot_index * 4, 'unit': '%'},
                    {'metric': 'light_lux', 'value': 11000 + zone_index * 1200 + plot_index * 800, 'unit': 'lux'},
                    {'metric': 'soil_temperature', 'value': round(22 + zone_index * 0.7 + plot_index * 0.3, 1), 'unit': '°C'},
                    {'metric': 'ph', 'value': round(6.0 + plot_index * 0.1, 2), 'unit': ''},
                    {'metric': 'ec', 'value': round(1.4 + plot_index * 0.12, 2), 'unit': 'mS/cm'},
                    {'metric': 'air_quality', 'value': 530 + zone_index * 28 + plot_index * 17, 'unit': 'raw'},
                ],
            })
        zones.append({'id': f'zone-{zone_index}', 'name': f'Zone {zone_index}', 'plots': plots})
    return zones


# Stored IoT Gateway Simulator history (separate from REAL plot_measurements).
class GatewayReading(Base):
 __tablename__='gateway_readings'
 id:Mapped[int]=mapped_column(primary_key=True)
 greenhouse_id:Mapped[int]=mapped_column(ForeignKey('greenhouses.id',ondelete='CASCADE'),index=True)
 zone_id:Mapped[str]=mapped_column(String(80))
 plot_id:Mapped[str]=mapped_column(String(80))
 metric:Mapped[str]=mapped_column(String(60))
 value:Mapped[float]=mapped_column(Float)
 recorded_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)

