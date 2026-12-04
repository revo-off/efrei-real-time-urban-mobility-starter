"""Règles d'affichage partagées : niveaux de batterie, couleurs, libellés, dates."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

CRITICAL_PCT = 20.0  # < 20 % : critique (rouge)
LOW_PCT = 40.0       # 20 % à < 40 % : faible (orange) ; >= 40 % : correct (vert)

COLORS = {
    "critical": "#E5484D",
    "low": "#F5A524",
    "ok": "#30A46C",
    "unknown": "#8B8D98",
}
LABELS = {
    "critical": "Critique (< 20 %)",
    "low": "Faible (20 à < 40 %)",
    "ok": "Correct (≥ 40 %)",
    "unknown": "Batterie inconnue",
}
STATUS_LABELS = {
    "available": "Disponible",
    "reserved": "Réservé",
    "disabled": "Désactivé",
    "unknown": "État inconnu",
}
STATUS_COLORS = {
    "available": COLORS["ok"],
    "reserved": "#3E63DD",
    "disabled": COLORS["critical"],
    "unknown": COLORS["unknown"],
}
PARIS = ZoneInfo("Europe/Paris")


def battery_category(pct: float | None) -> str:
    if pct is None or math.isnan(pct):
        return "unknown"
    if pct < CRITICAL_PCT:
        return "critical"
    if pct < LOW_PCT:
        return "low"
    return "ok"


def hex_to_rgb(color: str) -> list[int]:
    color = color.lstrip("#")
    return [int(color[i:i + 2], 16) for i in (0, 2, 4)]


def battery_rgb(pct: float | None, alpha: int = 200) -> list[int]:
    return [*hex_to_rgb(COLORS[battery_category(pct)]), alpha]


def vehicle_status(vehicle: dict) -> str:
    """Même règle que l'API : désactivé > réservé > disponible > inconnu."""
    if vehicle.get("is_disabled"):
        return "disabled"
    if vehicle.get("is_reserved"):
        return "reserved"
    if vehicle.get("is_available"):
        return "available"
    return "unknown"


def parse_dt(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_paris(value: str | datetime | None) -> str:
    dt = parse_dt(value)
    return "—" if dt is None else dt.astimezone(PARIS).strftime("%d/%m/%Y %H:%M:%S")


def age_seconds(value: str | datetime | None, now: datetime | None = None) -> float | None:
    dt = parse_dt(value)
    if dt is None:
        return None
    return max(0.0, ((now or datetime.now(timezone.utc)) - dt).total_seconds())


def humanize_age(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 90:
        return f"il y a {int(seconds)} s"
    if seconds < 5400:
        return f"il y a {round(seconds / 60)} min"
    if seconds < 172800:
        return f"il y a {round(seconds / 3600)} h"
    return f"il y a {round(seconds / 86400)} j"
