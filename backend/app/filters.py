"""Filtres communs (liste, carte, KPI, statistiques) -> clause WHERE paramétrée.

Les valeurs ne sont jamais concaténées au SQL : uniquement des paramètres %s.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query

from .errors import ApiError


@dataclass
class VehicleFilters:
    available: bool | None
    stale: bool | None
    vehicle_type: str | None
    min_battery: float | None
    max_battery: float | None
    min_range_km: float | None
    min_lat: float | None
    max_lat: float | None
    min_lon: float | None
    max_lon: float | None

    def where(self, snapshot_id: str) -> tuple[str, list]:
        clauses, params = ["last_snapshot_id = %s"], [snapshot_id]

        def add(condition: str, value) -> None:
            clauses.append(condition)
            params.append(value)

        if self.available is not None:
            add("is_available = %s", self.available)
        if self.stale is not None:
            add("is_stale = %s", self.stale)
        if self.vehicle_type:
            add("vehicle_type_id = %s", self.vehicle_type)
        if self.min_battery is not None:
            add("battery_pct >= %s", self.min_battery)
        if self.max_battery is not None:
            add("battery_pct <= %s", self.max_battery)
        if self.min_range_km is not None:
            add("range_km >= %s", self.min_range_km)
        if self.min_lat is not None:
            add("lat >= %s", self.min_lat)
        if self.max_lat is not None:
            add("lat <= %s", self.max_lat)
        if self.min_lon is not None:
            add("lon >= %s", self.min_lon)
        if self.max_lon is not None:
            add("lon <= %s", self.max_lon)
        return " AND ".join(clauses), params


def vehicle_filters(
    available: Annotated[bool | None, Query(description="Disponibles (règle : ni désactivé, ni réservé).")] = None,
    stale: Annotated[bool | None, Query(description="Véhicules à remontée périmée (true) ou fraîche (false).")] = None,
    vehicle_type: Annotated[str | None, Query(description="Identifiant de type de véhicule.")] = None,
    min_battery: Annotated[float | None, Query(ge=0, le=100, description="Batterie minimale (%).")] = None,
    max_battery: Annotated[float | None, Query(ge=0, le=100, description="Batterie maximale (%).")] = None,
    min_range_km: Annotated[float | None, Query(ge=0, description="Autonomie minimale (km).")] = None,
    min_lat: Annotated[float | None, Query(ge=-90, le=90, description="Emprise : latitude min.")] = None,
    max_lat: Annotated[float | None, Query(ge=-90, le=90, description="Emprise : latitude max.")] = None,
    min_lon: Annotated[float | None, Query(ge=-180, le=180, description="Emprise : longitude min.")] = None,
    max_lon: Annotated[float | None, Query(ge=-180, le=180, description="Emprise : longitude max.")] = None,
) -> VehicleFilters:
    for low, high, name in (
        (min_battery, max_battery, "battery"),
        (min_lat, max_lat, "lat"),
        (min_lon, max_lon, "lon"),
    ):
        if low is not None and high is not None and low > high:
            raise ApiError(422, "validation_error", f"min_{name} ne peut pas dépasser max_{name}.")
    return VehicleFilters(
        available, stale, vehicle_type, min_battery, max_battery, min_range_km,
        min_lat, max_lat, min_lon, max_lon,
    )


Filters = Annotated[VehicleFilters, Depends(vehicle_filters)]
