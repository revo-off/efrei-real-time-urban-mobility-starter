"""Historisation Cassandra : une ligne par véhicule et par snapshot (append-only)."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
from cassandra import ConsistencyLevel
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
from cassandra.policies import DCAwareRoundRobinPolicy
from cassandra.concurrent import execute_concurrent_with_args

from data_pipeline.config import Settings
from data_pipeline.storage_postgres import SnapshotSummary
from data_pipeline.transform import WeatherObservation

log = logging.getLogger(__name__)

SCHEMA_PATHS = (
    Path("/app/database/cassandra/schema.cql"),
    Path(__file__).resolve().parents[1] / "database" / "cassandra" / "schema.cql",
)


def _load_schema(keyspace: str) -> list[str]:
    path = next((p for p in SCHEMA_PATHS if p.exists()), None)
    if path is None:
        raise FileNotFoundError("schema.cql introuvable")
    text = path.read_text(encoding="utf-8").replace("{keyspace}", keyspace)
    lines = (line for line in text.splitlines() if not line.strip().startswith("--"))
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


class CassandraStore:
    """Connexion paresseuse : si Cassandra est indisponible, on retente au cycle suivant."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._cluster: Cluster | None = None
        self._session = None
        self._stmts: dict = {}

    def _ensure_session(self):
        if self._session is not None:
            return self._session
        s = self.settings
        cluster = Cluster(
            list(s.cassandra_hosts), port=s.cassandra_port, connect_timeout=15,
            protocol_version=4,  # supporté par Cassandra 3.x/4.x : évite la négociation à la baisse
            execution_profiles={EXEC_PROFILE_DEFAULT: ExecutionProfile(
                load_balancing_policy=DCAwareRoundRobinPolicy(),
                consistency_level=ConsistencyLevel.LOCAL_QUORUM,  # 2 réplicas sur 3
            )},
        )
        try:
            session = cluster.connect()
            for statement in _load_schema(s.cassandra_keyspace):
                session.execute(statement)
            ks = s.cassandra_keyspace  # noms qualifiés : pas de USE (anti-pattern avec prepare)
            self._stmts = {
                "by_hour": session.prepare(
                    f"INSERT INTO {ks}.vehicle_snapshots_by_hour (snapshot_hour, snapshot_ts, bike_id, "
                    "vehicle_type_id, lat, lon, battery_pct, range_km, is_disabled, is_reserved, "
                    "is_available, last_reported) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
                ),
                "by_bike": session.prepare(
                    f"INSERT INTO {ks}.vehicle_history_by_bike (bike_id, month, snapshot_ts, lat, lon, "
                    "battery_pct, range_km, is_available) VALUES (?,?,?,?,?,?,?,?)"
                ),
                "kpi": session.prepare(
                    f"INSERT INTO {ks}.fleet_kpis_by_day (snapshot_date, snapshot_ts, vehicles_valid, "
                    "vehicles_available, vehicles_critical, avg_battery_pct) VALUES (?,?,?,?,?,?)"
                ),
                "weather": session.prepare(
                    f"INSERT INTO {ks}.weather_by_day (snapshot_date, snapshot_ts, observed_at, "
                    "temperature_c, humidity_pct, precipitation_mm, wind_speed_kmh) "
                    "VALUES (?,?,?,?,?,?,?)"
                ),
            }
        except Exception:
            cluster.shutdown()
            raise
        self._cluster, self._session = cluster, session
        return session

    def save_snapshot(
        self,
        summary: SnapshotSummary,
        vehicles: pd.DataFrame,
        weather: WeatherObservation | None,
    ) -> None:
        """Insère le snapshot. Idempotent : même clé primaire -> même ligne réécrite."""
        try:
            session = self._ensure_session()
            ts = summary.collected_at
            hour, month = ts.strftime("%Y-%m-%dT%H"), ts.strftime("%Y-%m")
            day = ts.date()
            st = self._stmts

            by_hour, by_bike = [], []
            for r in vehicles.itertuples(index=False):
                by_hour.append((
                    hour, ts, r.bike_id, r.vehicle_type_id, r.lat, r.lon, r.battery_pct,
                    r.range_km, r.is_disabled, r.is_reserved, bool(r.is_available), r.last_reported,
                ))
                by_bike.append((
                    r.bike_id, month, ts, r.lat, r.lon, r.battery_pct, r.range_km,
                    bool(r.is_available),
                ))
            for key, params in (("by_hour", by_hour), ("by_bike", by_bike)):
                results = execute_concurrent_with_args(
                    session, st[key], params, concurrency=50, raise_on_first_error=True
                )
                for ok, exc in results:
                    if not ok:
                        raise exc
            session.execute(st["kpi"], (
                day, ts, summary.vehicles_valid, summary.vehicles_available,
                summary.vehicles_critical, summary.avg_battery_pct,
            ))
            if weather is not None:
                session.execute(st["weather"], (
                    day, ts, weather.observed_at, weather.temperature_c, weather.humidity_pct,
                    weather.precipitation_mm, weather.wind_speed_kmh,
                ))
        except Exception:
            self.close()  # force une reconnexion propre au prochain cycle
            raise

    def close(self) -> None:
        if self._cluster is not None:
            self._cluster.shutdown()
        self._cluster = self._session = None
        self._stmts = {}
