import pytest

from tests.feedgen import trip_update_feed, vehicle_feed
from transit.parse import TripStatus, VehiclePing, parse_trip_updates, parse_vehicle_positions

PING = {
    "vehicle_id": "v1",
    "trip_id": "t1",
    "route_id": "95",
    "start_date": "20261203",
    "stop_id": "s9",
    "seq": 4,
    "status": "STOPPED_AT",
    "lat": 45.4,
    "lon": -75.7,
    "ts": 1_764_806_500,
}


def test_vehicle_fields_round_trip():
    (ping,) = parse_vehicle_positions(vehicle_feed([PING]))
    assert ping == VehiclePing(
        vehicle_id="v1",
        trip_id="t1",
        route_id="95",
        start_date="20261203",
        stop_id="s9",
        stop_sequence=4,
        status="STOPPED_AT",
        lat=ping.lat,
        lon=ping.lon,
        ts=1_764_806_500,
    )
    assert abs(ping.lat - 45.4) < 1e-4 and abs(ping.lon + 75.7) < 1e-4


def test_missing_timestamp_falls_back_to_header():
    (ping,) = parse_vehicle_positions(vehicle_feed([{**PING, "ts": None}], header_ts=1_764_806_999))
    assert ping.ts == 1_764_806_999


def test_entities_without_trip_are_skipped():
    assert parse_vehicle_positions(vehicle_feed([{**PING, "trip_id": None}])) == []


def test_unset_optional_fields_are_none():
    (ping,) = parse_vehicle_positions(
        vehicle_feed([{**PING, "start_date": None, "stop_id": None, "seq": None}])
    )
    assert (ping.start_date, ping.stop_id, ping.stop_sequence) == (None, None, None)


def test_trip_updates_keep_cancellations():
    blob = trip_update_feed(
        [
            {
                "trip_id": "t1",
                "route_id": "95",
                "start_date": "20261203",
                "relationship": "CANCELED",
                "ts": 5,
            },
            {"trip_id": "t2", "route_id": "6", "start_date": "20261203"},
        ],
        header_ts=9,
    )
    assert parse_trip_updates(blob) == [
        TripStatus("t1", "95", "20261203", "CANCELED", 5),
        TripStatus("t2", "6", "20261203", "SCHEDULED", 9),
    ]


@pytest.mark.parametrize("bad", ["2026-12-03", "20261332", "2026123", "junk", " 20261203"])
def test_malformed_start_date_is_treated_as_missing(bad):
    (ping,) = parse_vehicle_positions(vehicle_feed([{**PING, "start_date": bad}]))
    (status,) = parse_trip_updates(trip_update_feed([{"trip_id": "t1", "start_date": bad}]))
    assert (ping.start_date, status.start_date) == (None, None)


def test_start_time_is_kept_when_the_feed_has_one():
    (ping,) = parse_vehicle_positions(vehicle_feed([{**PING, "start_time": "24:05:00"}]))
    assert ping.start_time == "24:05:00"
    (trip,) = parse_trip_updates(trip_update_feed([{"trip_id": "t1", "start_time": "08:00:00"}]))
    assert trip.start_time == "08:00:00"
    (ping,) = parse_vehicle_positions(vehicle_feed([PING]))
    assert ping.start_time is None
