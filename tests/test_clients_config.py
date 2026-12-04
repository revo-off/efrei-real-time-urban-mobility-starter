"""Cas d'erreur des clients Dott / Open-Meteo et configuration du pipeline."""
import pytest
import requests

from data_pipeline.api import dott_api, weather_api
from data_pipeline.config import Settings


class FakeResponse:
    def __init__(self, payload=None, status_error=None, json_error=False):
        self.payload, self.status_error, self.json_error = payload, status_error, json_error

    def raise_for_status(self):
        if self.status_error:
            raise self.status_error

    def json(self):
        if self.json_error:
            raise ValueError("not json")
        return self.payload


def patch_get(monkeypatch, module, *responses):
    queue = list(responses)

    def fake_get(*args, **kwargs):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(module.requests, "get", fake_get)


DISCOVERY = {"data": {"en": {"feeds": [
    {"name": "free_bike_status", "url": "https://x/bikes"},
    {"name": "station_information", "url": "https://x/info"},
    {"name": "station_status", "url": "https://x/status"},
    {"name": "broken"}, "not-a-dict"]}}}


# ------------------------------------------------------------------ Dott
@pytest.mark.parametrize("response,message", [
    (requests.ConnectionError("boom"), "Impossible de récupérer"),
    (FakeResponse(status_error=requests.HTTPError("503")), "Impossible de récupérer"),
    (FakeResponse(json_error=True), "pas un JSON valide"),
    (FakeResponse(payload=[1, 2]), "Format JSON inattendu"),
])
def test_dott_http_errors_become_gbfs_errors(monkeypatch, response, message):
    patch_get(monkeypatch, dott_api, response)
    with pytest.raises(dott_api.GBFSError, match=message):
        dott_api.discover_feeds()


def test_discover_feeds_ignores_malformed_entries(monkeypatch):
    patch_get(monkeypatch, dott_api, FakeResponse(DISCOVERY))
    assert set(dott_api.discover_feeds()) == {"free_bike_status", "station_information", "station_status"}


def test_discover_feeds_flat_structure(monkeypatch):
    flat = {"data": {"feeds": [{"name": "a", "url": "https://x/a"}]}}
    patch_get(monkeypatch, dott_api, FakeResponse(flat))
    assert dott_api.discover_feeds() == {"a": "https://x/a"}


def test_unknown_feed_lists_available_ones(monkeypatch):
    patch_get(monkeypatch, dott_api, FakeResponse(DISCOVERY))
    with pytest.raises(dott_api.GBFSError, match="free_bike_status"):
        dott_api.get_feed("nope")


@pytest.mark.parametrize("getter,key", [
    (dott_api.get_vehicles, "bikes"),
    (dott_api.get_station_information, "stations"),
    (dott_api.get_station_status, "stations"),
])
def test_feed_getters_return_lists_and_reject_invalid_payloads(monkeypatch, getter, key):
    patch_get(monkeypatch, dott_api, FakeResponse(DISCOVERY), FakeResponse({"data": {key: [{"id": 1}]}}))
    assert getter() == [{"id": 1}]
    patch_get(monkeypatch, dott_api, FakeResponse(DISCOVERY), FakeResponse({"data": {key: "oops"}}))
    with pytest.raises(dott_api.GBFSError):
        getter()


# ------------------------------------------------------------------ Open-Meteo
@pytest.mark.parametrize("response", [
    requests.Timeout("slow"),
    FakeResponse(status_error=requests.HTTPError("429")),
])
def test_weather_http_errors(monkeypatch, response):
    patch_get(monkeypatch, weather_api, response)
    with pytest.raises(weather_api.WeatherAPIError, match="Impossible"):
        weather_api.get_current_weather()


def test_weather_invalid_json(monkeypatch):
    patch_get(monkeypatch, weather_api, FakeResponse(json_error=True))
    with pytest.raises(weather_api.WeatherAPIError, match="JSON valide"):
        weather_api.get_current_weather()


# ------------------------------------------------------------------ configuration du pipeline
def test_pipeline_settings_require_postgres_password(monkeypatch):
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        Settings.from_env()


def test_pipeline_settings_from_env(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "pw")
    monkeypatch.setenv("COLLECT_INTERVAL_SECONDS", "42")
    monkeypatch.setenv("RUN_ONCE", "TRUE")
    monkeypatch.setenv("CRITICAL_BATTERY_PCT", "15")
    monkeypatch.setenv("CASSANDRA_HOSTS", "c1,c2")
    s = Settings.from_env()
    assert s.collect_interval_seconds == 42 and s.run_once is True
    assert s.critical_battery_pct == 15 and s.cassandra_hosts == ("c1", "c2")
    assert s.postgres_password == "pw"
