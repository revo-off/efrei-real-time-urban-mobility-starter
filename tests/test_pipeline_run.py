"""Tests de l'orchestration du pipeline : statuts de snapshot, pannes, boucle principale."""
import time
from types import SimpleNamespace

import pytest

from data_pipeline import pipeline
from data_pipeline.api.dott_api import GBFSError
from data_pipeline.api.weather_api import WeatherAPIError
from data_pipeline.config import Settings

SETTINGS = Settings(postgres_password="x", max_retries=2, retry_backoff_seconds=0)
LAST_REPORTED = int(time.time()) - 30

RAW_VEHICLES = [
    {"bike_id": "a", "lat": 48.85, "lon": 2.35, "current_fuel_percent": 0.10,
     "current_range_meters": 8000, "is_disabled": False, "is_reserved": False,
     "last_reported": LAST_REPORTED},
    {"bike_id": "b", "lat": 48.86, "lon": 2.36, "current_fuel_percent": 0.90,
     "current_range_meters": 60000, "is_disabled": False, "is_reserved": True,
     "last_reported": LAST_REPORTED},
]
WEATHER_PAYLOAD = {"utc_offset_seconds": 3600, "current": {
    "time": "2026-12-04T13:00", "temperature_2m": 8.0, "relative_humidity_2m": 80,
    "precipitation": 0.0, "wind_speed_10m": 9.0}}


class FakeConn:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeCassandra:
    def __init__(self, error=None):
        self.error, self.saved = error, []

    def save_snapshot(self, summary, vehicles, weather):
        if self.error:
            raise self.error
        self.saved.append((summary, vehicles, weather))

    def close(self):
        self.closed = True


@pytest.fixture
def env(monkeypatch):
    """Sources et PostgreSQL simulés ; `calls` enregistre ce qui est écrit."""
    calls = SimpleNamespace(saved=[], loaded=[], conn=FakeConn())
    monkeypatch.setattr(pipeline, "get_vehicles", lambda: RAW_VEHICLES)
    monkeypatch.setattr(pipeline, "get_current_weather", lambda lat, lon: WEATHER_PAYLOAD)
    monkeypatch.setattr(pipeline.pg, "connect", lambda settings: calls.conn)
    monkeypatch.setattr(pipeline.pg, "save_snapshot",
                        lambda conn, summary, vehicles, weather: calls.saved.append((summary, vehicles, weather)))
    monkeypatch.setattr(pipeline.pg, "mark_cassandra_loaded",
                        lambda conn, snapshot_id: calls.loaded.append(snapshot_id))
    return calls


def raiser(exc):
    def _raise(*args, **kwargs):
        raise exc
    return _raise


def test_success_writes_both_stores_and_computes_summary(env):
    cassandra = FakeCassandra()
    assert pipeline.run_once(SETTINGS, cassandra) == "success"
    summary, vehicles, weather = env.saved[0]
    assert (summary.vehicles_received, summary.vehicles_valid, summary.vehicles_available) == (2, 2, 1)
    assert summary.vehicles_critical == 1            # 10 % < 20 %
    assert summary.avg_battery_pct == 50.0 and summary.error_message is None
    assert weather.temperature_c == 8.0 and len(vehicles) == 2
    assert len(cassandra.saved) == 1 and env.loaded == [summary.snapshot_id]
    assert env.conn.closed


def test_critical_threshold_is_configurable(env):
    settings = Settings(postgres_password="x", max_retries=1, critical_battery_pct=95)
    pipeline.run_once(settings, FakeCassandra())
    assert env.saved[0][0].vehicles_critical == 2


def test_weather_failure_gives_partial_snapshot(env, monkeypatch):
    monkeypatch.setattr(pipeline, "get_current_weather", raiser(WeatherAPIError("down")))
    cassandra = FakeCassandra()
    assert pipeline.run_once(SETTINGS, cassandra) == "partial"
    summary, vehicles, weather = env.saved[0]
    assert weather is None and "weather: down" in summary.error_message and vehicles is not None
    assert len(cassandra.saved) == 1


def test_invalid_weather_payload_gives_partial_snapshot(env, monkeypatch):
    monkeypatch.setattr(pipeline, "get_current_weather", lambda lat, lon: {"current": {}})
    assert pipeline.run_once(SETTINGS, FakeCassandra()) == "partial"


def test_dott_failure_is_logged_without_touching_cassandra(env, monkeypatch):
    monkeypatch.setattr(pipeline, "get_vehicles", raiser(GBFSError("503")))
    cassandra = FakeCassandra()
    assert pipeline.run_once(SETTINGS, cassandra) == "failed"
    summary, vehicles, _ = env.saved[0]
    assert vehicles is None and summary.status == "failed" and "dott: 503" in summary.error_message
    assert cassandra.saved == [] and env.loaded == []


def test_response_without_valid_vehicle_is_a_failure(env, monkeypatch):
    monkeypatch.setattr(pipeline, "get_vehicles", lambda: [{"bike_id": None}, "x"])
    assert pipeline.run_once(SETTINGS, FakeCassandra()) == "failed"
    assert "aucun véhicule valide" in env.saved[0][0].error_message


def test_postgres_unreachable_aborts_cycle(env, monkeypatch):
    monkeypatch.setattr(pipeline.pg, "connect", raiser(OSError("refused")))
    cassandra = FakeCassandra()
    assert pipeline.run_once(SETTINGS, cassandra) == "failed"
    assert cassandra.saved == [] and env.saved == []


def test_postgres_write_error_closes_connection_and_skips_cassandra(env, monkeypatch):
    monkeypatch.setattr(pipeline.pg, "save_snapshot", raiser(RuntimeError("disk full")))
    cassandra = FakeCassandra()
    assert pipeline.run_once(SETTINGS, cassandra) == "failed"
    assert env.conn.closed and cassandra.saved == []


def test_cassandra_failure_keeps_postgres_data_and_flag_false(env):
    cassandra = FakeCassandra(error=RuntimeError("no replicas"))
    assert pipeline.run_once(SETTINGS, cassandra) == "success"
    assert len(env.saved) == 1 and env.loaded == []   # cassandra_loaded reste à false
    assert env.conn.closed


# ------------------------------------------------------------------ boucle principale
@pytest.fixture
def main_env(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    store = FakeCassandra()
    monkeypatch.setattr(pipeline, "CassandraStore", lambda settings: store)
    return store


@pytest.mark.parametrize("status,code", [("success", 0), ("partial", 0), ("failed", 1)])
def test_main_run_once_exit_code(main_env, monkeypatch, status, code):
    monkeypatch.setenv("RUN_ONCE", "true")
    monkeypatch.setattr(pipeline, "run_once", lambda settings, cassandra: status)
    assert pipeline.main() == code
    assert main_env.closed


def test_main_survives_unexpected_exception(main_env, monkeypatch):
    monkeypatch.setenv("RUN_ONCE", "true")
    monkeypatch.setattr(pipeline, "run_once", raiser(RuntimeError("boom")))
    assert pipeline.main() == 1


def test_main_loops_until_stop_signal(main_env, monkeypatch):
    handlers, runs = [], []
    monkeypatch.setattr(pipeline.signal, "signal", lambda sig, handler: handlers.append(handler))
    monkeypatch.setenv("COLLECT_INTERVAL_SECONDS", "0")

    def fake_run(settings, cassandra):
        runs.append(1)
        if len(runs) == 3:
            handlers[0]()  # SIGTERM : arrêt propre après ce cycle
        return "success"

    monkeypatch.setattr(pipeline, "run_once", fake_run)
    assert pipeline.main() == 0 and len(runs) == 3 and main_env.closed
