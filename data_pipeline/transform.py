"""Validation, nettoyage et normalisation des données (sans I/O, donc testable).

Règle de disponibilité (estimation, PAS une garantie commerciale) :
    is_available = (is_disabled is False) AND (is_reserved is False)
Un indicateur absent ou invalide (None) rend le véhicule « non disponible »
(choix prudent : on ne déclare jamais disponible un véhicule dont l'état est inconnu).
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

VEHICLE_COLUMNS = [
    "bike_id", "vehicle_type_id", "lat", "lon", "battery_pct", "range_km",
    "is_disabled", "is_reserved", "is_available", "last_reported", "is_stale",
]
# Tolérance sur l'horloge des sources : un last_reported au-delà est jugé invalide.
FUTURE_TOLERANCE = timedelta(minutes=5)


@dataclass
class VehicleCleaningResult:
    vehicles: pd.DataFrame
    received: int = 0
    rejected: Counter = field(default_factory=Counter)  # raison -> nombre
    duplicates: int = 0
    warnings: Counter = field(default_factory=Counter)  # anomalies non bloquantes

    @property
    def rejected_total(self) -> int:
        return sum(self.rejected.values())


def _to_float(value: Any) -> float | None:
    """Convertit en float fini ; None si absent, non numérique, NaN/inf ou booléen."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def normalize_battery(value: Any) -> float | None:
    """Retourne la batterie en % (0-100).

    GBFS fournit une fraction 0..1 -> x100. Une valeur dans ]1, 100] est supposée
    déjà exprimée en pourcentage. Hors de [0, 100] -> None (valeur invalide).
    """
    number = _to_float(value)
    if number is None or number < 0 or number > 100:
        return None
    return round(number * 100 if number <= 1 else number, 1)


def normalize_range_km(value: Any) -> float | None:
    """Autonomie en km à partir de mètres ; None si absente ou négative."""
    number = _to_float(value)
    if number is None or number < 0:
        return None
    return round(number / 1000, 3)


def parse_unix_timestamp(value: Any, now: datetime) -> datetime | None:
    number = _to_float(value)
    if number is None or number <= 0:
        return None
    try:
        parsed = datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return None if parsed > now + FUTURE_TOLERANCE else parsed


def compute_availability(is_disabled: bool | None, is_reserved: bool | None) -> bool:
    return is_disabled is False and is_reserved is False


def clean_vehicles(
    raw: list[dict[str, Any]], now: datetime, stale_after_minutes: int = 60
) -> VehicleCleaningResult:
    """Valide chaque enregistrement, normalise les unités et supprime les doublons."""
    result = VehicleCleaningResult(
        vehicles=pd.DataFrame(columns=VEHICLE_COLUMNS), received=len(raw)
    )
    rows: list[dict[str, Any]] = []
    stale_limit = timedelta(minutes=stale_after_minutes)

    for record in raw:
        if not isinstance(record, dict):
            result.rejected["not_an_object"] += 1
            continue
        bike_id = record.get("bike_id")
        if (
            not isinstance(bike_id, (str, int))
            or isinstance(bike_id, bool)
            or not str(bike_id).strip()
        ):
            result.rejected["missing_bike_id"] += 1
            continue

        lat, lon = _to_float(record.get("lat")), _to_float(record.get("lon"))
        if lat is None or lon is None:
            result.rejected["missing_coordinates"] += 1
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            result.rejected["invalid_coordinates"] += 1
            continue

        battery = normalize_battery(record.get("current_fuel_percent"))
        range_km = normalize_range_km(record.get("current_range_meters"))
        if battery is None:
            result.warnings["battery_missing_or_invalid"] += 1
        if range_km is None:
            result.warnings["range_missing_or_invalid"] += 1

        is_disabled = _to_bool(record.get("is_disabled"))
        is_reserved = _to_bool(record.get("is_reserved"))
        if is_disabled is None or is_reserved is None:
            result.warnings["status_flag_missing_or_invalid"] += 1

        last_reported = parse_unix_timestamp(record.get("last_reported"), now)
        if last_reported is None:
            result.warnings["last_reported_missing_or_invalid"] += 1
        is_stale = last_reported is None or (now - last_reported) > stale_limit

        rows.append({
            "bike_id": str(bike_id).strip(),
            "vehicle_type_id": record.get("vehicle_type_id") or None,
            "lat": lat, "lon": lon,
            "battery_pct": battery, "range_km": range_km,
            "is_disabled": is_disabled, "is_reserved": is_reserved,
            "is_available": compute_availability(is_disabled, is_reserved),
            "last_reported": last_reported,
            "is_stale": is_stale,
        })

    if rows:
        df = pd.DataFrame(rows, columns=VEHICLE_COLUMNS)
        # Doublons : on garde la remontée la plus récente (sans date = la moins fiable).
        df = df.sort_values("last_reported", na_position="first", kind="stable")
        deduped = df.drop_duplicates(subset="bike_id", keep="last")
        result.duplicates = len(df) - len(deduped)
        # object + None (et non NaN/NaT) pour que les pilotes SQL/CQL reçoivent NULL.
        deduped = deduped.astype(object).where(deduped.notna(), None).reset_index(drop=True)
        deduped["last_reported"] = deduped["last_reported"].map(
            lambda v: v.to_pydatetime() if isinstance(v, pd.Timestamp) else v
        )
        result.vehicles = deduped
    return result


@dataclass(frozen=True)
class WeatherObservation:
    observed_at: datetime
    latitude: float
    longitude: float
    temperature_c: float
    humidity_pct: float
    precipitation_mm: float
    wind_speed_kmh: float


def clean_weather(
    payload: dict[str, Any], default_lat: float, default_lon: float
) -> WeatherObservation:
    """Valide la réponse Open-Meteo ; lève ValueError si inexploitable."""
    current = payload.get("current")
    if not isinstance(current, dict):
        raise ValueError("champ 'current' absent")

    temperature = _to_float(current.get("temperature_2m"))
    humidity = _to_float(current.get("relative_humidity_2m"))
    precipitation = _to_float(current.get("precipitation"))
    wind = _to_float(current.get("wind_speed_10m"))
    if temperature is None or humidity is None or precipitation is None or wind is None:
        raise ValueError("mesure météo manquante ou non numérique")
    if not -60 <= temperature <= 60:
        raise ValueError(f"température hors bornes : {temperature}")
    if not 0 <= humidity <= 100:
        raise ValueError(f"humidité hors bornes : {humidity}")
    if precipitation < 0 or wind < 0:
        raise ValueError("précipitations ou vent négatifs")

    # 'time' est une heure locale sans fuseau ; utc_offset_seconds la convertit en UTC.
    try:
        local = datetime.fromisoformat(str(current.get("time")))
    except ValueError as exc:
        raise ValueError("date météo invalide") from exc
    offset = _to_float(payload.get("utc_offset_seconds")) or 0
    observed_at = local.replace(
        tzinfo=timezone(timedelta(seconds=offset))
    ).astimezone(timezone.utc)

    lat = _to_float(payload.get("latitude"))
    lon = _to_float(payload.get("longitude"))
    return WeatherObservation(
        observed_at=observed_at,
        latitude=default_lat if lat is None else lat,
        longitude=default_lon if lon is None else lon,
        temperature_c=temperature,
        humidity_pct=humidity,
        precipitation_mm=precipitation,
        wind_speed_kmh=wind,
    )
