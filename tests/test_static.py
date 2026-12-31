import io
import zipfile
from datetime import date

import pytest

from tests.test_arrivals import at
from transit.static import check_calendar, covers, load_trip_geometries, reissued_trips, scheduled_trips


def zip_of(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def rows(points):
    return "".join(f"{lat},{lon}\n" for lat, lon in points)


def gtfs():
    shape = "".join(
        f"s1,{lat},{lon},{seq}\n"
        for seq, (lat, lon) in zip((20, 10, 30), (at(1000), at(0), at(2000)))  # file order is not shape order
    )
    other = "s2,45.0,-75.0,1\ns2,45.1,-75.0,2\n"
    stops = "".join(
        f"{sid},{lat},{lon}\n" for sid, (lat, lon) in (("a", at(0)), ("b", at(500)), ("c", at(1500)))
    )
    return zip_of(
        {
            "trips.txt": "route_id,service_id,trip_id,shape_id\n95,wk,t1,s1\n95,wk,t2,s1\n95,wk,t9,s2\n95,wk,t3,\n",
            "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence,shape_dist_traveled\n"
            + shape
            + other,
            "stops.txt": "stop_id,stop_lat,stop_lon\n" + stops,
            # shape_dist_traveled is deliberately wrong: we must not use it
            "stop_times.txt": "trip_id,stop_id,stop_sequence,shape_dist_traveled\n"
            "t1,c,3,0\nt1,a,1,0\nt1,b,2,0\nt2,a,1,0\nt2,c,2,0\nt9,a,1,0\nt3,a,1,0\n",
        }
    )


def test_loads_only_the_requested_trips_with_stops_projected_onto_the_shape():
    got = load_trip_geometries(gtfs(), {"t1", "t2", "t3", "missing"})
    assert set(got) == {"t1", "t2"}  # t3 has no shape, "missing" is not in the schedule
    assert round(got["t1"].shape.length_m) == 2000
    assert [(s, i, round(d)) for s, i, d in got["t1"].stops] == [(1, "a", 0), (2, "b", 500), (3, "c", 1500)]
    assert [(s, i, round(d)) for s, i, d in got["t2"].stops] == [(1, "a", 0), (2, "c", 1500)]


def test_trips_sharing_a_pattern_share_the_projection():
    got = load_trip_geometries(gtfs(), {"t1", "t2"})
    assert got["t1"].shape is got["t2"].shape


def test_covers_matches_dbts_calendar_rule():
    calendar = {"calendar.txt": "service_id,start_date,end_date\nwk,20261101,20261203\n"}
    # exception_type 1 adds service on a date, 2 removes it.
    dates = {"calendar_dates.txt": "service_id,date,exception_type\nwk,20261210,1\nwk,20261211,2\n"}
    both = zip_of({**calendar, **dates})
    days = (date(2026, 10, 31), date(2026, 11, 1), date(2026, 12, 3), date(2026, 12, 10), date(2026, 12, 11))
    assert [covers(both, d) for d in days] == [False, True, True, True, False]
    assert covers(zip_of(calendar), date(2026, 12, 3))
    assert covers(zip_of(dates), date(2026, 12, 10))  # GTFS allows either file alone
    assert not covers(zip_of({}), date(2026, 12, 3))


THURSDAY = date(2026, 12, 24)


def timetable(trips, *, service="wk", days="20261201,20261231", extra=""):
    """trips: {id: (route, block, [time per stop])}, all on one service. Stops are a, b, c, ..."""
    stop_times = "".join(
        f"{trip},{'abcdef'[n]},{n + 1},{t},{t}\n"
        for trip, (_, _, times) in trips.items()
        for n, t in enumerate(times)
    )
    return zip_of(
        {
            "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            f"start_date,end_date\n{service},1,1,1,1,1,0,0,{days}\n",
            "calendar_dates.txt": "service_id,date,exception_type\n" + extra,
            "routes.txt": "route_id,route_short_name\n63,63\n63-1,63\n12,12\n",
            "trips.txt": "route_id,service_id,trip_id,block_id\n"
            + "".join(f"{route},{service},{trip},{block}\n" for trip, (route, block, _) in trips.items()),
            "stop_times.txt": "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n" + stop_times,
        }
    )


def test_scheduled_trips_follow_the_calendar():
    trips = {"t1": ("63", "A", ["08:00:00", "08:10:00"])}
    assert set(scheduled_trips(timetable(trips), THURSDAY)) == {"t1"}
    assert set(scheduled_trips(timetable(trips), date(2026, 12, 26))) == set()  # a Saturday
    assert set(scheduled_trips(timetable(trips, days="20261201,20261223"), THURSDAY)) == set()
    assert set(scheduled_trips(timetable(trips, extra="wk,20261224,2\n"), THURSDAY)) == set()
    added = timetable(trips, days="20261201,20261223", extra="wk,20261224,1\n")
    assert set(scheduled_trips(added, THURSDAY)) == {"t1"}


MORNING, EVENING = ["08:00:00", "08:10:00", "08:20:00"], ["18:00:00", "18:10:00", "18:20:00"]


def reissued(labels, old, new):
    return reissued_trips(
        labels, scheduled_trips(timetable(old), THURSDAY), scheduled_trips(timetable(new), THURSDAY)
    )


def test_an_old_id_becomes_the_same_trips_new_id():
    label = ("old", "63", "08:00:00")
    old, new = {"old": ("63", "A", MORNING)}, {"new": ("63", "A", MORNING)}
    assert reissued([label], old, new) == {label: "new"}
    # The feed and the schedule may use different route_ids of one route.
    assert reissued([label], {"old": ("63-1", "A", MORNING)}, new) == {label: "new"}


def test_an_id_now_used_for_another_trip_is_told_apart_by_route_and_start_time():
    old = {"x": ("63", "A", MORNING)}
    new = {"new": ("63", "A", MORNING), "x": ("63", "B", EVENING)}
    before, today = ("x", "63", "08:00:00"), ("x", "63", "18:00:00")
    assert reissued([before, today], old, new) == {before: "new"}


def test_an_old_trip_that_was_dropped_does_not_vouch_for_the_trip_that_got_its_id():
    old, new = {"x": ("63", "A", MORNING)}, {"x": ("12", "B", EVENING)}
    label = ("x", "63", "08:00:00")
    assert reissued([label], old, new) == {label: "x (previous schedule)"}


def test_only_an_exact_copy_of_the_trip_counts():
    label = ("old", "63", "08:00:00")
    old = {"old": ("63", "A", MORNING)}
    for why, trip in {
        "other route": ("12", "A", MORNING),
        "other block": ("63", "B", MORNING),
        "one stop a minute later": ("63", "A", ["08:00:00", "08:11:00", "08:20:00"]),
        "one stop fewer": ("63", "A", MORNING[:2]),
    }.items():
        assert reissued([label], old, {"new": trip}) == {}, why
    # Two identical trips today: no telling which one it was.
    assert reissued([label], old, {"new": old["old"], "twin": old["old"]}) == {}


def test_a_label_that_does_not_fit_the_old_trip_is_left_alone():
    old, new = {"old": ("63", "A", MORNING)}, {"new": ("63", "A", MORNING)}
    for label in [
        ("old", "12", "08:00:00"),
        ("old", "63", "09:00:00"),
        ("old", "63", None),
        ("-5", "63", "08:00:00"),
    ]:
        assert reissued([label], old, new) == {}, label


def test_a_trip_that_kept_its_id_but_moved_is_left_alone():
    old, new = {"x": ("63", "A", MORNING)}, {"x": ("63", "A", ["08:05:00", "08:15:00", "08:25:00"])}
    assert reissued([("x", "63", "08:00:00")], old, new) == {}


def test_times_and_stop_order_are_read_the_way_gtfs_allows():
    # No leading zero, no departure at the first stop, rows out of order, a route without a short name.
    schedule = zip_of(
        {
            "calendar_dates.txt": "service_id,date,exception_type\nwk,20261224,1\n",
            "routes.txt": "route_id,route_long_name\n63,Tunney's\n",
            "trips.txt": "route_id,service_id,trip_id\n63,wk,t1\n",
            "stop_times.txt": "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
            "t1,b,10,8:10:00,8:10:00\nt1,a,9,8:05:00,\n",
        }
    )
    trip = scheduled_trips(schedule, THURSDAY)["t1"]
    assert (trip.route, trip.block, trip.start_time) == ("63", "", "08:05:00")
    assert [stop for stop, _, _ in trip.stops] == ["a", "b"]


def test_an_id_that_kept_its_trip_is_left_alone():
    # Same id, route and start, even if a later stop moved.
    old, new = {"x": ("63", "A", MORNING)}, {"x": ("63", "A", [*MORNING[:2], "08:25:00"])}
    assert reissued([("x", "63", "08:00:00")], old, new) == {}


CALENDAR = "service_id,start_date,end_date\n"
DATES = "service_id,date,exception_type\n"


@pytest.mark.parametrize(
    "files",
    [
        {"calendar.txt": CALENDAR + "wk,2026-12-01,20261231\n"},
        {"calendar.txt": CALENDAR + "ok,20261201,20261231\nwk,20261201,20261232\n"},
        {"calendar.txt": CALENDAR + "wk,20261201,\n"},
        {"calendar.txt": CALENDAR + "wk\n"},
        {"calendar.txt": "service_id,start_date\nwk,20261201\n"},
        {"calendar_dates.txt": DATES + "wk,2026121,1\n"},
        {"calendar.txt": CALENDAR + "wk,20261201,20261231\n", "calendar_dates.txt": DATES + "wk,Dec 25,1\n"},
        {"calendar.txt": CALENDAR + "wk," + "9" * 200_000 + ",20261231\n"},
    ],
    ids=["dashes", "no such day", "blank", "short row", "no column", "7 digits", "second file", "huge field"],
)
def test_a_malformed_calendar_date_is_an_error(files):
    with pytest.raises(ValueError, match="calendar"):
        check_calendar(zip_of(files))


def test_good_calendars_pass():
    check_calendar(zip_of({"calendar.txt": "\ufeff" + CALENDAR + "wk,20261201,20261231\n"}))
    check_calendar(zip_of({"calendar.txt": CALENDAR, "calendar_dates.txt": DATES + "wk,20261225,2\n"}))
    check_calendar(zip_of({}))
