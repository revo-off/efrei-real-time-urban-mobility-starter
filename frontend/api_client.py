"""Client HTTP du backend FastAPI. Toutes les données du dashboard passent par ici."""
from __future__ import annotations

import os
from typing import Any

import requests

API_URL = os.getenv("API_URL", "http://localhost:8000/api").rstrip("/")
TIMEOUT_SECONDS = 15


class ApiError(Exception):
    """Erreur d'appel à l'API (réseau, statut HTTP ou réponse invalide)."""

    def __init__(self, code: str, message: str, status: int | None = None):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _clean(params: dict[str, Any] | None) -> dict[str, Any]:
    """Retire les valeurs None et écrit les booléens en minuscules (true/false)."""
    return {
        key: (str(value).lower() if isinstance(value, bool) else value)
        for key, value in (params or {}).items()
        if value is not None
    }


def get(path: str, params: dict[str, Any] | None = None) -> Any:
    url = f"{API_URL}{path}"
    try:
        response = requests.get(url, params=_clean(params), timeout=TIMEOUT_SECONDS)
    except requests.Timeout as exc:
        raise ApiError("api_timeout", "L'API ne répond pas (délai dépassé).") from exc
    except requests.RequestException as exc:
        raise ApiError("api_unreachable", "Impossible de joindre l'API.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise ApiError("invalid_response", "Réponse de l'API illisible.", response.status_code) from exc

    if response.status_code >= 400:
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        raise ApiError(
            error.get("code", "http_error"),
            error.get("message", f"Erreur HTTP {response.status_code}."),
            response.status_code,
        )
    return payload


def get_kpis(filters: dict, low_battery_threshold: float = 20) -> dict:
    return get("/kpis", {**filters, "low_battery_threshold": low_battery_threshold})


def get_geojson(filters: dict) -> dict:
    return get("/vehicles/geojson", {**filters, "limit": 10000})


def list_vehicles(filters: dict, limit: int = 1000) -> dict:
    return get("/vehicles", {**filters, "limit": limit, "sort_by": "battery_pct", "order": "asc"})


def get_battery_distribution(filters: dict, bins: int = 10) -> dict:
    return get("/stats/battery-distribution", {**filters, "bins": bins})


def get_range_distribution(filters: dict, bin_km: float = 10) -> dict:
    return get("/stats/range-distribution", {**filters, "bin_km": bin_km})


def get_status_breakdown(filters: dict) -> list[dict]:
    return get("/stats/status-breakdown", filters)


def get_vehicle_types(filters: dict | None = None) -> list[dict]:
    return get("/stats/vehicle-types", filters or {})


def get_kpi_timeseries(hours: int) -> dict:
    """Série du parc entier sur les `hours` dernières heures (fenêtre calculée par l'API)."""
    from datetime import datetime, timedelta, timezone

    until = datetime.now(timezone.utc).replace(microsecond=0)
    return get("/timeseries/kpis", {"since": (until - timedelta(hours=hours)).isoformat(),
                                    "until": until.isoformat()})


def get_vehicle(bike_id: str) -> dict:
    return get(f"/vehicles/{bike_id}")


def get_vehicle_history(bike_id: str, hours: int) -> dict:
    from datetime import datetime, timedelta, timezone

    until = datetime.now(timezone.utc).replace(microsecond=0)
    return get(f"/vehicles/{bike_id}/history",
               {"since": (until - timedelta(hours=hours)).isoformat(), "until": until.isoformat()})
