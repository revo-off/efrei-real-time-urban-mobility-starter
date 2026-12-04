"""Tests de l'API FastAPI avec de fausses bases (aucun service externe requis)."""
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.deps import get_cassandra, get_pg
from backend.app.main import create_app

NOW = datetime.now(timezone.utc)
SNAP = {"snapshot_id": "11111111-1111-1111-1111-111111111111", "collected_at": NOW, "status": "success"}
VEHICLE = {
    "bike_id": "b1", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
    "battery_pct": 80.0, "range_km": 40.0, "is_disabled": False, "is_reserved": False,
    "is_available": True, "is_stale": False, "last_reported": NOW,
}


class FakePG:
    """handler(sql, params) -> liste de lignes ; enregistre les requêtes exécutées."""

    def __init__(self, handler):
        self.handler, self.queries = handler, []

    @contextmanager
    def cursor(self):
        pg = self

        class Cur:
            rows = []

            def execute(self, sql, params=()):
                pg.queries.append((sql, list(params)))
                Cur.rows = pg.handler(sql, list(params))

            def fetchall(self):
                return Cur.rows

            def fetchone(self):
                return Cur.rows[0] if Cur.rows else None

        yield Cur()


class FakeCassandra:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.calls = rows or [], error, []

    def execute(self, query, params):
        self.calls.append((query, params))
        if self.error:
            raise self.error
        return self.rows


def default_handler(sql, params):
    if "FROM snapshots" in sql and "LIMIT 1" in sql:
        return [SNAP]
    if "FROM snapshots" in sql:
        return [{**SNAP, "vehicles_received": 10, "vehicles_valid": 9, "vehicles_rejected": 1,
                 "vehicles_duplicates": 0, "vehicles_available": 9, "vehicles_critical": 2,
                 "avg_battery_pct": 55.0,
                 "cassandra_loaded": True, "error_message": None}]
    if "weather_observations" in sql:
        return [{"observed_at": NOW, "temperature_c": 8.0, "humidity_pct": 80.0,
                 "precipitation_mm": 0.0, "wind_speed_kmh": 9.0}]
    if "AS total" in sql:
        return [{"total": 4, "available": 3, "avg_battery": 61.26, "avg_range": 30.0,
                 "low_battery": 1, "stale": 1, "disabled": 1, "reserved": 0}]
    if "range_km /" in sql:
        return [{"bucket": 0, "n": 2}, {"bucket": 3, "n": 4}]
    if "AS status" in sql:
        return [{"status": "available", "n": 7}, {"status": "disabled", "n": 2}]
    if "AS bucket" in sql:
        return [{"bucket": 0, "n": 3}, {"bucket": 9, "n": 5}]
    if "count(*) AS n" in sql and "IS NULL" in sql:
        return [{"n": 2}]
    if "count(*) AS n" in sql:
        return [{"n": 42}]
    if "GROUP BY vehicle_type_id" in sql:
        return [{"vehicle_type_id": "dott_bicycle", "count": 4, "available": 3, "avg_battery_pct": 61.26}]
    if "FROM vehicles" in sql:
        return [VEHICLE]
    return []


def make_client(handler=default_handler, cassandra=None):
    app = create_app(Settings())
    pg = FakePG(handler)
    app.dependency_overrides[get_pg] = lambda: pg
    app.dependency_overrides[get_cassandra] = lambda: cassandra or FakeCassandra()
    return TestClient(app, raise_server_exceptions=False), pg


def test_health_ok():
    client, _ = make_client()
    body = client.get("/api/health")
    assert body.status_code == 200
    assert body.json()["status"] == "ok" and body.json()["data_fresh"] is True


def test_health_degraded_when_cassandra_down():
    client, _ = make_client(cassandra=FakeCassandra(error=RuntimeError("x")))
    body = client.get("/api/health").json()
    assert body["status"] == "degraded" and body["cassandra"]["ok"] is False


def test_health_degraded_when_data_stale():
    stale = {**SNAP, "collected_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}
    client, _ = make_client(lambda sql, p: [stale])
    assert client.get("/api/health").json()["status"] == "degraded"


def test_health_down_when_postgres_down():
    def boom(sql, params):
        raise psycopg2.OperationalError("down")

    client, _ = make_client(boom)
    res = client.get("/api/health")
    assert res.status_code == 503 and res.json()["status"] == "down"
    assert res.json()["postgres"]["error"] == "OperationalError"


def test_kpis_values_and_filters_applied():
    client, pg = make_client()
    res = client.get("/api/kpis?min_battery=50&available=true&low_battery_threshold=25")
    body = res.json()
    assert res.status_code == 200
    assert body["vehicles_total"] == 4 and body["vehicles_unavailable"] == 1
    assert body["availability_rate_pct"] == 75.0 and body["avg_battery_pct"] == 61.3
    assert body["vehicles_disabled"] == 1 and body["vehicles_reserved"] == 0
    assert body["low_battery_threshold_pct"] == 25 and body["weather"]["temperature_c"] == 8.0
    sql, params = next(q for q in pg.queries if "AS total" in q[0])
    assert "battery_pct >= %s" in sql and "is_available = %s" in sql
    assert params == [25.0, SNAP["snapshot_id"], True, 50.0]


def test_kpis_no_data_is_404():
    client, _ = make_client(lambda sql, p: [])
    res = client.get("/api/kpis")
    assert res.status_code == 404 and res.json()["error"]["code"] == "no_data"


def test_kpis_empty_fleet_has_null_rate():
    def handler(sql, params):
        if "AS total" in sql:
            return [{"total": 0, "available": 0, "avg_battery": None, "avg_range": None,
                     "low_battery": 0, "stale": 0, "disabled": 0, "reserved": 0}]
        return default_handler(sql, params)

    client, _ = make_client(handler)
    body = client.get("/api/kpis").json()
    assert body["availability_rate_pct"] is None and body["avg_battery_pct"] is None


def test_vehicles_list_pagination_and_sort():
    client, pg = make_client()
    body = client.get("/api/vehicles?limit=5&offset=10&sort_by=battery_pct&order=desc&vehicle_type=dott_bicycle").json()
    assert body["total"] == 42 and body["limit"] == 5 and body["offset"] == 10
    assert body["items"][0]["bike_id"] == "b1"
    sql, params = pg.queries[-1]
    assert "ORDER BY battery_pct DESC NULLS LAST" in sql
    assert params[-2:] == [5, 10] and "dott_bicycle" in params


def test_vehicles_empty_without_snapshot():
    client, _ = make_client(lambda sql, p: [])
    body = client.get("/api/vehicles").json()
    assert body["items"] == [] and body["total"] == 0 and body["snapshot"] is None


@pytest.mark.parametrize("query,field", [
    ("limit=0", "limit"), ("limit=5000", "limit"), ("offset=-1", "offset"),
    ("sort_by=password", "sort_by"), ("min_battery=150", "min_battery"),
    ("available=maybe", "available"), ("min_lat=95", "min_lat"),
])
def test_validation_errors_use_error_envelope(query, field):
    client, _ = make_client()
    res = client.get(f"/api/vehicles?{query}")
    body = res.json()
    assert res.status_code == 422 and body["error"]["code"] == "validation_error"
    assert any(d["field"] == field for d in body["error"]["details"])


@pytest.mark.parametrize("query", ["min_battery=90&max_battery=10", "min_lat=49&max_lat=48",
                                   "min_lon=3&max_lon=2"])
def test_inverted_ranges_rejected(query):
    client, _ = make_client()
    res = client.get(f"/api/vehicles?{query}")
    assert res.status_code == 422 and res.json()["error"]["code"] == "validation_error"


def test_sql_injection_attempt_is_only_a_parameter():
    client, pg = make_client()
    client.get("/api/vehicles", params={"vehicle_type": "x'; DROP TABLE vehicles;--"})
    sql, params = pg.queries[-1]
    assert "DROP" not in sql and "x'; DROP TABLE vehicles;--" in params


def test_geojson_structure():
    client, _ = make_client()
    body = client.get("/api/vehicles/geojson?limit=1").json()
    feature = body["features"][0]
    assert body["type"] == "FeatureCollection"
    assert feature["geometry"] == {"type": "Point", "coordinates": [2.35, 48.85]}
    assert feature["properties"]["bike_id"] == "b1" and "lat" not in feature["properties"]


def test_vehicle_detail_and_404():
    client, _ = make_client()
    assert client.get("/api/vehicles/b1").json()["bike_id"] == "b1"
    missing, _ = make_client(lambda sql, p: [])
    res = missing.get("/api/vehicles/zzz")
    assert res.status_code == 404 and res.json()["error"]["code"] == "vehicle_not_found"


def test_battery_distribution_fills_empty_bins():
    client, _ = make_client()
    body = client.get("/api/stats/battery-distribution?bins=10").json()
    counts = [b["count"] for b in body["bins"]]
    assert len(counts) == 10 and counts[0] == 3 and counts[9] == 5 and sum(counts) == 8
    assert body["bins"][1] == {"from_pct": 10.0, "to_pct": 20.0, "count": 0}
    assert body["unknown_count"] == 2


def test_vehicle_types_stats():
    client, _ = make_client()
    body = client.get("/api/stats/vehicle-types").json()
    assert body == [{"vehicle_type_id": "dott_bicycle", "count": 4, "available": 3, "avg_battery_pct": 61.3}]


def test_snapshots_and_weather():
    client, _ = make_client()
    assert client.get("/api/snapshots?limit=3").json()[0]["vehicles_valid"] == 9
    assert client.get("/api/weather/current").json()["humidity_pct"] == 80.0
    empty, _ = make_client(lambda sql, p: [])
    assert empty.get("/api/weather/current").status_code == 404


def test_vehicle_history_points_in_chronological_order():
    ts = [datetime(2026, 12, 4, 10, 2), datetime(2026, 12, 4, 10, 1)]  # Cassandra : DESC, naïf
    rows = [SimpleNamespace(snapshot_ts=t, lat=48.8, lon=2.3, battery_pct=18.200000762939453,
                            range_km=14.5, is_available=True) for t in ts]
    cass = FakeCassandra(rows=rows)
    client, _ = make_client(cassandra=cass)
    res = client.get("/api/vehicles/b1/history?since=2026-12-04T00:00:00Z&until=2026-12-04T12:00:00Z")
    pts = res.json()["points"]
    assert res.status_code == 200 and [p["snapshot_ts"] for p in pts] == sorted(p["snapshot_ts"] for p in pts)
    assert pts[0]["battery_pct"] == 18.2
    assert cass.calls[0][1][:2] == ("b1", "2026-12")


def test_history_spans_months():
    cass = FakeCassandra()
    client, _ = make_client(cassandra=cass)
    client.get("/api/vehicles/b1/history?since=2026-11-20T00:00:00Z&until=2026-12-05T00:00:00Z")
    assert [c[1][1] for c in cass.calls] == ["2026-12", "2026-11"]


@pytest.mark.parametrize("query", [
    "since=2026-12-05T00:00:00Z&until=2026-12-04T00:00:00Z",
    "since=2025-01-01T00:00:00Z&until=2026-12-04T00:00:00Z",
    "since=not-a-date",
])
def test_history_window_validation(query):
    client, _ = make_client()
    for path in ("/api/vehicles/b1/history", "/api/timeseries/kpis", "/api/weather/history"):
        assert client.get(f"{path}?{query}").status_code == 422


def test_timeseries_and_weather_history():
    kpi = SimpleNamespace(snapshot_ts=datetime(2026, 12, 4, 10, 0), vehicles_valid=10,
                          vehicles_available=9, vehicles_critical=1, avg_battery_pct=55.0)
    wx = SimpleNamespace(snapshot_ts=datetime(2026, 12, 4, 10, 0), observed_at=datetime(2026, 12, 4, 9, 30),
                         temperature_c=8.0, humidity_pct=80.0, precipitation_mm=0.0, wind_speed_kmh=9.0)
    client, _ = make_client(cassandra=FakeCassandra(rows=[kpi]))
    params = "since=2026-12-04T00:00:00Z&until=2026-12-04T12:00:00Z"
    assert client.get(f"/api/timeseries/kpis?{params}").json()["points"][0]["vehicles_available"] == 9
    client, _ = make_client(cassandra=FakeCassandra(rows=[wx]))
    assert client.get(f"/api/weather/history?{params}").json()["points"][0]["temperature_c"] == 8.0


def test_cassandra_down_gives_503_envelope():
    class CassandraError(Exception):
        __module__ = "cassandra.cluster"

    client, _ = make_client(cassandra=FakeCassandra(error=CassandraError("nope")))
    res = client.get("/api/timeseries/kpis")
    assert res.status_code == 503 and res.json()["error"]["code"] == "database_unavailable"


def test_postgres_down_gives_503_and_unexpected_gives_500_without_details():
    def boom(sql, params):
        raise psycopg2.OperationalError("password=secret host=10.0.0.1")

    client, _ = make_client(boom)
    res = client.get("/api/vehicles")
    assert res.status_code == 503 and "secret" not in res.text

    client, _ = make_client(lambda sql, p: (_ for _ in ()).throw(ValueError("internal detail")))
    res = client.get("/api/vehicles")
    assert res.status_code == 500 and "internal detail" not in res.text
    assert res.json()["error"]["code"] == "internal_error"


def test_unknown_route_and_method_use_envelope():
    client, _ = make_client()
    assert client.get("/api/nope").json()["error"]["code"] == "not_found"
    res = client.post("/api/vehicles")
    assert res.status_code == 405 and res.json()["error"]["code"] == "method_not_allowed"


def test_openapi_and_docs_exposed():
    client, _ = make_client()
    assert client.get("/api/docs").status_code == 200
    paths = client.get("/api/openapi.json").json()["paths"]
    assert "/api/health" in paths and "/api/vehicles/{bike_id}/history" in paths


def test_range_distribution_contiguous_bins():
    client, pg = make_client()
    body = client.get("/api/stats/range-distribution?bin_km=10").json()
    assert [b["count"] for b in body["bins"]] == [2, 0, 0, 4]
    assert body["bins"][3] == {"from_km": 30.0, "to_km": 40.0, "count": 4}
    assert body["unknown_count"] == 2 and body["bin_km"] == 10
    assert client.get("/api/stats/range-distribution?bin_km=0").status_code == 422


def test_range_distribution_without_snapshot():
    client, _ = make_client(lambda sql, p: [])
    assert client.get("/api/stats/range-distribution").json()["bins"] == []


def test_status_breakdown_always_returns_four_categories():
    client, _ = make_client()
    body = client.get("/api/stats/status-breakdown?vehicle_type=dott_bicycle").json()
    assert body == [{"status": "available", "count": 7}, {"status": "reserved", "count": 0},
                    {"status": "disabled", "count": 2}, {"status": "unknown", "count": 0}]
    empty, _ = make_client(lambda sql, p: [])
    assert [c["count"] for c in empty.get("/api/stats/status-breakdown").json()] == [0, 0, 0, 0]


def test_timeseries_exposes_critical_count_and_tolerates_legacy_rows():
    new = SimpleNamespace(snapshot_ts=datetime(2026, 12, 4, 10, 0), vehicles_valid=10,
                          vehicles_available=9, vehicles_critical=3, avg_battery_pct=55.0)
    old = SimpleNamespace(snapshot_ts=datetime(2026, 12, 4, 9, 0), vehicles_valid=10,
                          vehicles_available=9, vehicles_critical=None, avg_battery_pct=55.0)
    client, _ = make_client(cassandra=FakeCassandra(rows=[new, old]))
    pts = client.get("/api/timeseries/kpis?since=2026-12-04T00:00:00Z&until=2026-12-04T12:00:00Z").json()["points"]
    assert [p["vehicles_critical"] for p in pts] == [None, 3]


def test_liveness_never_touches_the_databases():
    def boom(sql, params):
        raise AssertionError("la vivacité ne doit pas interroger la base")

    client, pg = make_client(boom, cassandra=FakeCassandra(error=RuntimeError("down")))
    res = client.get("/api/health/live")
    assert res.status_code == 200 and res.json() == {"status": "alive"} and pg.queries == []


def test_every_filter_becomes_a_bound_sql_clause():
    client, pg = make_client()
    res = client.get("/api/vehicles", params={
        "available": "false", "stale": "true", "vehicle_type": "dott_bicycle", "min_battery": 10,
        "max_battery": 90, "min_range_km": 5, "min_lat": 48.8, "max_lat": 48.9,
        "min_lon": 2.2, "max_lon": 2.4})
    assert res.status_code == 200
    sql, params = pg.queries[-1]
    for clause in ("is_available = %s", "is_stale = %s", "vehicle_type_id = %s", "battery_pct >= %s",
                   "battery_pct <= %s", "range_km >= %s", "lat >= %s", "lat <= %s",
                   "lon >= %s", "lon <= %s"):
        assert clause in sql
    assert params[:11] == [SNAP["snapshot_id"], False, True, "dott_bicycle", 10.0, 90.0, 5.0,
                           48.8, 48.9, 2.2, 2.4]
