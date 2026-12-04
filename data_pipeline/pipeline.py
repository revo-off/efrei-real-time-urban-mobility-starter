"""Orchestration : collecte -> nettoyage -> PostgreSQL -> Cassandra, en boucle périodique."""
from __future__ import annotations

import logging
import os
import signal
import threading
import time
from datetime import datetime, timezone
from typing import Callable, TypeVar
from uuid import uuid4

import pandas as pd

from data_pipeline import storage_postgres as pg
from data_pipeline.config import Settings
from data_pipeline.storage_cassandra import CassandraStore
from data_pipeline.transform import clean_vehicles, clean_weather
from data_pipeline.api.dott_api import GBFSError, get_vehicles
from data_pipeline.api.weather_api import WeatherAPIError, get_current_weather

log = logging.getLogger("data_pipeline")
T = TypeVar("T")


def with_retries(
    fn: Callable[[], T],
    attempts: int,
    backoff: float,
    retry_on: tuple[type[Exception], ...],
    label: str,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Appelle fn jusqu'à `attempts` fois avec un backoff exponentiel (backoff, 2x, 4x...)."""
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except retry_on as exc:
            if attempt == attempts:
                raise
            delay = backoff * 2 ** (attempt - 1)
            log.warning("%s : tentative %d/%d échouée (%s), nouvel essai dans %.1fs",
                        label, attempt, attempts, exc, delay)
            sleep(delay)
    raise AssertionError("inatteignable")


def run_once(settings: Settings, cassandra: CassandraStore) -> str:
    """Exécute un cycle de collecte complet et retourne le statut du snapshot."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    snapshot_id = uuid4()
    retry = dict(attempts=settings.max_retries, backoff=settings.retry_backoff_seconds)
    errors: list[str] = []

    # 1. Extraction : les deux sources sont indépendantes (météo en échec => snapshot partiel).
    raw_vehicles = None
    try:
        raw_vehicles = with_retries(get_vehicles, retry_on=(GBFSError,), label="Dott", **retry)
    except GBFSError as exc:
        errors.append(f"dott: {exc}")
        log.error("Dott indisponible : %s", exc)

    weather = None
    try:
        payload = with_retries(
            lambda: get_current_weather(settings.weather_latitude, settings.weather_longitude),
            retry_on=(WeatherAPIError,), label="Open-Meteo", **retry,
        )
        weather = clean_weather(payload, settings.weather_latitude, settings.weather_longitude)
    except (WeatherAPIError, ValueError) as exc:
        errors.append(f"weather: {exc}")
        log.error("Météo indisponible ou invalide : %s", exc)

    # 2. Nettoyage / validation.
    vehicles = None
    summary = pg.SnapshotSummary(snapshot_id=snapshot_id, collected_at=now, status="failed")
    if raw_vehicles is not None:
        cleaning = clean_vehicles(raw_vehicles, now, settings.stale_after_minutes)
        if cleaning.rejected_total:
            log.warning("Véhicules rejetés : %s", dict(cleaning.rejected))
        if cleaning.warnings:
            log.info("Anomalies non bloquantes : %s", dict(cleaning.warnings))
        if cleaning.vehicles.empty:
            errors.append("dott: aucun véhicule valide dans la réponse")
        else:
            vehicles = cleaning.vehicles
            summary.vehicles_received = cleaning.received
            summary.vehicles_valid = len(vehicles)
            summary.vehicles_rejected = cleaning.rejected_total
            summary.vehicles_duplicates = cleaning.duplicates
            summary.vehicles_available = int(vehicles["is_available"].sum())
            battery_values = pd.to_numeric(vehicles["battery_pct"], errors="coerce")
            summary.vehicles_critical = int((battery_values < settings.critical_battery_pct).sum())
            battery = vehicles["battery_pct"].dropna()
            summary.avg_battery_pct = round(float(battery.mean()), 1) if len(battery) else None

    summary.status = "failed" if vehicles is None else ("partial" if errors else "success")
    summary.error_message = "; ".join(errors) or None

    # 3. Chargement PostgreSQL (source de vérité de l'état courant + journal des collectes).
    conn = None
    try:
        conn = with_retries(lambda: pg.connect(settings), retry_on=(Exception,),
                            label="PostgreSQL", **retry)
        pg.save_snapshot(conn, summary, vehicles, weather)
    except Exception:
        log.exception("Échec d'écriture PostgreSQL : snapshot %s perdu", snapshot_id)
        if conn is not None:
            conn.close()
        return "failed"

    # 4. Historisation Cassandra, seulement si des véhicules valides existent.
    if vehicles is not None:
        try:
            with_retries(lambda: cassandra.save_snapshot(summary, vehicles, weather),
                         retry_on=(Exception,), label="Cassandra", **retry)
            pg.mark_cassandra_loaded(conn, snapshot_id)
        except Exception:
            log.exception("Échec Cassandra : snapshot %s présent dans PostgreSQL uniquement "
                          "(cassandra_loaded = false)", snapshot_id)
    conn.close()

    log.info("Snapshot %s : %s | reçus=%d valides=%d rejetés=%d doublons=%d disponibles=%d",
             snapshot_id, summary.status, summary.vehicles_received, summary.vehicles_valid,
             summary.vehicles_rejected, summary.vehicles_duplicates, summary.vehicles_available)
    return summary.status


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    settings = Settings.from_env()
    cassandra = CassandraStore(settings)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    log.info("Démarrage : collecte toutes les %ds (run_once=%s)",
             settings.collect_interval_seconds, settings.run_once)
    status = "failed"
    while not stop.is_set():
        started = time.monotonic()
        try:
            status = run_once(settings, cassandra)
        except Exception:  # un cycle raté ne doit jamais tuer le service
            log.exception("Erreur inattendue pendant le cycle")
            status = "failed"
        if settings.run_once:
            break
        stop.wait(max(0.0, settings.collect_interval_seconds - (time.monotonic() - started)))

    cassandra.close()
    return 0 if status != "failed" or not settings.run_once else 1
