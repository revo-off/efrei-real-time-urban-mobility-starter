import pytest
from data_pipeline.api import dott_api


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


def test_discover_feeds_multilingual(monkeypatch):
    payload = {
        "data": {
            "en": {
                "feeds": [
                    {
                        "name": "free_bike_status",
                        "url": "https://example.com/vehicles"
                    }
                ]
            }
        }
    }

    monkeypatch.setattr(
        dott_api.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(payload)
    )

    feeds = dott_api.discover_feeds()

    assert "free_bike_status" in feeds
    assert feeds["free_bike_status"] == "https://example.com/vehicles"


def test_get_vehicles(monkeypatch):
    discovery = {
        "data": {
            "en": {
                "feeds": [
                    {
                        "name": "free_bike_status",
                        "url": "https://example.com/vehicles"
                    }
                ]
            }
        }
    }

    vehicles_data = {
        "data": {
            "bikes": [
                {
                    "bike_id": "bike-001",
                    "lat": 48.8566,
                    "lon": 2.3522,
                    "current_fuel_percent": 0.75
                }
            ]
        }
    }

    responses = [
        FakeResponse(discovery),
        FakeResponse(vehicles_data)
    ]

    monkeypatch.setattr(
        dott_api.requests,
        "get",
        lambda *args, **kwargs: responses.pop(0)
    )

    vehicles = dott_api.get_vehicles()

    assert len(vehicles) == 1
    assert vehicles[0]["bike_id"] == "bike-001"


def test_invalid_feed_structure(monkeypatch):
    monkeypatch.setattr(
        dott_api,
        "_get_json",
        lambda url: {"data": {"en": {"feeds": "invalid"}}}
    )

    with pytest.raises(dott_api.GBFSError):
        dott_api.discover_feeds()
