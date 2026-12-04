"""Persistance PostgreSQL : journal des snapshots, état courant des véhicules, météo."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

from data_pipeline.config import Settings
from data_pipeline.transform import WeatherObservation

log = logging.getLogger(__name__)


@dataclass
class SnapshotSummary:
    snapshot_id: UUID
    collected_at: datetime
    status: str  # success | partial | failed
    vehicles_received: int = 0
    vehicles_valid: int = 0
    vehicles_rejected: int = 0
    vehicles_duplicates: int = 0
    vehicles_available: int = 0
    vehicles_critical: int = 0
    avg_battery_pct: float | None = None
    error_message: str | None = None


def connect(settings: Settings):
    return psycopg2.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
        connect_timeout=10,
    )


_INSERT_SNAPSHOT = """
INSERT INTO snapshots (snapshot_id, collected_at, status, vehicles_received, vehicles_valid,
    vehicles_rejected, vehicles_duplicates, vehicles_available, vehicles_critical, avg_battery_pct,
    error_message)
VALUES (%(snapshot_id)s, %(collected_at)s, %(status)s, %(vehicles_received)s, %(vehicles_valid)s,
    %(vehicles_rejected)s, %(vehicles_duplicates)s, %(vehicles_available)s, %(vehicles_critical)s,
    %(avg_battery_pct)s,
    %(error_message)s)
ON CONFLICT (snapshot_id) DO NOTHING
"""

_UPSERT_VEHICLES = """
INSERT INTO vehicles (bike_id, vehicle_type_id, lat, lon, battery_pct, range_km, is_disabled,
    is_reserved, is_available, is_stale, last_reported, last_snapshot_id, updated_at)
VALUES %s
ON CONFLICT (bike_id) DO UPDATE SET
    vehicle_type_id = EXCLUDED.vehicle_type_id, lat = EXCLUDED.lat, lon = EXCLUDED.lon,
    battery_pct = EXCLUDED.battery_pct, range_km = EXCLUDED.range_km,
    is_disabled = EXCLUDED.is_disabled, is_reserved = EXCLUDED.is_reserved,
    is_available = EXCLUDED.is_available, is_stale = EXCLUDED.is_stale,
    last_reported = EXCLUDED.last_reported, last_snapshot_id = EXCLUDED.last_snapshot_id,
    updated_at = EXCLUDED.updated_at
"""

_INSERT_WEATHER = """
INSERT INTO weather_observations (snapshot_id, observed_at, latitude, longitude, temperature_c,
    humidity_pct, precipitation_mm, wind_speed_kmh)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (snapshot_id) DO NOTHING
"""


def save_snapshot(
    conn,
    summary: SnapshotSummary,
    vehicles: pd.DataFrame | None = None,
    weather: WeatherObservation | None = None,
) -> None:
    """Écrit un snapshot dans UNE transaction : tout ou rien.

    Le snapshot est inséré en premier (clé étrangère des autres tables). Les véhicules sont
    upsertés par bike_id : l'état courant est écrasé, l'historique vit dans Cassandra.
    """
    with conn, conn.cursor() as cur:  # `with conn` = commit/rollback automatique
        cur.execute(_INSERT_SNAPSHOT, {**summary.__dict__, "snapshot_id": str(summary.snapshot_id)})
        if vehicles is not None and not vehicles.empty:
            rows = [
                (
                    r.bike_id, r.vehicle_type_id, r.lat, r.lon, r.battery_pct, r.range_km,
                    r.is_disabled, r.is_reserved, bool(r.is_available), bool(r.is_stale),
                    r.last_reported, str(summary.snapshot_id), summary.collected_at,
                )
                for r in vehicles.itertuples(index=False)
            ]
            execute_values(cur, _UPSERT_VEHICLES, rows, page_size=1000)
        if weather is not None:
            cur.execute(_INSERT_WEATHER, (
                str(summary.snapshot_id), weather.observed_at, weather.latitude,
                weather.longitude, weather.temperature_c, weather.humidity_pct,
                weather.precipitation_mm, weather.wind_speed_kmh,
            ))


def mark_cassandra_loaded(conn, snapshot_id: UUID) -> None:
    with conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE snapshots SET cassandra_loaded = TRUE WHERE snapshot_id = %s",
            (str(snapshot_id),),
        )
