import json

import pytest

from transit.config import API_KEY_HEADER, TZ, FeedConfig, load_feeds


def test_load_feeds_parses_each_feed():
    env = {"FEEDS": json.dumps({"vehicle_positions": "https://a/vp", "trip_updates": "https://a/tu"})}
    assert load_feeds(env) == [
        FeedConfig("vehicle_positions", "https://a/vp"),
        FeedConfig("trip_updates", "https://a/tu"),
    ]


@pytest.mark.parametrize("env", [{}, {"FEEDS": "not json"}, {"FEEDS": "{}"}, {"FEEDS": '["x"]'}])
def test_load_feeds_rejects_missing_or_invalid(env):
    with pytest.raises(ValueError):
        load_feeds(env)


def test_constants():
    assert str(TZ) == "America/Toronto"
    assert API_KEY_HEADER == "Ocp-Apim-Subscription-Key"
