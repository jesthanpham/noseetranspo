import math
from datetime import date

from transit.arrivals import MAX_GAP_S, Arrival, infer_arrivals
from transit.geometry import Shape, TripGeometry

T0 = 1796342400  # 2026-12-04 00:00 UTC = 2026-12-03 19:00 Ottawa
M_PER_DEG = 6371008.8 * math.pi / 180  # metres per degree of latitude in our projection
LAT0, LON0 = 45.4, -75.7
COS = math.cos(math.radians(LAT0))


def at(north_m, east_m=0.0):
    return LAT0 + north_m / M_PER_DEG, LON0 + east_m / (M_PER_DEG * COS)


def line_shape(*pts_m):
    return Shape.from_latlon([at(n, e) for n, e in pts_m])


def geometry(shape, stops):
    """stops: (sequence, stop_id, distance_m along the shape)."""
    return TripGeometry(shape=shape, stops=list(stops))


STRAIGHT = geometry(
    line_shape((0, 0), (3000, 0)),
    [(1, "a", 0.0), (2, "b", 500.0), (3, "c", 1500.0), (4, "d", 2900.0)],
)


def ping(ts, north_m, east_m=0.0, trip="t1", start="20261203", vehicle="v1"):
    from transit.parse import VehiclePing

    lat, lon = at(north_m, east_m)
    return VehiclePing(vehicle, trip, "95", start, None, None, "IN_TRANSIT_TO", lat, lon, ts)


def run(pings, geom=STRAIGHT):
    return infer_arrivals(pings, {"t1": geom})


def times(arrivals):
    return {a.stop_id: a.arrived_at for a in arrivals}


def test_interpolates_time_between_bracketing_pings():
    pings = [
        ping(T0, 100),
        ping(T0 + 60, 400),
        ping(T0 + 120, 1000),
        ping(T0 + 180, 2000),
        ping(T0 + 240, 3000),
    ]
    arrivals = run(pings)
    # b at 500 m: 100 m into the 600 m leg between T0+60 and T0+120
    # c at 1500 m: halfway along the 1000 m leg between T0+120 and T0+180
    # d at 2900 m: 900 of 1000 m between T0+180 and T0+240
    assert times(arrivals) == {"b": T0 + 70, "c": T0 + 150, "d": T0 + 234}
    assert arrivals[0] == Arrival(date(2026, 12, 3), "t1", "95", "b", 2, T0 + 70, "interpolated")


def test_stops_before_first_ping_and_after_last_ping_get_nothing():
    pings = [ping(T0, 600), ping(T0 + 60, 1000)]
    assert run(pings) == []


def test_stop_inside_a_long_gap_gets_no_arrival():
    pings = [ping(T0, 100), ping(T0 + 60, 400), ping(T0 + 60 + MAX_GAP_S + 1, 1000), ping(T0 + 400, 2000)]
    assert "b" not in times(run(pings))  # 500 m is inside the over-long gap
    assert "c" in times(run(pings))  # the following leg is short enough


def test_gap_of_exactly_the_limit_is_allowed():
    pings = [ping(T0, 100), ping(T0 + MAX_GAP_S, 900)]
    assert times(run(pings)) == {"b": T0 + MAX_GAP_S // 2}


def test_ping_far_from_the_shape_is_dropped():
    clean = [ping(T0, 100), ping(T0 + 60, 400), ping(T0 + 120, 1000), ping(T0 + 180, 2000)]
    noisy = [*clean, ping(T0 + 90, 700, east_m=500)]  # 500 m off the road
    assert run(noisy) == run(clean)


def test_backwards_jitter_is_ignored():
    clean = [ping(T0, 100), ping(T0 + 60, 400), ping(T0 + 120, 1000), ping(T0 + 180, 2000)]
    jittery = [*clean[:3], ping(T0 + 150, 950), clean[3]]
    assert run(jittery) == run(clean)
    assert times(run(jittery))["c"] == T0 + 150


def test_lone_jump_ahead_does_not_hide_the_genuine_pings_after_it():
    pings = [
        ping(T0, 400),
        ping(T0 + 60, 800),
        ping(T0 + 120, 2000),  # bogus: on the road and within the speed limit, but too far ahead
        ping(T0 + 180, 1200),
        ping(T0 + 240, 1600),
        ping(T0 + 300, 2000),
    ]
    arrivals = run(pings)
    # b at 500 m: 100 of 400 m between T0 and T0+60; c at 1500 m: 300 of 400 m between T0+180 and T0+240
    assert times(arrivals) == {"b": T0 + 15, "c": T0 + 225}
    assert [a.arrived_at for a in sorted(arrivals, key=lambda a: a.stop_sequence)] == sorted(
        a.arrived_at for a in arrivals
    )


def test_genuine_fast_ping_is_kept():
    pings = [
        ping(T0, 400),
        ping(T0 + 60, 800),
        ping(T0 + 120, 2000),  # a real 20 m/s stretch: the pings after it agree
        ping(T0 + 180, 2400),
        ping(T0 + 240, 2800),
    ]
    # c at 1500 m: 700 of 1200 m between T0+60 and T0+120
    assert times(run(pings)) == {"b": T0 + 15, "c": T0 + 95}


def test_loop_shape_does_not_snap_to_the_wrong_leg():
    # Up a road, 20 m across, and straight back down the same road. A ping on the way out that
    # drifts 18 m east is closer to the way back (2 m) than to the way out (18 m).
    shape = line_shape((0, 0), (2000, 0), (2000, 20), (0, 20))
    geom = geometry(shape, [(1, "a", 0.0), (2, "b", 1500.0), (3, "c", 2520.0), (4, "d", 3900.0)])
    pings = [
        ping(T0, 1000, 0),
        ping(T0 + 60, 1400, 0),
        ping(T0 + 120, 1600, 18),  # naive nearest point: the return leg, 2520 m + along the shape
        ping(T0 + 180, 2000, 10),  # round the top of the loop (2010 m)
        ping(T0 + 240, 1500, 20),  # now genuinely on the way back (2520 m)
        ping(T0 + 300, 100, 20),  # 3920 m
    ]
    got = times(infer_arrivals(pings, {"t1": geom}))
    assert got["b"] == T0 + 90  # 1500 m: halfway between 1400 m (T0+60) and 1600 m (T0+120)
    assert got["c"] == T0 + 240  # the way-back stop is found on the way back
    assert got["d"] == T0 + 299  # 3900 m: 1380 of 1400 m along the last leg


def test_start_date_decides_service_date():
    (a, *_) = run(
        [ping(T0 + 6 * 3600, 400, start="20261203"), ping(T0 + 6 * 3600 + 60, 600, start="20261203")]
    )
    assert a.service_date == date(2026, 12, 3)  # 01:00 Dec 4 Ottawa, still the Dec 3 trip


def test_missing_start_date_uses_ottawa_local_date_of_first_ping():
    (a, *_) = run([ping(T0, 400, start=None), ping(T0 + 60, 600, start=None)])
    assert a.service_date == date(2026, 12, 3)


def test_repeated_identical_pings_give_one_arrival():
    p1, p2 = ping(T0, 400), ping(T0 + 60, 600)
    assert len(run([p1, p1, p1, p2, p2])) == 1


def test_trips_are_kept_apart_and_unknown_trips_have_no_arrivals():
    pings = [
        ping(T0, 400),
        ping(T0 + 60, 600),
        ping(T0, 400, trip="t2", vehicle="v2"),
        ping(T0 + 60, 600, trip="t2", vehicle="v2"),
        ping(T0, 400, trip="t3", vehicle="v3"),
        ping(T0 + 60, 600, trip="t3", vehicle="v3"),
    ]
    arrivals = infer_arrivals(pings, {"t1": STRAIGHT, "t2": STRAIGHT})
    assert sorted(a.trip_id for a in arrivals) == ["t1", "t2"]


def test_stop_projection_follows_stop_order_on_a_loop():
    from transit.geometry import project_stops

    shape = line_shape((0, 0), (2000, 0), (2000, 20), (0, 20))
    # stop x sits on the way out; stop y is on the way back, level with x
    stops = [("x", *at(1000, 0)), ("y", *at(1000, 20)), ("z", *at(100, 20))]
    dists = project_stops(shape, stops)
    assert [round(d) for d in dists] == [1000, 3020, 3920]


def test_first_ping_at_a_loop_terminal_starts_on_the_first_leg():
    # A loop that ends where it starts: the first ping, at the terminal, is 2 m from the last leg
    # and 3 m from the first. It must start the trip, not end it.
    loop = geometry(
        line_shape((0, 0), (1000, 0), (1000, 40), (0, 40), (0, 0)),
        [(1, "a", 0.0), (2, "b", 500.0), (3, "c", 900.0)],
    )
    pings = [ping(T0, 2, 3), ping(T0 + 60, 400), ping(T0 + 120, 800), ping(T0 + 180, 1000)]
    assert times(run(pings, loop)) == {"b": T0 + 75, "c": T0 + 150}


# A 10 km road with nine stops, 1 km apart. A bus at 10 m/s reaches them at 100, 200, ... 900 s.
LONG = geometry(line_shape((0, 0), (10000, 0)), [(i, f"s{i}", i * 1000.0) for i in range(1, 10)])
ON_SCHEDULE = {f"s{i}": T0 + i * 100 for i in range(1, 10)}


def drive(vehicle, start_s, seconds, from_m=0, **kwargs):
    """One ping a minute from a bus moving at 10 m/s."""
    return [
        ping(T0 + start_s + s, from_m + 10 * s, vehicle=vehicle, **kwargs) for s in range(0, seconds + 1, 60)
    ]


def earliest(arrivals):
    """The daily job's rule: one arrival per stop, the earliest."""
    return {s: min(a.arrived_at for a in arrivals if a.stop_id == s) for s in {a.stop_id for a in arrivals}}


def test_second_bus_parked_at_the_start_does_not_erase_the_trip():
    parked = [ping(T0 + s, 0, vehicle="v2") for s in range(0, 961, 60)]
    assert earliest(run(drive("v1", 0, 960) + parked, LONG)) == ON_SCHEDULE


def test_second_bus_trailing_behind_does_not_delay_the_first():
    arrivals = run(drive("v1", 0, 960) + drive("v2", 330, 960), LONG)
    assert earliest(arrivals) == ON_SCHEDULE
    assert [a.arrived_at for a in arrivals if a.stop_id == "s9"] == [T0 + 900, T0 + 1230]


def test_replacement_bus_does_not_invent_arrivals_between_the_two_buses():
    # v1 stops reporting at 3600 m; v2 takes over a minute later at 5400 m. Nobody saw s4 or s5.
    pings = drive("v1", 0, 360) + drive("v2", 420, 420, from_m=5400)
    assert earliest(run(pings, LONG)) == {
        "s1": T0 + 100,
        "s2": T0 + 200,
        "s3": T0 + 300,
        "s6": T0 + 480,
        "s7": T0 + 580,
        "s8": T0 + 680,
        "s9": T0 + 780,
    }


def test_pings_without_a_vehicle_id_still_make_one_track():
    assert times(run(drive("", 0, 960), LONG)) == ON_SCHEDULE


def test_pings_missing_the_vehicle_id_join_the_trips_only_bus():
    # Every other ping lost its id: alone, each half would interpolate over two-minute legs.
    pings = [
        ping(T0, 100),
        ping(T0 + 60, 400, vehicle=""),
        ping(T0 + 120, 1000),
        ping(T0 + 180, 2000, vehicle=""),
        ping(T0 + 240, 3000),
    ]
    arrivals = run(pings)
    assert len(arrivals) == 3
    assert times(arrivals) == {"b": T0 + 70, "c": T0 + 150, "d": T0 + 234}


def test_pings_missing_the_vehicle_id_are_kept_apart_when_the_trip_has_two_buses():
    parked = [ping(T0 + s, 0, vehicle="") for s in range(0, 961, 60)]
    pings = drive("v1", 0, 960) + drive("v2", 330, 960) + parked
    assert earliest(run(pings, LONG)) == ON_SCHEDULE


def test_missing_start_date_is_dated_by_the_trips_first_ping_even_for_a_later_bus():
    late = 5 * 3600 - 300  # 23:55 Ottawa on Dec 3; the second bus starts after midnight
    pings = drive("v1", late, 240, start=None) + drive("v2", late + 600, 240, start=None)
    assert {a.service_date for a in run(pings, LONG)} == {date(2026, 12, 3)}


# A real route line has a point every few metres, so a bus is close to many of its segments at once.
DENSE = geometry(
    line_shape(*[(m, 0) for m in range(0, 2001, 10)]),
    [(1, "a", 0.0), (2, "b", 1000.0), (3, "end", 2000.0)],
)


def test_position_is_not_pulled_back_along_a_dense_shape():
    pings = [ping(T0, 700), ping(T0 + 60, 1300)]
    assert times(run(pings, DENSE)) == {"b": T0 + 30}


def test_last_stop_is_timed_when_the_bus_parks_there():
    parked = [ping(T0 + s, 2000) for s in (60, 120, 180)]
    assert times(run([ping(T0, 1400), *parked], DENSE)) == {"end": T0 + 60}


def test_bus_waiting_at_a_stop_arrives_when_it_pulls_in_not_when_it_leaves():
    # The feed reports a stopped bus at its stop, but coordinates are rounded: here 0.5 m short.
    waiting = [ping(T0 + s, 999.5) for s in (60, 120, 180, 240, 300)]
    pings = [ping(T0, 500), *waiting, ping(T0 + 360, 1500)]
    assert times(run(pings, DENSE)) == {"b": T0 + 60}


def test_dense_loop_still_prefers_the_way_out():
    # Out and back on the same road, 20 m apart, with a point every 10 m on both legs.
    out = [(m, 0) for m in range(0, 1001, 10)]
    back = [(m, 20) for m in range(1000, -1, -10)]
    loop = geometry(line_shape(*out, *back), [(1, "a", 0.0), (2, "b", 900.0), (3, "c", 1120.0)])
    pings = [ping(T0, 700), ping(T0 + 60, 880, 18), ping(T0 + 120, 940)]
    assert times(run(pings, loop)) == {"b": T0 + 80}
