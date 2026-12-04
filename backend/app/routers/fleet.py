"""Endpoints de l'état courant (PostgreSQL) : KPI, véhicules, carte, statistiques, météo."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query

from ..db import Postgres
from ..deps import fetch_all, fetch_one, get_pg, latest_snapshot
from ..errors import ApiError, ErrorResponse
from ..filters import Filters
from ..schemas import (
    BatteryBin, BatteryDistribution, GeoJSON, Kpis, SnapshotInfo, SnapshotRef, Vehicle,
    VehicleList, VehicleTypeStat, Weather,
)

router = APIRouter()
PG = Annotated[Postgres, Depends(get_pg)]

VEHICLE_COLUMNS = (
    "bike_id, vehicle_type_id, lat, lon, battery_pct, range_km, is_disabled, is_reserved, "
    "is_available, is_stale, last_reported"
)
# Liste blanche : le nom de colonne trié est inséré dans le SQL, jamais une valeur client brute.
SORT_COLUMNS = {
    "bike_id": "bike_id", "battery_pct": "battery_pct", "range_km": "range_km",
    "last_reported": "last_reported",
}
NO_DATA = {404: {"model": ErrorResponse, "description": "Aucune collecte disponible."}}


def _ref(snapshot: dict[str, Any] | None) -> SnapshotRef | None:
    if snapshot is None:
        return None
    return SnapshotRef(
        snapshot_id=str(snapshot["snapshot_id"]), collected_at=snapshot["collected_at"],
        status=snapshot["status"],
    )


def _require_snapshot(pg: Postgres) -> dict[str, Any]:
    snapshot = latest_snapshot(pg)
    if snapshot is None:
        raise ApiError(404, "no_data", "Aucune collecte disponible pour le moment.")
    return snapshot


def _round(value: Any, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


@router.get("/kpis", response_model=Kpis, tags=["KPI"], responses=NO_DATA,
            summary="Indicateurs clés du parc (dernier snapshot)")
def kpis(
    pg: PG,
    filters: Filters,
    low_battery_threshold: Annotated[
        float, Query(ge=0, le=100, description="Seuil (%) en dessous duquel la batterie est faible.")
    ] = 20,
) -> Kpis:
    """Les filtres s'appliquent aux KPI : le tableau de bord reste cohérent avec la carte."""
    snapshot = _require_snapshot(pg)
    where, params = filters.where(str(snapshot["snapshot_id"]))
    row = fetch_one(
        pg,
        "SELECT count(*) AS total, count(*) FILTER (WHERE is_available) AS available, "
        "avg(battery_pct) AS avg_battery, avg(range_km) AS avg_range, "
        "count(*) FILTER (WHERE battery_pct < %s) AS low_battery, "
        f"count(*) FILTER (WHERE is_stale) AS stale FROM vehicles WHERE {where}",
        [low_battery_threshold, *params],
    ) or {}
    total = int(row.get("total") or 0)
    available = int(row.get("available") or 0)
    weather_row = fetch_one(
        pg,
        "SELECT observed_at, temperature_c, humidity_pct, precipitation_mm, wind_speed_kmh "
        "FROM weather_observations WHERE snapshot_id = %s",
        [str(snapshot["snapshot_id"])],
    )
    return Kpis(
        snapshot=_ref(snapshot),
        vehicles_total=total,
        vehicles_available=available,
        vehicles_unavailable=total - available,
        availability_rate_pct=round(100 * available / total, 1) if total else None,
        avg_battery_pct=_round(row.get("avg_battery")),
        avg_range_km=_round(row.get("avg_range")),
        low_battery_threshold_pct=low_battery_threshold,
        low_battery_count=int(row.get("low_battery") or 0),
        stale_count=int(row.get("stale") or 0),
        weather=Weather(**weather_row) if weather_row else None,
    )


@router.get("/vehicles", response_model=VehicleList, tags=["Véhicules"],
            summary="Liste paginée et filtrable des véhicules")
def list_vehicles(
    pg: PG,
    filters: Filters,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_by: Annotated[Literal["bike_id", "battery_pct", "range_km", "last_reported"], Query()] = "bike_id",
    order: Annotated[Literal["asc", "desc"], Query()] = "asc",
) -> VehicleList:
    snapshot = latest_snapshot(pg)
    if snapshot is None:
        return VehicleList(snapshot=None, total=0, limit=limit, offset=offset, items=[])
    where, params = filters.where(str(snapshot["snapshot_id"]))
    total = fetch_one(pg, f"SELECT count(*) AS n FROM vehicles WHERE {where}", params)["n"]
    # NULLS LAST : les valeurs inconnues ne polluent pas le haut d'un tri.
    rows = fetch_all(
        pg,
        f"SELECT {VEHICLE_COLUMNS} FROM vehicles WHERE {where} "
        f"ORDER BY {SORT_COLUMNS[sort_by]} {order.upper()} NULLS LAST, bike_id LIMIT %s OFFSET %s",
        [*params, limit, offset],
    )
    return VehicleList(
        snapshot=_ref(snapshot), total=int(total), limit=limit, offset=offset,
        items=[Vehicle(**r) for r in rows],
    )


@router.get("/vehicles/geojson", tags=["Carte"], summary="Véhicules au format GeoJSON (carte)")
def vehicles_geojson(
    pg: PG,
    filters: Filters,
    limit: Annotated[int, Query(ge=1, le=10000, description="Nombre max de points.")] = 10000,
) -> GeoJSON:
    """`FeatureCollection` de points (coordonnées `[lon, lat]`), prête pour Leaflet/Folium/PyDeck."""
    snapshot = latest_snapshot(pg)
    rows: list[dict[str, Any]] = []
    if snapshot is not None:
        where, params = filters.where(str(snapshot["snapshot_id"]))
        rows = fetch_all(
            pg, f"SELECT {VEHICLE_COLUMNS} FROM vehicles WHERE {where} ORDER BY bike_id LIMIT %s",
            [*params, limit],
        )
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
            "properties": {
                k: (v.isoformat() if k == "last_reported" and v is not None else v)
                for k, v in r.items() if k not in ("lat", "lon")
            },
        }
        for r in rows
    ]
    return {
        "type": "FeatureCollection",
        "snapshot": _ref(snapshot).model_dump(mode="json") if snapshot else None,
        "features": features,
    }


@router.get("/vehicles/{bike_id}", response_model=Vehicle, tags=["Véhicules"],
            responses={404: {"model": ErrorResponse, "description": "Véhicule inconnu."}},
            summary="Détail d'un véhicule (dernier état connu)")
def get_vehicle(
    pg: PG, bike_id: Annotated[str, Path(min_length=1, max_length=200)]
) -> Vehicle:
    row = fetch_one(pg, f"SELECT {VEHICLE_COLUMNS} FROM vehicles WHERE bike_id = %s", [bike_id])
    if row is None:
        raise ApiError(404, "vehicle_not_found", f"Véhicule '{bike_id}' inconnu.")
    return Vehicle(**row)


@router.get("/stats/battery-distribution", response_model=BatteryDistribution, tags=["Statistiques"],
            summary="Histogramme de la batterie")
def battery_distribution(
    pg: PG,
    filters: Filters,
    bins: Annotated[int, Query(ge=2, le=20, description="Nombre de classes.")] = 10,
) -> BatteryDistribution:
    snapshot = latest_snapshot(pg)
    if snapshot is None:
        return BatteryDistribution(snapshot=None, bins=[], unknown_count=0)
    where, params = filters.where(str(snapshot["snapshot_id"]))
    rows = fetch_all(
        pg,
        "SELECT LEAST(floor(battery_pct * %s / 100.0), %s)::int AS bucket, count(*) AS n "
        f"FROM vehicles WHERE {where} AND battery_pct IS NOT NULL GROUP BY 1",
        [bins, bins - 1, *params],
    )
    unknown = fetch_one(
        pg, f"SELECT count(*) AS n FROM vehicles WHERE {where} AND battery_pct IS NULL", params
    )["n"]
    counts = {int(r["bucket"]): int(r["n"]) for r in rows}
    width = 100 / bins
    return BatteryDistribution(
        snapshot=_ref(snapshot),
        bins=[
            BatteryBin(from_pct=round(i * width, 2), to_pct=round((i + 1) * width, 2),
                       count=counts.get(i, 0))
            for i in range(bins)
        ],
        unknown_count=int(unknown),
    )


@router.get("/stats/vehicle-types", response_model=list[VehicleTypeStat], tags=["Statistiques"],
            summary="Répartition par type de véhicule")
def vehicle_types(pg: PG, filters: Filters) -> list[VehicleTypeStat]:
    snapshot = latest_snapshot(pg)
    if snapshot is None:
        return []
    where, params = filters.where(str(snapshot["snapshot_id"]))
    rows = fetch_all(
        pg,
        "SELECT vehicle_type_id, count(*) AS count, count(*) FILTER (WHERE is_available) AS available, "
        f"avg(battery_pct) AS avg_battery_pct FROM vehicles WHERE {where} "
        "GROUP BY vehicle_type_id ORDER BY count(*) DESC",
        params,
    )
    return [
        VehicleTypeStat(
            vehicle_type_id=r["vehicle_type_id"], count=int(r["count"]),
            available=int(r["available"]), avg_battery_pct=_round(r["avg_battery_pct"]),
        )
        for r in rows
    ]


@router.get("/snapshots", response_model=list[SnapshotInfo], tags=["Collecte"],
            summary="Dernières collectes (qualité des données)")
def snapshots(pg: PG, limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[SnapshotInfo]:
    rows = fetch_all(
        pg,
        "SELECT snapshot_id, collected_at, status, vehicles_received, vehicles_valid, "
        "vehicles_rejected, vehicles_duplicates, vehicles_available, avg_battery_pct, "
        "cassandra_loaded, error_message FROM snapshots ORDER BY collected_at DESC LIMIT %s",
        [limit],
    )
    return [SnapshotInfo(**{**r, "snapshot_id": str(r["snapshot_id"])}) for r in rows]


@router.get("/weather/current", response_model=Weather, tags=["Météo"], responses=NO_DATA,
            summary="Dernière observation météo")
def weather_current(pg: PG) -> Weather:
    row = fetch_one(
        pg,
        "SELECT w.observed_at, w.temperature_c, w.humidity_pct, w.precipitation_mm, "
        "w.wind_speed_kmh FROM weather_observations w JOIN snapshots s USING (snapshot_id) "
        "ORDER BY s.collected_at DESC LIMIT 1",
    )
    if row is None:
        raise ApiError(404, "no_data", "Aucune observation météo disponible.")
    return Weather(**row)
