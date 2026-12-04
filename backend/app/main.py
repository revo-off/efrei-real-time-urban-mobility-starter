"""Application FastAPI : API REST de supervision de la flotte (Urban Mobility)."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings
from .db import CassandraDB, Postgres
from .errors import register_error_handlers
from .routers import fleet, health, history

DESCRIPTION = """
API de supervision d'une flotte de vélos électriques Dott à Paris.

* **État courant** (KPI, véhicules, carte, statistiques) : lu dans PostgreSQL, dernier snapshot.
* **Historique** (trajectoire d'un véhicule, séries KPI, météo) : lu dans Cassandra.
* **Disponibilité** : estimation (`ni désactivé, ni réservé`), pas une garantie commerciale.
* **Erreurs** : enveloppe unique `{"error": {"code", "message", "details"?}}`.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:  # fermeture garantie même si l'arrêt survient sur une erreur
            app.state.pg.close()
            app.state.cassandra.close()

    app = FastAPI(
        title="Urban Mobility API", version="1.0.0", description=DESCRIPTION,
        docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.pg = Postgres(settings)
    app.state.cassandra = CassandraDB(settings)

    app.add_middleware(
        CORSMiddleware, allow_origins=list(settings.cors_origins),
        allow_methods=["GET"], allow_headers=["*"],
    )
    register_error_handlers(app)
    for module in (health, fleet, history):
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
