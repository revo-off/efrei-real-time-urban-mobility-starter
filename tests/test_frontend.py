"""Tests du dashboard Streamlit : règles d'affichage, client API, graphiques et page complète."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

import api_client
import charts
import theme
from api_client import ApiError

NOW = datetime.now(timezone.utc)
APP_PATH = Path(__file__).resolve().parents[1] / "frontend" / "app.py"


# ------------------------------------------------------------------ règles de couleur
@pytest.mark.parametrize("pct,expected", [
    (0, "critical"), (19.9, "critical"), (20, "low"), (39.9, "low"), (40, "ok"), (100, "ok"),
    (None, "unknown"), (float("nan"), "unknown"),
])
def test_battery_category_boundaries(pct, expected):
    assert theme.battery_category(pct) == expected


def test_battery_rgb_uses_category_color():
    assert theme.battery_rgb(10)[:3] == theme.hex_to_rgb(theme.COLORS["critical"])
    assert theme.battery_rgb(30)[:3] == theme.hex_to_rgb(theme.COLORS["low"])
    assert theme.battery_rgb(80)[:3] == theme.hex_to_rgb(theme.COLORS["ok"])
    assert theme.battery_rgb(None)[:3] == theme.hex_to_rgb(theme.COLORS["unknown"])


@pytest.mark.parametrize("vehicle,expected", [
    ({"is_disabled": True, "is_reserved": True, "is_available": False}, "disabled"),
    ({"is_disabled": False, "is_reserved": True, "is_available": False}, "reserved"),
    ({"is_disabled": False, "is_reserved": False, "is_available": True}, "available"),
    ({"is_disabled": None, "is_reserved": None, "is_available": False}, "unknown"),
])
def test_vehicle_status_priority(vehicle, expected):
    assert theme.vehicle_status(vehicle) == expected


def test_dates_are_shown_in_paris_time():
    assert theme.format_paris("2026-12-04T12:00:00Z") == "04/12/2026 13:00:00"
    assert theme.format_paris("2026-07-04T12:00:00Z") == "04/07/2026 14:00:00"
    assert theme.format_paris(None) == "—" and theme.format_paris("n/a") == "—"


@pytest.mark.parametrize("seconds,text", [
    (None, "—"), (30, "il y a 30 s"), (600, "il y a 10 min"), (7200, "il y a 2 h"), (259200, "il y a 3 j"),
])
def test_humanize_age(seconds, text):
    assert theme.humanize_age(seconds) == text


# ------------------------------------------------------------------ client API
class FakeResponse:
    def __init__(self, payload, status=200, json_error=False):
        self.payload, self.status_code, self.json_error = payload, status, json_error

    def json(self):
        if self.json_error:
            raise ValueError("bad json")
        return self.payload


def test_get_sends_clean_params(monkeypatch):
    seen = {}

    def fake_get(url, params, timeout):
        seen.update(url=url, params=params)
        return FakeResponse({"ok": True})

    monkeypatch.setattr(requests, "get", fake_get)
    api_client.get_kpis({"available": True, "stale": None, "min_battery": 5.5})
    assert seen["url"].endswith("/kpis")
    assert seen["params"] == {"available": "true", "min_battery": 5.5, "low_battery_threshold": 20}


def test_get_maps_error_envelope(monkeypatch):
    envelope = {"error": {"code": "vehicle_not_found", "message": "inconnu"}}
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeResponse(envelope, 404))
    with pytest.raises(ApiError) as exc:
        api_client.get_vehicle("x")
    assert (exc.value.code, exc.value.status, exc.value.message) == ("vehicle_not_found", 404, "inconnu")


@pytest.mark.parametrize("raised,code", [
    (requests.Timeout(), "api_timeout"), (requests.ConnectionError(), "api_unreachable"),
])
def test_get_network_errors(monkeypatch, raised, code):
    def boom(*a, **k):
        raise raised

    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(ApiError) as exc:
        api_client.get("/health")
    assert exc.value.code == code


def test_get_invalid_json(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeResponse(None, 200, json_error=True))
    with pytest.raises(ApiError) as exc:
        api_client.get("/health")
    assert exc.value.code == "invalid_response"


def test_history_window_is_sent_as_iso_dates(monkeypatch):
    seen = {}
    monkeypatch.setattr(requests, "get", lambda url, params, timeout: seen.update(p=params) or FakeResponse({}))
    api_client.get_kpi_timeseries(6)
    since, until = (datetime.fromisoformat(seen["p"][k]) for k in ("since", "until"))
    assert until - since == timedelta(hours=6)


# ------------------------------------------------------------------ graphiques
def test_battery_distribution_bars_follow_color_bands():
    bins = [{"from_pct": i * 10, "to_pct": (i + 1) * 10, "count": i + 1} for i in range(10)]
    fig = charts.battery_distribution({"bins": bins})
    colors = list(fig.data[0].marker.color)
    assert colors[:2] == [theme.COLORS["critical"]] * 2      # 0-20 %
    assert colors[2:4] == [theme.COLORS["low"]] * 2          # 20-40 %
    assert colors[4:] == [theme.COLORS["ok"]] * 6            # 40 % et +
    assert list(fig.data[0].y) == list(range(1, 11))


def test_charts_show_empty_state():
    for fig in (charts.battery_distribution({"bins": []}), charts.range_distribution({"bins": []}),
                charts.status_breakdown([]), charts.vehicle_types([]),
                charts.battery_evolution([]), charts.critical_evolution([]),
                charts.availability_evolution([{"snapshot_ts": NOW.isoformat(), "vehicles_available": None}])):
        assert "Aucune donnée" in fig.layout.annotations[0].text


def test_timeseries_skip_null_points_and_status_uses_labels():
    pts = [{"snapshot_ts": "2026-12-04T10:00:00Z", "vehicles_critical": None, "avg_battery_pct": 50},
           {"snapshot_ts": "2026-12-04T10:05:00Z", "vehicles_critical": 4, "avg_battery_pct": 51}]
    assert list(charts.critical_evolution(pts).data[0].y) == [4]
    pie = charts.status_breakdown([{"status": "available", "count": 5}, {"status": "disabled", "count": 1},
                                   {"status": "reserved", "count": 0}])
    assert list(pie.data[0].labels) == ["Disponible", "Désactivé"]


# ------------------------------------------------------------------ page complète (AppTest)
SNAPSHOT = {"snapshot_id": "s1", "collected_at": NOW.isoformat(), "status": "success"}
KPIS = {
    "snapshot": SNAPSHOT, "vehicles_total": 1000, "vehicles_available": 950, "vehicles_unavailable": 50,
    "vehicles_disabled": 30, "vehicles_reserved": 20, "availability_rate_pct": 95.0,
    "avg_battery_pct": 55.5, "avg_range_km": 42.1, "low_battery_threshold_pct": 20,
    "low_battery_count": 120, "stale_count": 3, "weather": None,
}
VEHICLE = {"bike_id": "bike-1", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
           "battery_pct": 12.0, "range_km": 9.0, "is_disabled": False, "is_reserved": False,
           "is_available": True, "is_stale": False, "last_reported": NOW.isoformat()}
CANNED = {
    "get_kpis": lambda filters, thr=20: KPIS,
    "get_vehicle_types": lambda filters=None: [{"vehicle_type_id": "dott_bicycle", "count": 1000,
                                                "available": 950, "avg_battery_pct": 55.5}],
    "get_geojson": lambda filters: {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [2.35, 48.85]},
         "properties": {k: v for k, v in VEHICLE.items() if k not in ("lat", "lon")}}]},
    "list_vehicles": lambda filters, limit=1000: {"snapshot": SNAPSHOT, "total": 1, "limit": limit,
                                                  "offset": 0, "items": [VEHICLE]},
    "get_battery_distribution": lambda filters, bins=10: {"bins": [
        {"from_pct": i * 10, "to_pct": i * 10 + 10, "count": 10} for i in range(10)], "unknown_count": 0},
    "get_range_distribution": lambda filters, bin_km=10: {"bins": [
        {"from_km": 0, "to_km": 10, "count": 5}], "bin_km": 10, "unknown_count": 0},
    "get_status_breakdown": lambda filters: [{"status": "available", "count": 950},
                                             {"status": "disabled", "count": 30},
                                             {"status": "reserved", "count": 20},
                                             {"status": "unknown", "count": 0}],
    "get_kpi_timeseries": lambda hours: {"points": [
        {"snapshot_ts": (NOW - timedelta(minutes=5 * i)).isoformat(), "vehicles_valid": 1000,
         "vehicles_available": 950, "vehicles_critical": 100 + i, "avg_battery_pct": 55.0} for i in range(5)]},
    "get_vehicle": lambda bike_id: VEHICLE,
    "get_vehicle_history": lambda bike_id, hours: {"points": [
        {"snapshot_ts": NOW.isoformat(), "battery_pct": 12.0}]},
}


@pytest.fixture
def app(monkeypatch):
    from streamlit.testing.v1 import AppTest

    for name, impl in CANNED.items():
        monkeypatch.setattr(api_client, name, impl)

    def run(**overrides):
        for name, impl in overrides.items():
            monkeypatch.setattr(api_client, name, impl)
        at = AppTest.from_file(str(APP_PATH), default_timeout=30)
        return at.run()

    import streamlit as st
    st.cache_data.clear()
    return run


def test_dashboard_renders_all_kpis_and_tabs(app):
    at = app()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Véhicules"] == "1 000" and metrics["Disponibles"] == "950"
    assert metrics["Batterie moyenne"] == "55.5 %" and metrics["Autonomie moyenne"] == "42.1 km"
    assert metrics["Désactivés"] == "30" and metrics["Réservés"] == "20"
    assert metrics["🔴 Critiques (< 20 %)"] == "120" and metrics["Taux de disponibilité"] == "95.0 %"
    assert len(at.metric) == 8 and len(at.tabs) == 3
    assert any("Dernière ingestion" in m.value for m in at.markdown)


def test_critical_preset_sets_battery_filter_sent_to_api(app):
    received = []

    def kpis(filters, thr=20):
        received.append(dict(filters))
        return KPIS

    at = app(get_kpis=kpis)
    next(b for b in at.sidebar.button if "Critiques" in b.label).click().run()
    assert not at.exception
    assert at.session_state["battery_range"] == (0.0, 19.9)
    assert received[0]["max_battery"] is None and received[0]["min_battery"] is None  # sans filtre au départ
    assert received[-1]["max_battery"] == 19.9 and received[-1]["min_battery"] is None


def test_filters_are_translated_to_api_params(app):
    received = []

    def kpis(filters, thr=20):
        received.append(dict(filters))
        return KPIS

    at = app(get_kpis=kpis)
    at.sidebar.radio(key="availability").set_value("Disponibles")
    at.sidebar.slider(key="min_range").set_value(30)
    at.sidebar.selectbox(key="vehicle_type").set_value("dott_bicycle")
    at.sidebar.checkbox(key="hide_stale").check().run()
    assert received[-1] == {"available": True, "stale": False, "vehicle_type": "dott_bicycle",
                            "min_battery": None, "max_battery": None, "min_range_km": 30}


def test_no_data_shows_info_message(app):
    def no_data(filters, thr=20):
        raise ApiError("no_data", "vide", 404)

    at = app(get_kpis=no_data)
    assert not at.exception and not at.error
    assert any("Aucune collecte" in i.value for i in at.info)


def test_api_down_shows_error_not_crash(app):
    def down(*args, **kwargs):
        raise ApiError("api_unreachable", "Impossible de joindre l'API.")

    at = app(get_kpis=down, get_vehicle_types=down)
    assert not at.exception
    assert any("Impossible de joindre l'API" in e.value for e in at.error)


def test_history_failure_degrades_only_evolution_charts(app):
    def broken(hours):
        raise ApiError("database_unavailable", "Base de données indisponible.", 503)

    at = app(get_kpi_timeseries=broken)
    assert not at.exception and len(at.metric) == 8
    assert any("Historique indisponible" in w.value for w in at.warning)


def test_stale_ingestion_shows_warning(app):
    old = {**KPIS, "snapshot": {**SNAPSHOT, "collected_at": (NOW - timedelta(hours=2)).isoformat()}}
    at = app(get_kpis=lambda filters, thr=20: old)
    assert any("potentiellement" in w.value for w in at.warning)


def test_vehicle_search_shows_card_and_unknown_id_warns(app):
    at = app()
    at.text_input(key="bike_search").set_value("bike-1").run()
    assert not at.exception
    assert any("bike-1" in m.value for m in at.markdown)

    def not_found(bike_id):
        raise ApiError("vehicle_not_found", "inconnu", 404)

    at = app(get_vehicle=not_found)
    at.text_input(key="bike_search").set_value("zzz").run()
    assert any("zzz" in w.value for w in at.warning)


def test_timeseries_axis_uses_paris_time():
    winter = charts.critical_evolution([{"snapshot_ts": "2026-12-04T10:00:00Z", "vehicles_critical": 1}])
    summer = charts.critical_evolution([{"snapshot_ts": "2026-07-04T10:00:00Z", "vehicles_critical": 1}])
    assert winter.data[0].x[0].hour == 11 and summer.data[0].x[0].hour == 12  # UTC+1 / UTC+2


def test_every_client_function_targets_its_endpoint(monkeypatch):
    seen = []
    monkeypatch.setattr(api_client, "get", lambda path, params=None: seen.append((path, params)) or {})
    f = {"available": True}
    api_client.get_geojson(f)
    api_client.list_vehicles(f, 50)
    api_client.get_battery_distribution(f, 5)
    api_client.get_range_distribution(f, 20)
    api_client.get_status_breakdown(f)
    api_client.get_vehicle_types()
    api_client.get_vehicle("abc")
    api_client.get_vehicle_history("abc", 6)
    paths = [p for p, _ in seen]
    assert paths == ["/vehicles/geojson", "/vehicles", "/stats/battery-distribution",
                     "/stats/range-distribution", "/stats/status-breakdown", "/stats/vehicle-types",
                     "/vehicles/abc", "/vehicles/abc/history"]
    assert seen[1][1] == {"available": True, "limit": 50, "sort_by": "battery_pct", "order": "asc"}
    assert seen[2][1]["bins"] == 5 and seen[3][1]["bin_km"] == 20
