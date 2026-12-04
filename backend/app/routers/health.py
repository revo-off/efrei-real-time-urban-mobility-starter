from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from ..db import CassandraDB, Postgres
from ..deps import get_cassandra, get_pg, latest_snapshot
from ..schemas import DependencyHealth, Health, SnapshotRef

router = APIRouter(tags=["Santé"])


@router.get("/health/live", summary="Vivacité du processus (sans dépendances)")
def live() -> dict[str, str]:
    """Répond toujours 200 si le processus fonctionne. Utilisé par le HEALTHCHECK Docker :
    une panne de base ne doit pas faire déclarer l'API « morte » (et la faire redémarrer)."""
    return {"status": "alive"}


@router.get(
    "/health",
    response_model=Health,
    summary="État de santé de l'API et de ses dépendances",
    responses={503: {"model": Health, "description": "PostgreSQL indisponible."}},
)
def health(
    request: Request,
    response: Response,
    pg: Annotated[Postgres, Depends(get_pg)],
    cassandra: Annotated[CassandraDB, Depends(get_cassandra)],
) -> Health:
    """200 si PostgreSQL répond (statut `ok` ou `degraded`), 503 sinon (statut `down`).

    Cassandra n'alimente que les endpoints d'historique : sa panne dégrade le service sans le
    rendre indisponible. Les messages d'erreur sont volontairement génériques (pas de fuite
    d'informations d'infrastructure).
    """
    last = None
    try:
        last = latest_snapshot(pg)
        postgres = DependencyHealth(ok=True)
    except Exception as exc:  # noqa: BLE001 - un health check ne doit jamais lever
        postgres = DependencyHealth(ok=False, error=type(exc).__name__)

    try:
        cassandra.execute("SELECT now() FROM system.local", ())
        cass = DependencyHealth(ok=True)
    except Exception as exc:  # noqa: BLE001
        cass = DependencyHealth(ok=False, error=type(exc).__name__)

    age = fresh = None
    snapshot_ref = None
    if last:
        collected = last["collected_at"]
        age = round((datetime.now(timezone.utc) - collected).total_seconds(), 1)
        fresh = age <= request.app.state.settings.data_stale_after_seconds
        snapshot_ref = SnapshotRef(
            snapshot_id=str(last["snapshot_id"]), collected_at=collected, status=last["status"]
        )

    if not postgres.ok:
        status = "down"
        response.status_code = 503
    elif not cass.ok or fresh is False or last is None:
        status = "degraded"
    else:
        status = "ok"
    return Health(
        status=status, postgres=postgres, cassandra=cass, last_snapshot=snapshot_ref,
        last_snapshot_age_seconds=age, data_fresh=fresh,
    )
