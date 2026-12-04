from datetime import datetime, timezone

import pytest

from data_pipeline import transform as t
from data_pipeline.pipeline import with_retries
from data_pipeline.api.dott_api import GBFSError

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
TS = int(NOW.timestamp()) - 60


def bike(**overrides):
    base = {
        "bike_id": "b1", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
        "current_fuel_percent": 0.5, "current_range_meters": 20000,
        "is_disabled": False, "is_reserved": False, "last_reported": TS,
    }
    base.update(overrides)
    return base


def test_valid_vehicle_is_normalized():
    res = t.clean_vehicles([bike()], NOW)
    row = res.vehicles.iloc[0]
    assert row.battery_pct == 50.0
    assert row.range_km == 20.0
    assert row.is_available is True or row.is_available == True  # noqa: E712
    assert row.last_reported == datetime.fromtimestamp(TS, tz=timezone.utc)
    assert res.rejected_total == 0


@pytest.mark.parametrize("value,expected", [
    (0, 0.0), (1, 100.0), (0.18, 18.0), (72, 72.0), (-0.1, None), (101, None),
    (None, None), ("abc", None), (float("nan"), None), (True, None),
])
def test_normalize_battery(value, expected):
    assert t.normalize_battery(value) == expected


def test_normalize_range():
    assert t.normalize_range_km(14500) == 14.5
    assert t.normalize_range_km(-1) is None
    assert t.normalize_range_km(None) is None


@pytest.mark.parametrize("rec,reason", [
    (bike(bike_id=None), "missing_bike_id"),
    (bike(bike_id="  "), "missing_bike_id"),
    (bike(lat=None), "missing_coordinates"),
    (bike(lon="x"), "missing_coordinates"),
    (bike(lat=91), "invalid_coordinates"),
    (bike(lon=-181), "invalid_coordinates"),
    (bike(lat=0, lon=0), "invalid_coordinates"),
    ("pas un objet", "not_an_object"),
])
def test_rejections(rec, reason):
    res = t.clean_vehicles([rec], NOW)
    assert res.rejected == {reason: 1}
    assert res.vehicles.empty


def test_duplicates_keep_latest_report():
    old = bike(current_fuel_percent=0.1, last_reported=TS - 600)
    new = bike(current_fuel_percent=0.9, last_reported=TS)
    res = t.clean_vehicles([new, old], NOW)
    assert len(res.vehicles) == 1 and res.duplicates == 1
    assert res.vehicles.iloc[0].battery_pct == 90.0


@pytest.mark.parametrize("disabled,reserved,expected", [
    (False, False, True), (True, False, False), (False, True, False),
    (True, True, False), (None, False, False), (False, None, False),
])
def test_availability_rule(disabled, reserved, expected):
    assert t.compute_availability(disabled, reserved) is expected


def test_missing_flags_make_vehicle_unavailable_but_kept():
    res = t.clean_vehicles([bike(is_disabled=None)], NOW)
    assert res.vehicles.iloc[0].is_available == False  # noqa: E712
    assert res.warnings["status_flag_missing_or_invalid"] == 1


def test_future_and_stale_timestamps():
    future = t.clean_vehicles([bike(last_reported=TS + 86400)], NOW).vehicles.iloc[0]
    assert future.last_reported is None and future.is_stale
    stale = t.clean_vehicles([bike(last_reported=TS - 7200)], NOW, 60).vehicles.iloc[0]
    assert stale.is_stale


def test_weather_ok_converts_to_utc():
    payload = {
        "latitude": 48.86, "longitude": 2.34, "utc_offset_seconds": 3600,
        "current": {"time": "2026-12-04T13:00", "temperature_2m": 8.0,
                    "relative_humidity_2m": 80, "precipitation": 0.0, "wind_speed_10m": 9.0},
    }
    obs = t.clean_weather(payload, 48.8566, 2.3522)
    assert obs.observed_at == datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    assert obs.temperature_c == 8.0


@pytest.mark.parametrize("patch", [
    {"temperature_2m": None}, {"relative_humidity_2m": 140}, {"precipitation": -1},
    {"wind_speed_10m": "x"}, {"temperature_2m": 999}, {"time": "n/a"},
])
def test_weather_invalid(patch):
    current = {"time": "2026-12-04T13:00", "temperature_2m": 8.0,
               "relative_humidity_2m": 80, "precipitation": 0.0, "wind_speed_10m": 9.0}
    current.update(patch)
    with pytest.raises(ValueError):
        t.clean_weather({"current": current}, 48.8566, 2.3522)


def test_weather_missing_current():
    with pytest.raises(ValueError):
        t.clean_weather({}, 48.8566, 2.3522)


def test_retries_then_success():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise GBFSError("boom")
        return "ok"

    delays = []
    assert with_retries(flaky, 3, 1.0, (GBFSError,), "t", sleep=delays.append) == "ok"
    assert delays == [1.0, 2.0]


def test_retries_exhausted_raises():
    def always():
        raise GBFSError("down")

    with pytest.raises(GBFSError):
        with_retries(always, 2, 0, (GBFSError,), "t", sleep=lambda _: None)
