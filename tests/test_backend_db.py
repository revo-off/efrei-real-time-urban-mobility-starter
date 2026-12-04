"""Tests des accès bases du backend (pool PostgreSQL, session Cassandra) et de la configuration."""
import cassandra
import cassandra.cluster
import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.app import db
from backend.app.config import Settings
from backend.app.main import create_app

SETTINGS = Settings(postgres_host="db", postgres_password="pw", cassandra_hosts=("c1",))


class FakeConn:
    def __init__(self):
        self.session_args = None

    def set_session(self, **kwargs):
        self.session_args = kwargs

    def cursor(self, cursor_factory=None):
        return FakeCursor()


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakePool:
    instances = []

    def __init__(self, minconn, maxconn, **kwargs):
        self.kwargs, self.conn, self.returned, self.closed = kwargs, FakeConn(), [], False
        FakePool.instances.append(self)

    def getconn(self):
        return self.conn

    def putconn(self, conn, close=False):
        self.returned.append(close)

    def closeall(self):
        self.closed = True


@pytest.fixture
def pg(monkeypatch):
    FakePool.instances = []
    monkeypatch.setattr(db, "ThreadedConnectionPool", FakePool)
    return db.Postgres(SETTINGS)


def test_cursor_is_read_only_and_connection_returned(pg):
    with pg.cursor() as cur:
        assert cur is not None
    pool = FakePool.instances[0]
    assert pool.conn.session_args == {"readonly": True, "autocommit": True}
    assert pool.kwargs["host"] == "db" and pool.kwargs["password"] == "pw"
    assert pool.returned == [False]


def test_pool_is_created_once(pg):
    for _ in range(3):
        with pg.cursor():
            pass
    assert len(FakePool.instances) == 1


@pytest.mark.parametrize("error", [psycopg2.OperationalError("lost"), psycopg2.InterfaceError("closed")])
def test_broken_connection_is_discarded(pg, error):
    with pytest.raises(type(error)):
        with pg.cursor():
            raise error
    assert FakePool.instances[0].returned == [True]


def test_query_error_keeps_connection(pg):
    with pytest.raises(psycopg2.ProgrammingError):
        with pg.cursor():
            raise psycopg2.ProgrammingError("syntax")
    assert FakePool.instances[0].returned == [False]


def test_close_pool(pg):
    pg.close()                      # sans pool : sans effet
    with pg.cursor():
        pass
    pg.close()
    assert FakePool.instances[0].closed and pg._pool is None


# ------------------------------------------------------------------ Cassandra
class FakeSession:
    def __init__(self, error=None):
        self.error, self.calls = error, []

    def execute(self, query, params, timeout):
        self.calls.append((query, params, timeout))
        if self.error:
            raise self.error
        return iter(["row1", "row2"])


class FakeCluster:
    instances, session_error, connect_error = [], None, None

    def __init__(self, hosts, **kwargs):
        self.hosts, self.kwargs, self.shut = hosts, kwargs, False
        self.session = FakeSession(FakeCluster.session_error)
        FakeCluster.instances.append(self)

    def connect(self, keyspace):
        if FakeCluster.connect_error:
            raise FakeCluster.connect_error
        self.keyspace = keyspace
        return self.session

    def shutdown(self):
        self.shut = True


@pytest.fixture
def cass(monkeypatch):
    FakeCluster.instances, FakeCluster.session_error, FakeCluster.connect_error = [], None, None
    monkeypatch.setattr(cassandra.cluster, "Cluster", FakeCluster)
    return db.CassandraDB(SETTINGS)


def test_execute_returns_rows_and_reuses_session(cass):
    assert cass.execute("SELECT 1", ()) == ["row1", "row2"]
    cass.execute("SELECT 2", ())
    cluster = FakeCluster.instances[0]
    assert len(FakeCluster.instances) == 1 and cluster.keyspace == "mobility"
    assert cluster.kwargs["protocol_version"] == 4 and cluster.session.calls[0][2] == 10
    profile = cluster.kwargs["execution_profiles"][cassandra.cluster.EXEC_PROFILE_DEFAULT]
    assert profile.consistency_level == cassandra.ConsistencyLevel.LOCAL_QUORUM


def test_execute_error_resets_session(cass):
    FakeCluster.session_error = RuntimeError("timeout")
    with pytest.raises(RuntimeError):
        cass.execute("SELECT 1", ())
    assert FakeCluster.instances[0].shut and cass._session is None
    FakeCluster.session_error = None
    assert cass.execute("SELECT 1", ()) == ["row1", "row2"]   # reconnexion automatique
    assert len(FakeCluster.instances) == 2


def test_connection_error_shuts_cluster_down(cass):
    FakeCluster.connect_error = OSError("unreachable")
    with pytest.raises(OSError):
        cass.session()
    assert FakeCluster.instances[0].shut and cass._session is None


# ------------------------------------------------------------------ configuration et cycle de vie
def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST", "pg.internal")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("CASSANDRA_HOSTS", "a, b ,,c")
    monkeypatch.setenv("CORS_ORIGINS", "https://x.example")
    monkeypatch.setenv("DATA_STALE_AFTER_SECONDS", "60")
    s = Settings.from_env()
    assert (s.postgres_host, s.postgres_port) == ("pg.internal", 6543)
    assert s.cassandra_hosts == ("a", "b", "c") and s.cors_origins == ("https://x.example",)
    assert s.data_stale_after_seconds == 60


def test_settings_defaults(monkeypatch):
    for name in ("POSTGRES_HOST", "CASSANDRA_HOSTS", "CORS_ORIGINS", "DATA_STALE_AFTER_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    s = Settings.from_env()
    assert s.postgres_host == "localhost" and s.data_stale_after_seconds == 900
    assert "http://localhost:8501" in s.cors_origins


def test_app_closes_databases_on_shutdown():
    app = create_app(SETTINGS)
    closed = []
    app.state.pg.close = lambda: closed.append("pg")
    app.state.cassandra.close = lambda: closed.append("cassandra")
    with TestClient(app):
        pass
    assert closed == ["pg", "cassandra"]
