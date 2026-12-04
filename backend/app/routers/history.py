"""Endpoints d'historique (Cassandra) : trajectoire d'un véhicule, séries KPI, météo."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query

from ..db import CassandraDB
from ..deps import get_cassandra
from ..errors import ApiError, ErrorResponse
from ..schemas import (
    KpiPoint, KpiTimeseries, VehicleHistory, VehiclePoint, WeatherHistory, WeatherPoint,
)

router = APIRouter(tags=["Historique"])
CASS = Annotated[CassandraDB, Depends(get_cassandra)]
MAX_WINDOW = timedelta(days=31)
UNAVAILABLE = {503: {"model": ErrorResponse, "description": "Base de données indisponible."}}

Since = Annotated[datetime | None, Query(description="Début (ISO 8601 ; UTC si sans fuseau). Défaut : until - 24 h.")]
Until = Annotated[datetime | None, Query(description="Fin (ISO 8601 ; UTC si sans fuseau). Défaut : maintenant.")]


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _window(since: datetime | None, until: datetime | None) -> tuple[datetime, datetime]:
    end = _utc(until) if until else datetime.now(timezone.utc)
    start = _utc(since) if since else end - timedelta(hours=24)
    if start >= end:
        raise ApiError(422, "validation_error", "since doit être antérieur à until.")
    if end - start > MAX_WINDOW:
        raise ApiError(422, "validation_error", "La fenêtre demandée ne peut pas dépasser 31 jours.")
    return start, end


def _naive(value: datetime) -> datetime:
    """Le pilote Cassandra lit un datetime naïf comme de l'UTC."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _months_desc(start: datetime, end: datetime) -> list[str]:
    months, cursor = [], date(end.year, end.month, 1)
    while cursor >= date(start.year, start.month, 1):
        months.append(cursor.strftime("%Y-%m"))
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    return months


def _days_desc(start: datetime, end: datetime) -> list[date]:
    return [end.date() - timedelta(days=i) for i in range((end.date() - start.date()).days + 1)]


def _aware(value: Any) -> datetime:
    return _utc(value)


@router.get("/vehicles/{bike_id}/history", response_model=VehicleHistory, responses=UNAVAILABLE,
            summary="Historique d'un véhicule (batterie, position, disponibilité)")
def vehicle_history(
    cassandra: CASS,
    bike_id: Annotated[str, Path(min_length=1, max_length=200)],
    since: Since = None,
    until: Until = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 2000,
) -> VehicleHistory:
    """Points triés par date croissante (prêts pour un graphique). Un véhicule sans historique
    sur la période renvoie une liste vide, pas une erreur."""
    start, end = _window(since, until)
    points: list[VehiclePoint] = []
    for month in _months_desc(start, end):  # mois récents d'abord : on s'arrête à `limit`
        rows = cassandra.execute(
            "SELECT snapshot_ts, lat, lon, battery_pct, range_km, is_available "
            "FROM vehicle_history_by_bike WHERE bike_id = %s AND month = %s "
            "AND snapshot_ts >= %s AND snapshot_ts <= %s LIMIT %s",
            (bike_id, month, _naive(start), _naive(end), limit - len(points)),
        )
        points += [
            VehiclePoint(
                snapshot_ts=_aware(r.snapshot_ts), lat=r.lat, lon=r.lon,
                battery_pct=_r(r.battery_pct), range_km=_r(r.range_km, 3),
                is_available=r.is_available,
            )
            for r in rows
        ]
        if len(points) >= limit:
            break
    points.reverse()
    return VehicleHistory(bike_id=bike_id, since=start, until=end, points=points)


@router.get("/timeseries/kpis", response_model=KpiTimeseries, responses=UNAVAILABLE,
            summary="Série temporelle des KPI de flotte")
def kpi_timeseries(cassandra: CASS, since: Since = None, until: Until = None) -> KpiTimeseries:
    start, end = _window(since, until)
    points: list[KpiPoint] = []
    for day in _days_desc(start, end):
        rows = cassandra.execute(
            "SELECT snapshot_ts, vehicles_valid, vehicles_available, vehicles_critical, avg_battery_pct "
            "FROM fleet_kpis_by_day WHERE snapshot_date = %s AND snapshot_ts >= %s AND snapshot_ts <= %s",
            (day, _naive(start), _naive(end)),
        )
        points += [
            KpiPoint(
                snapshot_ts=_aware(r.snapshot_ts), vehicles_valid=r.vehicles_valid,
                vehicles_available=r.vehicles_available, vehicles_critical=r.vehicles_critical,
                avg_battery_pct=_r(r.avg_battery_pct),
            )
            for r in rows
        ]
    points.sort(key=lambda p: p.snapshot_ts)
    return KpiTimeseries(since=start, until=end, points=points)


@router.get("/weather/history", response_model=WeatherHistory, responses=UNAVAILABLE,
            summary="Historique météo")
def weather_history(cassandra: CASS, since: Since = None, until: Until = None) -> WeatherHistory:
    start, end = _window(since, until)
    points: list[WeatherPoint] = []
    for day in _days_desc(start, end):
        rows = cassandra.execute(
            "SELECT snapshot_ts, observed_at, temperature_c, humidity_pct, precipitation_mm, "
            "wind_speed_kmh FROM weather_by_day WHERE snapshot_date = %s "
            "AND snapshot_ts >= %s AND snapshot_ts <= %s",
            (day, _naive(start), _naive(end)),
        )
        points += [
            WeatherPoint(
                snapshot_ts=_aware(r.snapshot_ts), observed_at=_aware(r.observed_at),
                temperature_c=_r(r.temperature_c), humidity_pct=_r(r.humidity_pct),
                precipitation_mm=_r(r.precipitation_mm), wind_speed_kmh=_r(r.wind_speed_kmh),
            )
            for r in rows
        ]
    points.sort(key=lambda p: p.snapshot_ts)
    return WeatherHistory(since=start, until=end, points=points)


def _r(value: Any, digits: int = 1) -> float | None:
    """Les float Cassandra (32 bits) donnent 18.200000762939453 : on arrondit à l'affichage."""
    return None if value is None else round(float(value), digits)
