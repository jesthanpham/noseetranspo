"""What the models say about small, hand-written days."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from tests.dbt.harness import MODELS, Warehouse, ottawa, sqlglot, translate

YEAR = (date(2026, 1, 1), date(2026, 12, 31))
WEEKDAYS, SUNDAYS, DAILY = "1111100", "0000001", "1111111"
TIMES = ["08:00:00", "08:10:00", "08:20:00"]
TUESDAY = date(2026, 12, 8)


def one_day(day, **trips) -> Warehouse:
    """A warehouse whose only service day is `day`, with daily trips {id: arrival times}."""
    wh = Warehouse(today=day + timedelta(days=1))
    wh.add_schedule(
        "20260101", services={"ALL": (DAILY, *YEAR)}, trips={t: ("ALL", times) for t, times in trips.items()}
    )
    return wh


@pytest.mark.parametrize("model", MODELS)
def test_every_model_builds(model):
    wh = one_day(TUESDAY, t1=TIMES)
    wh.collect(TUESDAY)
    wh.see(TUESDAY, "t1", {2: ottawa(TUESDAY, "08:12")})
    if model == "pipeline_cost":  # reads BigQuery's job history, so it is only translated
        assert translate(wh.render(MODELS[model]), wh.today)
    else:
        wh.rows(model)


def test_array_agg_limit_is_only_dropped_when_it_changes_nothing():
    sql = "select array_agg(v order by d desc limit {})[offset({})] from t"
    assert "LIMIT" not in translate(sql.format(1, 0), TUESDAY)
    for limit, offset in [(2, 0), (1, 1)]:
        with pytest.raises(sqlglot.UnsupportedError):
            translate(sql.format(limit, offset), TUESDAY)


def test_ghost_and_cancelled_trips():
    wh = one_day(
        TUESDAY, on_time=TIMES, untimed=TIMES, cancelled=TIMES, cancelled_but_seen=TIMES, ghost=TIMES
    )
    wh.collect(TUESDAY)
    wh.see(TUESDAY, "on_time", {2: ottawa(TUESDAY, "08:10")})
    wh.see(TUESDAY, "untimed")  # pings but no arrival: not a ghost
    wh.see(TUESDAY, "cancelled_but_seen")
    wh.see(TUESDAY, "not_in_schedule")
    wh.status(TUESDAY, "cancelled", canceled=True)
    wh.status(TUESDAY, "cancelled_but_seen", canceled=True)
    wh.status(TUESDAY, "ghost", canceled=False)
    assert wh.rows("ghost_trips_daily") == [
        {
            "service_date": TUESDAY,
            "scheduled_trips": 5,
            "canceled_trips": 2,
            "ghost_trips": 1,
            "unknown_trips": 0,
            "canceled_pct": pytest.approx(0.4),
            "ghost_pct": pytest.approx(0.2),
        }
    ]


def test_a_trip_hidden_by_a_collector_gap_is_unknown_not_a_ghost():
    # Blind from 11:59 (the last good poll) to 12:50. A trip needs 20 watched minutes to be judged.
    wh = one_day(
        TUESDAY,
        before=["11:00:00", "11:40:00"],  # doesn't touch the gap
        inside=["12:05:00", "12:40:00"],
        watched_19=["11:40:00", "12:30:00"],
        watched_20=["11:39:00", "12:30:00"],
        short_after=["12:55:00", "13:00:00"],  # a short trip outside the gap is judged as usual
        seen=["12:05:00", "12:40:00"],  # ran late and was seen after the gap
        cancelled=["12:05:00", "12:40:00"],
    )
    wh.collect(TUESDAY, missed=[("12:00", 50)])
    wh.see(TUESDAY, "seen")
    wh.status(TUESDAY, "cancelled", canceled=True)
    (day,) = wh.rows("ghost_trips_daily")
    assert (day["scheduled_trips"], day["canceled_trips"]) == (7, 1)
    assert day["unknown_trips"] == 2  # inside, watched_19
    assert day["ghost_trips"] == 3  # before, watched_20, short_after


def test_gaps_during_one_trip_add_up():
    wh = one_day(TUESDAY, t=["12:00:00", "12:40:00"])
    wh.collect(TUESDAY, missed=[("12:05", 10), ("12:25", 10)])  # 11 blind minutes each: 18 watched
    (day,) = wh.rows("ghost_trips_daily")
    assert (day["ghost_trips"], day["unknown_trips"]) == (0, 1)


def test_a_gap_after_midnight_hides_the_night_before():
    wh = one_day(TUESDAY, night=["24:50:00", "25:10:00"])
    wh.today = TUESDAY + timedelta(days=2)
    wh.collect(TUESDAY)
    wh.collect(TUESDAY + timedelta(days=1), missed=[("00:40", 40)])
    day = wh.by_day("ghost_trips_daily")[TUESDAY]
    assert (day["ghost_trips"], day["unknown_trips"]) == (0, 1)


def test_trains_are_not_ghosts():
    # The vehicle feed only carries buses, so a train trip never has a ping. It must not count
    # as scheduled or as a ghost, or every train would look like a no-show.
    wh = Warehouse(today=TUESDAY + timedelta(days=1))
    wh.add_schedule(
        "20260101",
        services={"ALL": (DAILY, *YEAR)},
        trips={t: ("ALL", TIMES) for t in ("bus_seen", "bus_ghost", "train_a", "train_b")},
        rail=("train_a", "train_b"),
    )
    wh.collect(TUESDAY)
    wh.see(TUESDAY, "bus_seen", {2: ottawa(TUESDAY, "08:10")})
    assert wh.rows("ghost_trips_daily") == [
        {
            "service_date": TUESDAY,
            "scheduled_trips": 2,
            "canceled_trips": 0,
            "ghost_trips": 1,
            "unknown_trips": 0,
            "canceled_pct": pytest.approx(0.0),
            "ghost_pct": pytest.approx(0.5),
        }
    ]


def test_lateness_and_on_time_window():
    wh = one_day(TUESDAY, t1=["08:00:00"] + ["08:10:00"] * 5)
    wh.collect(TUESDAY)
    late = {1: 0, 2: -61, 3: -60, 4: 300, 5: 301}  # stop 1 is the origin and is not measured
    wh.see(TUESDAY, "t1", {n: ottawa(TUESDAY, "08:10") + timedelta(seconds=s) for n, s in late.items()})
    rows = sorted(wh.rows("int_stop_lateness"), key=lambda r: r["stop_sequence"])
    assert [(r["stop_sequence"], r["lateness_s"], r["on_time"]) for r in rows] == [
        (2, -61, False),
        (3, -60, True),
        (4, 300, True),
        (5, 301, False),
    ]
    (day,) = wh.rows("network_daily")
    # Early arrivals count as 0 minutes late.
    assert day["avg_min_late"] == pytest.approx((0 + 0 + 300 + 301) / 60 / 4)
    assert day["pct_on_time"] == 0.5


def test_last_stop_is_timed_but_not_scored():
    # The feed often drops a bus just before its last stop, mostly late ones, so the last stops
    # that do get a time lean early. Leaving them out must not look like a schedule mismatch either.
    wh = one_day(TUESDAY, t1=TIMES)
    wh.collect(TUESDAY)
    wh.see(TUESDAY, "t1", {2: ottawa(TUESDAY, "08:12"), 3: ottawa(TUESDAY, "08:15")})
    assert [r["stop_sequence"] for r in wh.rows("int_stop_lateness")] == [2]
    (day,) = wh.rows("network_daily")
    assert (day["arrivals"], day["schedule_match_rate"]) == (1, 1.0)


def test_calendar_exceptions():
    # Christmas Day 2026 is a Friday that runs the Sunday schedule.
    christmas = date(2026, 12, 25)
    wh = Warehouse(today=date(2026, 12, 28))
    wh.add_schedule(
        "20261201",
        services={"WK": (WEEKDAYS, *YEAR), "SUN": (SUNDAYS, *YEAR)},
        exceptions=[("WK", christmas, 2), ("SUN", christmas, 1)],
        trips={"weekday": ("WK", TIMES), "sunday": ("SUN", TIMES)},
    )
    wh.collect(date(2026, 12, 24))
    assert sorted((r["service_date"], r["trip_id"]) for r in wh.rows("int_scheduled_trips")) == [
        (date(2026, 12, 24), "weekday"),
        (christmas, "sunday"),
        # Saturday the 26th: neither service runs
        (date(2026, 12, 27), "sunday"),
    ]


def test_schedule_changeover():
    # The winter schedule is published on the 10th but starts on the 14th.
    wh = Warehouse(today=date(2026, 12, 16))
    old = (DAILY, date(2026, 12, 1), date(2026, 12, 13))
    new = (DAILY, date(2026, 12, 14), date(2026, 12, 31))
    wh.add_schedule("20261205", services={"A": old}, trips={"old": ("A", TIMES)})
    wh.add_schedule("20261210", services={"A": new}, trips={"new": ("A", TIMES)})
    wh.collect(date(2026, 12, 4))
    versions = {d.day: r["feed_version"] for d, r in wh.by_day("int_static_version").items()}
    assert versions == dict.fromkeys(range(4, 14), "20261205") | dict.fromkeys((14, 15), "20261210")
    trips = {r["service_date"].day: r["trip_id"] for r in wh.rows("int_scheduled_trips")}
    assert trips == dict.fromkeys(range(4, 14), "old") | dict.fromkeys((14, 15), "new")


def test_newest_covering_schedule_wins_and_uncovered_days_fall_back():
    wh = Warehouse(today=date(2026, 12, 13))
    for version in ("20261201T09", "20261209T09", "20261209T15"):  # two versions on the 9th
        service = (DAILY, date(2026, 12, 1), date(2026, 12, 11))
        wh.add_schedule(version, services={"A": service}, trips={"t1": ("A", TIMES)})
    wh.collect(date(2026, 12, 8))
    versions = {d.day: r["feed_version"] for d, r in wh.by_day("int_static_version").items()}
    late = "20261209T15"
    assert versions == {8: "20261201T09", 9: late, 10: late, 11: late, 12: late}  # nothing covers the 12th


@pytest.mark.parametrize(
    "gap, missed, rush_hour_gap, complete",
    [
        (("07:30", 10), 10, False, True),
        (("07:30", 11), 11, True, False),
        (("06:50", 11), 11, True, False),  # the next poll is at 07:01, inside rush hour
        (("15:30", 11), 11, True, False),
        (("11:00", 11), 11, False, True),
        (("11:00", 30), 30, False, True),
        (("11:00", 31), 31, False, False),
        (("23:29", 31), 31, False, False),  # the collector died before midnight
    ],
)
@pytest.mark.parametrize("kind", ["missed", "stale"])
def test_collection_gaps(gap, missed, rush_hour_gap, complete, kind):
    wh = one_day(TUESDAY, t1=TIMES)
    wh.collect(TUESDAY, **{kind: [gap]})
    (day,) = wh.rows("int_day_completeness")
    assert (day["missed_minutes"], day["rush_hour_gap"], day["complete"]) == (missed, rush_hour_gap, complete)
    assert (day["polls"], day["expected_polls"]) == (1440 - missed, 1440)


@pytest.mark.parametrize("clock, days", [("00:05", 1), ("05:59", 1), ("06:00", 2), ("23:59", 2)])
def test_yesterday_is_not_counted_until_it_can_be_loaded(clock, days):
    # Yesterday is loaded after 6 a.m., when its late-night trips are over. A run before that must
    # not count it as a day of missed polls. From 6 a.m. on, a day with no polls is a real outage.
    wh = one_day(TUESDAY, t1=TIMES)
    wh.collect(TUESDAY)
    wh.today, wh.clock = TUESDAY + timedelta(days=2), time.fromisoformat(clock)
    assert [r["polls"] for r in wh.rows("collector_health")] == [1440, 0][:days]


DST_DAYS = [
    # 08:10 Ottawa time is 12:10 UTC in summer time and 13:10 UTC in winter time.
    pytest.param(date(2026, 3, 8), 23, datetime(2026, 3, 8, 12, 10, tzinfo=UTC), id="spring-23h"),
    pytest.param(date(2026, 11, 1), 25, datetime(2026, 11, 1, 13, 10, tzinfo=UTC), id="autumn-25h"),
]


@pytest.mark.parametrize("day, hours, at_0810", DST_DAYS)
def test_dst_days(day, hours, at_0810):
    wh = one_day(day, t1=TIMES)
    wh.collect(day)
    wh.see(day, "t1", {2: at_0810 + timedelta(minutes=2)})
    (health,) = wh.rows("collector_health")
    assert (health["polls"], health["expected_polls"]) == (hours * 60, hours * 60)
    assert (health["missed_minutes"], health["complete"], health["uptime_pct"]) == (0, True, 1.0)
    (arrival,) = wh.rows("int_stop_lateness")
    assert arrival["scheduled_at"] == at_0810
    assert (arrival["lateness_s"], arrival["scheduled_hour"]) == (120, 8)


@pytest.mark.parametrize("day, hours, at_0810", DST_DAYS)
def test_rush_hour_on_dst_days_is_local_time(day, hours, at_0810):
    wh = one_day(day, t1=TIMES)
    wh.collect(day, missed=[("08:45", 11)])
    (health,) = wh.rows("int_day_completeness")
    assert (health["missed_minutes"], health["rush_hour_gap"]) == (11, True)


@pytest.mark.parametrize(
    "day, at_2510",
    [
        pytest.param(TUESDAY, datetime(2026, 12, 9, 6, 10, tzinfo=UTC), id="ordinary"),
        # The clocks go back an hour after this arrival, and forward an hour after the next one.
        pytest.param(date(2026, 10, 31), datetime(2026, 11, 1, 5, 10, tzinfo=UTC), id="night-before-autumn"),
        pytest.param(date(2026, 3, 7), datetime(2026, 3, 8, 6, 10, tzinfo=UTC), id="night-before-spring"),
    ],
)
def test_trip_past_midnight_belongs_to_the_day_it_started(day, at_2510):
    wh = one_day(day, night=["24:50:00", "25:10:00", "25:20:00"])
    wh.today = day + timedelta(days=2)
    wh.collect(day)
    wh.collect(day + timedelta(days=1))
    wh.see(day, "night", {2: at_2510 + timedelta(minutes=4)})
    (arrival,) = wh.rows("int_stop_lateness")
    assert (arrival["service_date"], arrival["scheduled_at"]) == (day, at_2510)
    assert (arrival["lateness_s"], arrival["scheduled_hour"]) == (240, 1)
    ghosts = {d: r["ghost_trips"] for d, r in wh.by_day("ghost_trips_daily").items()}
    assert ghosts == {day: 0, day + timedelta(days=1): 1}  # the next night's trip is a separate one
