from datetime import date

from transit.arrivals import Arrival, infer_arrivals
from transit.parse import VehiclePing

T0 = 1796342400  # 2026-12-04 00:00 UTC = 2026-12-03 19:00 Ottawa


def ping(ts, seq, stop, status="IN_TRANSIT_TO", trip="t1", start="20261203", vehicle="v1"):
    return VehiclePing(vehicle, trip, "95", start, stop, seq, status, 45.4, -75.7, ts)


def test_stopped_at_uses_earliest_ping():
    pings = [ping(T0, 1, "a", "STOPPED_AT"), ping(T0 + 30, 1, "a", "STOPPED_AT"), ping(T0 + 60, 2, "b")]
    assert infer_arrivals(pings) == [Arrival(date(2026, 12, 3), "t1", "95", "a", 1, T0, "stopped")]


def test_repeated_identical_pings_give_one_arrival():
    p = ping(T0, 1, "a", "STOPPED_AT")
    assert len(infer_arrivals([p, p, p, ping(T0 + 60, 2, "b")])) == 1


def test_skipped_stop_uses_first_ping_past_it():
    pings = [ping(T0, 1, "a"), ping(T0 + 30, 1, "a"), ping(T0 + 60, 2, "b"), ping(T0 + 90, 3, "c")]
    arrivals = infer_arrivals(pings)
    assert [(a.stop_id, a.arrived_at, a.method) for a in arrivals] == [
        ("a", T0 + 60, "passed"),
        ("b", T0 + 90, "passed"),
    ]


def test_after_midnight_counts_toward_start_date():
    late = T0 + 6 * 3600  # 01:00 Ottawa on Dec 4
    pings = [ping(late, 7, "z", "STOPPED_AT", start="20261203")]
    (a,) = infer_arrivals(pings)
    assert a.service_date == date(2026, 12, 3)


def test_missing_start_date_uses_ottawa_local_date():
    (a,) = infer_arrivals([ping(T0, 1, "a", "STOPPED_AT", start=None)])
    assert a.service_date == date(2026, 12, 3)


def test_stop_never_passed_has_no_arrival():
    assert infer_arrivals([ping(T0, 1, "a"), ping(T0 + 30, 1, "a")]) == []


def test_trips_are_kept_apart():
    pings = [
        ping(T0, 1, "a", "STOPPED_AT", trip="t1"),
        ping(T0 + 5, 1, "a", "STOPPED_AT", trip="t2", vehicle="v2"),
    ]
    assert sorted(a.trip_id for a in infer_arrivals(pings)) == ["t1", "t2"]
