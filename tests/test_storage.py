"""Tests de la persistance : PostgreSQL (SQL émis) et Cassandra (écritures, reconnexion)."""
import time
import uuid
from datetime import datetime, timezone

import pytest

from data_pipeline import storage_cassandra as sc
from data_pipeline import storage_postgres as sp
from data_pipeline.config import Settings
from data_pipeline.transform import clean_vehicles, clean_weather

SETTINGS = Settings(postgres_password="secret", postgres_host="db", cassandra_hosts=("c1", "c2"))
NOW = datetime(2026, 12, 4, 10, 30, 15, tzinfo=timezone.utc)
RAW = [{"bike_id": f"b{i}", "lat": 48.85, "lon": 2.35, "current_fuel_percent": 0.5,
        "current_range_meters": 20000, "is_disabled": False, "is_reserved": False,
        "last_reported": int(time.time()) - 10} for i in range(3)]
VEHICLES = clean_vehicles(RAW, datetime.now(timezone.utc)).vehicles
WEATHER = clean_weather({"utc_offset_seconds": 0, "current": {
    "time": "2026-12-04T10:00", "temperature_2m": 8.0, "relative_humidity_2m": 80,
    "precipitation": 0.0, "wind_speed_10m": 9.0}}, 48.85, 2.35)


def make_summary(**kw):
    base = dict(snapshot_id=uuid.uuid4(), collected_at=NOW, status="success", vehicles_received=3,
                vehicles_valid=3, vehicles_available=3, vehicles_critical=1, avg_battery_pct=50.0)
    return sp.SnapshotSummary(**{**base, **kw})


# ------------------------------------------------------------------ PostgreSQL
class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append((sql, params))


class FakeConn:
    def __init__(self):
        self.log = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor(self.log)


def test_connect_uses_settings(monkeypatch):
    seen = {}
    monkeypatch.setattr(sp.psycopg2, "connect", lambda **kw: seen.update(kw) or "conn")
    assert sp.connect(SETTINGS) == "conn"
    assert seen["host"] == "db" and seen["password"] == "secret" and seen["dbname"] == "mobility"


def test_save_snapshot_writes_snapshot_vehicles_and_weather(monkeypatch):
    batches = []
    monkeypatch.setattr(sp, "execute_values", lambda cur, sql, rows, page_size: batches.append((sql, rows)))
    conn, summary = FakeConn(), make_summary()
    sp.save_snapshot(conn, summary, VEHICLES, WEATHER)

    insert_sql, params = conn.log[0]
    assert "INSERT INTO snapshots" in insert_sql and params["vehicles_critical"] == 1
    assert params["snapshot_id"] == str(summary.snapshot_id)
    sql, rows = batches[0]
    assert "ON CONFLICT (bike_id) DO UPDATE" in sql and len(rows) == 3
    assert rows[0][-2] == str(summary.snapshot_id) and rows[0][-1] == NOW
    assert "INSERT INTO weather_observations" in conn.log[1][0] and conn.log[1][1][4] == 8.0


def test_failed_snapshot_writes_only_the_journal_row(monkeypatch):
    monkeypatch.setattr(sp, "execute_values", lambda *a, **k: pytest.fail("pas de véhicules à écrire"))
    conn = FakeConn()
    sp.save_snapshot(conn, make_summary(status="failed", error_message="dott: down"), None, None)
    assert len(conn.log) == 1 and conn.log[0][1]["error_message"] == "dott: down"


def test_mark_cassandra_loaded():
    conn, snapshot_id = FakeConn(), uuid.uuid4()
    sp.mark_cassandra_loaded(conn, snapshot_id)
    assert "cassandra_loaded = TRUE" in conn.log[0][0] and conn.log[0][1] == (str(snapshot_id),)


# ------------------------------------------------------------------ Cassandra
class FakeSession:
    def __init__(self):
        self.executed, self.prepared = [], []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def prepare(self, query):
        self.prepared.append(query)
        return f"stmt-{len(self.prepared)}"


class FakeCluster:
    instances = []
    connect_error = None

    def __init__(self, hosts, **kwargs):
        self.hosts, self.kwargs, self.session, self.shut = hosts, kwargs, FakeSession(), False
        FakeCluster.instances.append(self)

    def connect(self):
        if FakeCluster.connect_error:
            raise FakeCluster.connect_error
        return self.session

    def shutdown(self):
        self.shut = True


@pytest.fixture
def cass(monkeypatch):
    FakeCluster.instances, FakeCluster.connect_error = [], None
    monkeypatch.setattr(sc, "Cluster", FakeCluster)
    calls = []

    def fake_concurrent(session, stmt, params, concurrency, raise_on_first_error):
        calls.append((stmt, list(params)))
        return [(True, None) for _ in params]

    monkeypatch.setattr(sc, "execute_concurrent_with_args", fake_concurrent)
    return sc.CassandraStore(SETTINGS), calls


def test_schema_is_split_into_statements_without_comments():
    statements = sc._load_schema("demo")
    assert statements[0].startswith("CREATE KEYSPACE IF NOT EXISTS demo")
    assert "NetworkTopologyStrategy" in statements[0] and "'datacenter1': 3" in statements[0]
    tables = [s for s in statements if s.startswith("CREATE TABLE")]
    assert len(tables) == 4 and all("demo." in t for t in tables)
    assert not any(line.strip().startswith("--") for s in statements for line in s.splitlines())
    assert not any("{keyspace}" in s for s in statements)


def test_schema_file_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, "SCHEMA_PATHS", (tmp_path / "absent.cql",))
    with pytest.raises(FileNotFoundError):
        sc._load_schema("demo")


def test_save_snapshot_writes_all_four_tables_with_quorum(cass):
    store, calls = cass
    store.save_snapshot(make_summary(), VEHICLES, WEATHER)
    cluster = FakeCluster.instances[0]
    assert cluster.hosts == ["c1", "c2"] and cluster.kwargs["protocol_version"] == 4
    profile = cluster.kwargs["execution_profiles"][sc.EXEC_PROFILE_DEFAULT]
    assert profile.consistency_level == sc.ConsistencyLevel.LOCAL_QUORUM

    (hour_stmt, hour_rows), (bike_stmt, bike_rows) = calls
    assert len(hour_rows) == len(bike_rows) == 3
    assert hour_rows[0][0] == "2026-12-04T10" and bike_rows[0][1] == "2026-12"
    inserts = [q for q, _ in cluster.session.executed if not str(q).startswith("CREATE")]
    assert len(inserts) == 2                       # KPI + météo
    kpi_params = cluster.session.executed[-2][1]
    assert kpi_params[2:] == (3, 3, 1, 50.0)       # valides, disponibles, critiques, batterie moyenne


def test_session_is_reused_and_weather_is_optional(cass):
    store, calls = cass
    store.save_snapshot(make_summary(), VEHICLES, None)
    store.save_snapshot(make_summary(), VEHICLES, None)
    assert len(FakeCluster.instances) == 1          # une seule connexion pour deux snapshots
    executed = FakeCluster.instances[0].session.executed
    assert not any("weather" in str(q) for q, _ in executed if not str(q).startswith("CREATE"))


def test_failed_row_closes_session_and_raises(cass, monkeypatch):
    store, _ = cass
    monkeypatch.setattr(sc, "execute_concurrent_with_args",
                        lambda *a, **k: [(True, None), (False, RuntimeError("replica down"))])
    with pytest.raises(RuntimeError, match="replica down"):
        store.save_snapshot(make_summary(), VEHICLES, WEATHER)
    assert FakeCluster.instances[0].shut and store._session is None  # reconnexion au prochain cycle


def test_connection_failure_shuts_cluster_down(cass):
    store, _ = cass
    FakeCluster.connect_error = OSError("no host")
    with pytest.raises(OSError):
        store.save_snapshot(make_summary(), VEHICLES, WEATHER)
    assert FakeCluster.instances[0].shut


def test_close_is_idempotent(cass):
    store, _ = cass
    store.close()
    store.save_snapshot(make_summary(), VEHICLES, WEATHER)
    store.close()
    store.close()
    assert FakeCluster.instances[0].shut and store._session is None
