"""Dépendances FastAPI (remplaçables dans les tests via app.dependency_overrides)."""
from __future__ import annotations

from typing import Any

from fastapi import Request

from .db import CassandraDB, Postgres


def get_pg(request: Request) -> Postgres:
    return request.app.state.pg


def get_cassandra(request: Request) -> CassandraDB:
    return request.app.state.cassandra


def fetch_all(pg: Postgres, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    with pg.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def fetch_one(pg: Postgres, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    with pg.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def latest_snapshot(pg: Postgres) -> dict[str, Any] | None:
    """Dernier snapshot ayant mis à jour le parc (success ou partial)."""
    return fetch_one(
        pg,
        "SELECT snapshot_id, collected_at, status FROM snapshots "
        "WHERE status IN ('success', 'partial') ORDER BY collected_at DESC LIMIT 1",
    )
