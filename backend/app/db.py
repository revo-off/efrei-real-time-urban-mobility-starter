"""Accès aux bases : PostgreSQL (pool) et Cassandra (session unique), connexions paresseuses.

Les deux bases peuvent démarrer après l'API : aucune connexion n'est ouverte au démarrage,
et un échec n'est jamais mis en cache (la requête suivante retente).
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from .config import Settings


class Postgres:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pool: ThreadedConnectionPool | None = None
        self._lock = threading.Lock()

    def _ensure_pool(self) -> ThreadedConnectionPool:
        with self._lock:
            if self._pool is None:
                s = self.settings
                self._pool = ThreadedConnectionPool(
                    1, 10, host=s.postgres_host, port=s.postgres_port, dbname=s.postgres_db,
                    user=s.postgres_user, password=s.postgres_password, connect_timeout=5,
                )
            return self._pool

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        """Curseur lecture seule rendant des dict. Connexion cassée -> retirée du pool."""
        pool = self._ensure_pool()
        conn = pool.getconn()
        broken = False
        try:
            conn.set_session(readonly=True, autocommit=True)
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                yield cur
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            broken = True
            raise
        finally:
            pool.putconn(conn, close=broken)

    def close(self) -> None:
        if self._pool is not None:
            self._pool.closeall()
            self._pool = None


class CassandraDB:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._cluster = None
        self._session = None
        self._lock = threading.Lock()

    def session(self):
        with self._lock:
            if self._session is None:
                from cassandra import ConsistencyLevel
                from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
                from cassandra.policies import DCAwareRoundRobinPolicy

                s = self.settings
                cluster = Cluster(
                    list(s.cassandra_hosts), port=s.cassandra_port, connect_timeout=5,
                    protocol_version=4,
                    execution_profiles={EXEC_PROFILE_DEFAULT: ExecutionProfile(
                        load_balancing_policy=DCAwareRoundRobinPolicy(),
                        consistency_level=ConsistencyLevel.LOCAL_QUORUM,
                    )},
                )
                try:
                    self._session = cluster.connect(s.cassandra_keyspace)
                except Exception:
                    cluster.shutdown()
                    raise
                self._cluster = cluster
            return self._session

    def execute(self, query: str, params: tuple) -> list[Any]:
        try:
            return list(self.session().execute(query, params, timeout=10))
        except Exception:
            self.close()  # session douteuse : reconnexion à la requête suivante
            raise

    def close(self) -> None:
        with self._lock:
            if self._cluster is not None:
                self._cluster.shutdown()
            self._cluster = self._session = None
