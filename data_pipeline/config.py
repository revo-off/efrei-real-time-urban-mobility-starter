"""Configuration du pipeline, lue depuis les variables d'environnement."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _required(name: str) -> str:
    value = os.getenv(name, "")
    if not value:
        raise RuntimeError(f"Variable d'environnement obligatoire manquante : {name}")
    return value


@dataclass(frozen=True)
class Settings:
    # Planification et résilience
    collect_interval_seconds: int = 300
    run_once: bool = False
    max_retries: int = 3
    retry_backoff_seconds: float = 2.0
    stale_after_minutes: int = 60
    critical_battery_pct: float = 20.0  # "critique" = batterie strictement inférieure
    # Météo
    weather_latitude: float = 48.8566
    weather_longitude: float = 2.3522
    # PostgreSQL
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mobility"
    postgres_user: str = "mobility"
    postgres_password: str = ""
    # Cassandra
    cassandra_hosts: tuple[str, ...] = ("localhost",)
    cassandra_port: int = 9042
    cassandra_keyspace: str = "mobility"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            collect_interval_seconds=int(os.getenv("COLLECT_INTERVAL_SECONDS", "300")),
            run_once=os.getenv("RUN_ONCE", "false").lower() in ("1", "true", "yes"),
            max_retries=int(os.getenv("MAX_RETRIES", "3")),
            retry_backoff_seconds=float(os.getenv("RETRY_BACKOFF_SECONDS", "2")),
            stale_after_minutes=int(os.getenv("STALE_AFTER_MINUTES", "60")),
            critical_battery_pct=float(os.getenv("CRITICAL_BATTERY_PCT", "20")),
            weather_latitude=float(os.getenv("WEATHER_LATITUDE", "48.8566")),
            weather_longitude=float(os.getenv("WEATHER_LONGITUDE", "2.3522")),
            postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
            postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
            postgres_db=os.getenv("POSTGRES_DB", "mobility"),
            postgres_user=os.getenv("POSTGRES_USER", "mobility"),
            postgres_password=_required("POSTGRES_PASSWORD"),
            cassandra_hosts=tuple(
                h.strip() for h in os.getenv("CASSANDRA_HOSTS", "localhost").split(",") if h.strip()
            ),
            cassandra_port=int(os.getenv("CASSANDRA_PORT", "9042")),
            cassandra_keyspace=os.getenv("CASSANDRA_KEYSPACE", "mobility"),
        )
