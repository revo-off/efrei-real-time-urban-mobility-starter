"""Client minimal pour l'API météo Open-Meteo."""
from __future__ import annotations

from typing import Any
import requests

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"


class WeatherAPIError(RuntimeError):
    """Erreur lors de l'appel à Open-Meteo."""


def get_current_weather(
    latitude: float = 48.8566,
    longitude: float = 2.3522,
    timeout: int = 20,
) -> dict[str, Any]:
    """Récupère les conditions météo actuelles pour des coordonnées données."""
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current": (
            "temperature_2m,"
            "relative_humidity_2m,"
            "precipitation,"
            "wind_speed_10m"
        ),
        "timezone": "Europe/Paris",
    }

    try:
        response = requests.get(WEATHER_URL, params=params, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise WeatherAPIError(f"Impossible de récupérer la météo : {exc}") from exc
    except ValueError as exc:
        raise WeatherAPIError("La réponse Open-Meteo n'est pas un JSON valide.") from exc

    current = payload.get("current")
    if not isinstance(current, dict):
        raise WeatherAPIError("Le champ 'current' est absent de la réponse météo.")
    return payload
