"""Configuration du backend, lue depuis les variables d'environnement."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mobility"
    postgres_user: str = "mobility"
    postgres_password: str = ""
    cassandra_hosts: tuple[str, ...] = ("localhost",)
    cassandra_port: int = 9042
    cassandra_keyspace: str = "mobility"
    cors_origins: tuple[str, ...] = ("http://localhost:8501", "http://localhost:3000")
    # Au-delà de ce délai sans snapshot réussi, /api/health signale des données périmées.
    data_stale_after_seconds: int = 900

    @classmethod
    def from_env(cls) -> "Settings":
        def split(name: str, default: str) -> tuple[str, ...]:
            return tuple(v.strip() for v in os.getenv(name, default).split(",") if v.strip())

        return cls(
            postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
            postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
            postgres_db=os.getenv("POSTGRES_DB", "mobility"),
            postgres_user=os.getenv("POSTGRES_USER", "mobility"),
            postgres_password=os.getenv("POSTGRES_PASSWORD", ""),
            cassandra_hosts=split("CASSANDRA_HOSTS", "localhost"),
            cassandra_port=int(os.getenv("CASSANDRA_PORT", "9042")),
            cassandra_keyspace=os.getenv("CASSANDRA_KEYSPACE", "mobility"),
            cors_origins=split("CORS_ORIGINS", "http://localhost:8501,http://localhost:3000"),
            data_stale_after_seconds=int(os.getenv("DATA_STALE_AFTER_SECONDS", "900")),
        )
