"""Client minimal pour l'API GBFS publique de Dott Paris.

Documentation du standard : https://gbfs.org/
Flux public utilisé : https://gbfs.api.ridedott.com/public/v2/paris/gbfs.json
Aucune clé API n'est nécessaire pour ce flux public.
"""
from __future__ import annotations

from typing import Any
import requests

GBFS_BASE_URL = "https://gbfs.api.ridedott.com/public/v2/paris"
GBFS_DISCOVERY_URL = f"{GBFS_BASE_URL}/gbfs.json"

DEFAULT_HEADERS = {
    "User-Agent": "EFREI-Urban-Mobility-Starter/1.0"
}


class GBFSError(RuntimeError):
    """Erreur lors de la lecture ou de l'interprétation d'un flux GBFS."""


def _get_json(url: str, timeout: int = 20) -> dict[str, Any]:
    """Télécharge une réponse JSON et vérifie le statut HTTP."""
    try:
        response = requests.get(
            url,
            headers=DEFAULT_HEADERS,
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise GBFSError(f"Impossible de récupérer {url}: {exc}") from exc
    except ValueError as exc:
        raise GBFSError(f"La réponse de {url} n'est pas un JSON valide.") from exc

    if not isinstance(payload, dict):
        raise GBFSError(f"Format JSON inattendu pour {url}.")
    return payload


def discover_feeds() -> dict[str, str]:
    """Retourne les URL des flux GBFS, en gérant la structure multilingue."""
    payload = _get_json(GBFS_DISCOVERY_URL)
    data = payload.get("data", {})

    feeds = data.get("feeds") if isinstance(data, dict) else None
    if feeds is None and isinstance(data, dict):
        for language_payload in data.values():
            if isinstance(language_payload, dict) and "feeds" in language_payload:
                feeds = language_payload["feeds"]
                break

    if not isinstance(feeds, list):
        raise GBFSError(
            "Aucun tableau 'feeds' trouvé dans la réponse GBFS. "
            "Vérifiez la structure du flux ou sa disponibilité."
        )

    result = {}
    for feed in feeds:
        if isinstance(feed, dict) and feed.get("name") and feed.get("url"):
            result[str(feed["name"])] = str(feed["url"])
    return result


def get_feed(feed_name: str) -> dict[str, Any]:
    """Récupère un flux par son nom (ex. free_bike_status)."""
    feeds = discover_feeds()
    if feed_name not in feeds:
        available = ", ".join(sorted(feeds)) or "aucun"
        raise GBFSError(
            f"Flux '{feed_name}' introuvable. Flux disponibles : {available}"
        )
    return _get_json(feeds[feed_name])


def get_vehicles() -> list[dict[str, Any]]:
    """Retourne la liste des véhicules libres géolocalisés."""
    payload = get_feed("free_bike_status")
    vehicles = payload.get("data", {}).get("bikes", [])
    if not isinstance(vehicles, list):
        raise GBFSError("Le champ data.bikes est absent ou invalide.")
    return vehicles


def get_station_information() -> list[dict[str, Any]]:
    """Retourne les informations de stations/points virtuels publiés par Dott."""
    payload = get_feed("station_information")
    stations = payload.get("data", {}).get("stations", [])
    if not isinstance(stations, list):
        raise GBFSError("Le champ data.stations est absent ou invalide.")
    return stations


def get_station_status() -> list[dict[str, Any]]:
    """Retourne les statuts publiés pour les stations/points virtuels."""
    payload = get_feed("station_status")
    stations = payload.get("data", {}).get("stations", [])
    if not isinstance(stations, list):
        raise GBFSError("Le champ data.stations est absent ou invalide.")
    return stations
