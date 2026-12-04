"""Modèles de réponse (contrat de l'API, visible dans OpenAPI)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class SnapshotRef(BaseModel):
    snapshot_id: str
    collected_at: datetime
    status: str


class Vehicle(BaseModel):
    bike_id: str
    vehicle_type_id: str | None = None
    lat: float
    lon: float
    battery_pct: float | None = Field(None, description="Batterie en %, null si inconnue.")
    range_km: float | None = Field(None, description="Autonomie estimée en km, null si inconnue.")
    is_disabled: bool | None = None
    is_reserved: bool | None = None
    is_available: bool = Field(description="Estimation : ni désactivé ni réservé. Pas une garantie commerciale.")
    is_stale: bool
    last_reported: datetime | None = None


class VehicleList(BaseModel):
    snapshot: SnapshotRef | None
    total: int = Field(description="Nombre de véhicules correspondant aux filtres (hors pagination).")
    limit: int
    offset: int
    items: list[Vehicle]


class Weather(BaseModel):
    observed_at: datetime
    temperature_c: float
    humidity_pct: float
    precipitation_mm: float
    wind_speed_kmh: float


class Kpis(BaseModel):
    snapshot: SnapshotRef
    vehicles_total: int
    vehicles_available: int
    vehicles_unavailable: int
    vehicles_disabled: int
    vehicles_reserved: int
    availability_rate_pct: float | None = Field(None, description="null si aucun véhicule.")
    avg_battery_pct: float | None
    avg_range_km: float | None
    low_battery_threshold_pct: float
    low_battery_count: int
    stale_count: int
    weather: Weather | None


class RangeBin(BaseModel):
    from_km: float
    to_km: float
    count: int


class RangeDistribution(BaseModel):
    snapshot: SnapshotRef | None
    bin_km: float
    bins: list[RangeBin]
    unknown_count: int = Field(description="Véhicules sans autonomie connue.")


class StatusCount(BaseModel):
    status: Literal["available", "reserved", "disabled", "unknown"]
    count: int


class BatteryBin(BaseModel):
    from_pct: float
    to_pct: float
    count: int


class BatteryDistribution(BaseModel):
    snapshot: SnapshotRef | None
    bins: list[BatteryBin]
    unknown_count: int = Field(description="Véhicules sans batterie connue.")


class VehicleTypeStat(BaseModel):
    vehicle_type_id: str | None
    count: int
    available: int
    avg_battery_pct: float | None


class SnapshotInfo(SnapshotRef):
    vehicles_received: int
    vehicles_valid: int
    vehicles_rejected: int
    vehicles_duplicates: int
    vehicles_available: int
    vehicles_critical: int
    avg_battery_pct: float | None
    cassandra_loaded: bool
    error_message: str | None


class VehiclePoint(BaseModel):
    snapshot_ts: datetime
    lat: float | None
    lon: float | None
    battery_pct: float | None
    range_km: float | None
    is_available: bool | None


class VehicleHistory(BaseModel):
    bike_id: str
    since: datetime
    until: datetime
    points: list[VehiclePoint]


class KpiPoint(BaseModel):
    snapshot_ts: datetime
    vehicles_valid: int | None
    vehicles_available: int | None
    vehicles_critical: int | None = Field(None, description="null pour les snapshots antérieurs à l'ajout de cet indicateur.")
    avg_battery_pct: float | None


class KpiTimeseries(BaseModel):
    since: datetime
    until: datetime
    points: list[KpiPoint]


class WeatherPoint(Weather):
    snapshot_ts: datetime


class WeatherHistory(BaseModel):
    since: datetime
    until: datetime
    points: list[WeatherPoint]


class DependencyHealth(BaseModel):
    ok: bool
    error: str | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded", "down"] = Field(
        description="ok : tout fonctionne ; degraded : PostgreSQL ok mais Cassandra ou données périmées ; down : PostgreSQL indisponible."
    )
    postgres: DependencyHealth
    cassandra: DependencyHealth
    last_snapshot: SnapshotRef | None = None
    last_snapshot_age_seconds: float | None = None
    data_fresh: bool | None = None


GeoJSON = dict[str, Any]
