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
        TUESDAY,
        on_time=TIMES,
        untimed=TIMES,
        cancelled=TIMES,
        cancelled_but_ran=TIMES,
        cancelled_after_signing_on=TIMES,
        ghost=TIMES,
    )
    wh.collect(TUESDAY)
    wh.see(TUESDAY, "on_time", {2: ottawa(TUESDAY, "08:10")})
    wh.see(TUESDAY, "untimed")  # pings but no arrival: not a ghost
    wh.see(TUESDAY, "cancelled_but_ran", {2: ottawa(TUESDAY, "08:12"), 3: ottawa(TUESDAY, "08:22")})
    # cancelled, then a bus was found for it
    wh.see(TUESDAY, "cancelled_after_signing_on", {1: ottawa(TUESDAY, "08:01")})
    wh.see(TUESDAY, "not_in_schedule")
    wh.status(TUESDAY, "cancelled", canceled=True)
    wh.status(TUESDAY, "cancelled_but_ran", canceled=True)
    wh.status(TUESDAY, "cancelled_after_signing_on", canceled=True)
    wh.status(TUESDAY, "ghost", canceled=False)
    assert wh.rows("ghost_trips_daily") == [
        {
            "service_date": TUESDAY,
            "scheduled_trips": 6,
            "canceled_trips": 2,
            "ghost_trips": 1,
            "unknown_trips": 0,
            "canceled_pct": pytest.approx(2 / 6),
            "ghost_pct": pytest.approx(1 / 6),
        }
    ]


class TestTripsRunUnderAnotherLabel:
    """A bus can drive a trip while the feed has it signed on to something else."""

    def warehouse(self, *, block="A") -> Warehouse:
        wh = Warehouse(today=TUESDAY + timedelta(days=1))
        wh.add_schedule(
            "20260101",
            services={"ALL": (DAILY, *YEAR)},
            trips={
                "first": ("ALL", ["08:00:00", "08:10:00", "08:20:00"]),
                "second": ("ALL", ["08:40:00", "08:50:00", "09:00:00"]),
            },
            blocks={"first": "A", "second": block},
        )
        wh.collect(TUESDAY)
        wh.see(TUESDAY, "first")
        wh.drive(TUESDAY, "bus1", "first", "08:00", 20, (1, 3))
        return wh

    def missing(self, wh):
        (day,) = wh.rows("ghost_trips_daily")
        return day["ghost_trips"], day["canceled_trips"]

    def test_nothing_else_seen_is_a_ghost(self):
        assert self.missing(self.warehouse()) == (1, 0)

    @pytest.mark.parametrize("label", ["first", "-12345"])
    def test_the_same_bus_driving_the_next_trip_ran_it(self, label):
        wh = self.warehouse()
        wh.drive(TUESDAY, "bus1", label, "08:45", 20, (1, 3))
        assert self.missing(wh) == (0, 0)
        assert wh.rows("int_trips_mislabelled") == [
            {"service_date": TUESDAY, "trip_id": "second", "vehicle_id": "bus1"}
        ]

    def test_a_cancelled_trip_that_ran_that_way_is_not_cancelled(self):
        wh = self.warehouse()
        wh.status(TUESDAY, "second", canceled=True)
        wh.drive(TUESDAY, "bus1", "first", "08:40", 20, (1, 3))
        assert self.missing(wh) == (0, 0)

    @pytest.mark.parametrize(
        "why, start, minutes, stops",
        [
            ("other way", "08:40", 20, (3, 1)),
            ("parked at the first stop", "08:40", 20, (1, 1)),
            ("turned back early", "08:40", 20, (1, 2)),
            ("hours later", "11:00", 20, (1, 3)),
        ],
    )
    def test_not_this_trip(self, why, start, minutes, stops):
        wh = self.warehouse()
        wh.drive(TUESDAY, "bus1", "first", start, minutes, stops)
        assert self.missing(wh) == (1, 0), why

    def test_a_late_bus_still_on_its_own_trip_does_not_vouch_for_the_next(self):
        # Another trip on the same block and road, whose label explains the positions.
        wh = self.warehouse()
        wh.raw["static_trips"].append(wh.raw["static_trips"][0] | {"trip_id": "third"})
        for s in [s for s in wh.raw["static_stop_times"] if s["trip_id"] == "second"]:
            wh.raw["static_stop_times"].append(s | {"trip_id": "third"})
        wh.see(TUESDAY, "third")
        wh.drive(TUESDAY, "bus2", "third", "08:40", 20, (1, 3))
        assert self.missing(wh) == (1, 0)

    def test_a_very_late_bus_does_not_also_run_the_next_trip(self):
        # One run, 35 minutes late, on a block where both trips go the same way.
        wh = self.warehouse()
        wh.raw["positions"].clear()
        wh.drive(TUESDAY, "bus1", "first", "08:35", 20, (1, 3))
        for n, at in {1: "08:35", 2: "08:45", 3: "08:55"}.items():
            wh.raw["arrivals"].append(
                {"service_date": TUESDAY, "trip_id": "first", "route_id": "10-1", "stop_id": f"s{n}"}
                | {"stop_sequence": n, "arrived_at": ottawa(TUESDAY, at), "method": "interpolated"}
            )
        assert self.missing(wh) == (1, 0)

    def test_one_drive_only_counts_for_the_trip_it_fits_best(self):
        wh = self.warehouse()
        wh.raw["positions"].clear()
        wh.raw["trips_seen"].clear()
        wh.see(TUESDAY, "elsewhere")
        wh.drive(TUESDAY, "bus1", "first", "07:55", 1, (0, 0))  # puts the bus on block A
        wh.drive(TUESDAY, "bus1", "-5", "08:38", 20, (1, 3))
        assert [r["trip_id"] for r in wh.rows("int_trips_mislabelled")] == ["second"]
        assert self.missing(wh) == (1, 0)

    def test_a_cancelled_trip_that_started_under_its_own_label_ran(self):
        wh = self.warehouse()
        wh.status(TUESDAY, "second", canceled=True)
        wh.see(TUESDAY, "second")
        wh.raw["trips_seen"][-1]["pings"] = 2
        wh.drive(TUESDAY, "bus1", "second", "08:40", 1, (1, 1.1))
        wh.drive(TUESDAY, "bus1", "first", "08:42", 18, (1.2, 3))
        assert self.missing(wh) == (0, 0)

    def test_a_bus_from_another_block_does_not_count(self):
        wh = self.warehouse(block="B")
        wh.drive(TUESDAY, "bus1", "first", "08:40", 20, (1, 3))
        assert self.missing(wh) == (1, 0)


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
    # A cancelled trip often runs after all, so a notice alone can't settle a trip we couldn't watch.
    assert (day["scheduled_trips"], day["canceled_trips"]) == (7, 0)
    assert day["unknown_trips"] == 3  # inside, watched_19, cancelled
    assert day["ghost_trips"] == 3  # before, watched_20, short_after


@pytest.mark.parametrize(
    "why, timed, canceled",
    [
        ("timed at half of the stops we could watch", [1, 2], 0),
        ("timed at fewer: signed on, then never ran", [1], 1),
        ("never seen while we were watching", [], 1),
    ],
)
def test_a_cancelled_trip_partly_hidden_by_a_gap_is_judged_on_the_part_we_watched(why, timed, canceled):
    # 7 stops over an hour. Blind from 12:29 to 13:00, so 29 of its 60 minutes were watched.
    times = [f"12:{m}0:00" for m in range(6)] + ["13:00:00"]
    wh = one_day(TUESDAY, t=times)
    wh.collect(TUESDAY, missed=[("12:30", 30)])
    if timed:
        wh.see(TUESDAY, "t", {n: ottawa(TUESDAY, f"12:{n - 1}2") for n in timed})
    wh.status(TUESDAY, "t", canceled=True)
    (day,) = wh.rows("ghost_trips_daily")
    assert (day["canceled_trips"], day["ghost_trips"], day["unknown_trips"]) == (canceled, 0, 0), why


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
    polls = [r["polls"] for _, r in sorted(wh.by_day("collector_health").items())]
    assert polls == [1440, 0][:days]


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


def many_trips(day, n=20, times=("08:00:00", "09:00:00")) -> Warehouse:
    return one_day(day, **{f"t{i}": list(times) for i in range(n)})


class TestEmptyVehicleFeed:
    """A feed can answer on time with no buses in it. We saw nothing, so it is a gap."""

    def test_an_empty_feed_by_day_is_a_gap_not_ghosts(self):
        wh = many_trips(TUESDAY)
        wh.collect(TUESDAY, empty=[("08:00", 60)])
        (day,) = wh.rows("int_day_completeness")
        assert (day["polls"], day["missed_minutes"]) == (1380, 60)
        assert (day["rush_hour_gap"], day["complete"]) == (True, False)
        (trips,) = wh.rows("ghost_trips_daily")
        assert (trips["ghost_trips"], trips["unknown_trips"]) == (0, 20)

    @pytest.mark.parametrize("buses, missed", [(4, 60), (5, 0), (20, 0)])  # 20 trips are due: a quarter is 5
    def test_a_nearly_empty_feed_is_a_gap_too(self, buses, missed):
        wh = many_trips(TUESDAY)
        wh.collect(TUESDAY, buses=buses)
        (day,) = wh.rows("int_day_completeness")
        # Blind while the trips run, 08:00 to 09:00 with both ends included.
        assert day["missed_minutes"] == (61 if missed else 0)

    @pytest.mark.parametrize("trips", [0, 4])
    def test_a_quiet_night_is_not_a_gap(self, trips):
        wh = one_day(TUESDAY, morning=TIMES, **{f"n{i}": ["03:00:00", "04:00:00"] for i in range(trips)})
        wh.collect(TUESDAY, empty=[("02:30", 120)])
        (day,) = wh.rows("int_day_completeness")
        assert (day["polls"], day["missed_minutes"], day["complete"]) == (1440, 0, True)

    def test_polls_loaded_before_they_had_a_count_are_not_empty(self):
        wh = many_trips(TUESDAY)
        wh.collect(TUESDAY)
        (day,) = wh.rows("int_day_completeness")
        assert (day["polls"], day["missed_minutes"], day["complete"]) == (1440, 0, True)

    def test_the_models_build_before_raw_polls_has_the_column(self):
        wh = many_trips(TUESDAY)
        wh.collect(TUESDAY)
        wh.con.execute("alter table raw.polls drop column records")
        (day,) = wh.rows("int_day_completeness")
        assert (day["polls"], day["complete"]) == (1440, True)
        assert len(wh.rows("ghost_trips_daily")) == 1


class TestTripUpdateGaps:
    """Cancellation notices come from trip updates. A gap there can only hide a notice."""

    def judge(self, **collect):
        # An unseen trip with a notice, one without, one that ran, one whose notice we could not have missed.
        noon = ["12:00:00", "12:40:00"]
        wh = one_day(TUESDAY, cancelled=noon, no_trace=noon, ran=noon, evening=["19:00:00", "19:40:00"])
        wh.collect(TUESDAY, **collect)
        wh.see(TUESDAY, "ran", {1: ottawa(TUESDAY, "12:00"), 2: ottawa(TUESDAY, "12:40")})
        wh.status(TUESDAY, "cancelled", canceled=True)
        (day,) = wh.rows("ghost_trips_daily")
        return wh, (day["ghost_trips"], day["unknown_trips"], day["canceled_trips"])

    def test_no_gap(self):
        assert self.judge()[1] == (2, 0, 1)

    # A notice is looked for from 30 minutes before the trip to 13 after it: 11:30 to 12:53, 83 minutes.
    # Blind from the last good poll before the gap to the first after it.
    @pytest.mark.parametrize("kind", ["updates_missed", "updates_empty"])
    @pytest.mark.parametrize(
        "why, gap, unknown",
        [
            ("covers all of it", ("11:00", 150), 1),
            ("29 minutes left", ("12:00", 60), 1),
            ("30 minutes left", ("12:01", 60), 0),
            ("too short to hide a notice", ("12:00", 48), 0),
            ("another time of day", ("14:00", 120), 0),
        ],
    )
    def test_only_a_gap_that_could_hide_a_notice_counts(self, kind, why, gap, unknown):
        assert self.judge(**{kind: [gap]})[1] == (2 - unknown, unknown, 1), why

    def test_uptime_and_completeness_do_not_change(self):
        wh, _ = self.judge(updates_missed=[("06:00", 720)])
        (health,) = wh.rows("collector_health")
        assert (health["polls"], health["uptime_pct"], health["missed_minutes"]) == (1440, 1.0, 0)
        assert (health["rush_hour_gap"], health["complete"]) == (False, True)


class TestOutageAfterMidnight:
    """The night's last trips run after midnight, and the first run after them must know if we were watching."""

    WEDNESDAY = TUESDAY + timedelta(days=1)

    def judge(self, *, gap, morning):
        """The Tuesday night trip on the first morning, or a day later when Wednesday is loaded too."""
        wh = one_day(TUESDAY, night=["24:50:00", "25:10:00"])
        wh.collect(TUESDAY, night=gap)
        if morning == "second":
            wh.today = TUESDAY + timedelta(days=2)
            wh.collect(self.WEDNESDAY, missed=gap, updates_missed=gap, night=[])
        return wh

    def counts(self, wh):
        day = wh.by_day("ghost_trips_daily")[TUESDAY]
        return day["ghost_trips"], day["unknown_trips"]

    @pytest.mark.parametrize("morning", ["first", "second"])
    @pytest.mark.parametrize(
        "gap, expected", [([], (1, 0)), ([("00:40", 40)], (0, 1)), ([("04:00", 60)], (1, 0))]
    )
    def test_both_mornings_say_the_same(self, morning, gap, expected):
        assert self.counts(self.judge(gap=gap, morning=morning)) == expected

    def test_a_gap_seen_by_both_days_is_counted_once(self):
        # 40 minutes scheduled, 11 of them hidden. Counted twice it would leave 18, under the 20 needed.
        wh = one_day(TUESDAY, night=["24:50:00", "25:30:00"])
        gap = [("01:00", 10)]
        wh.collect(TUESDAY, night=gap)
        wh.collect(self.WEDNESDAY, missed=gap, updates_missed=gap, night=[])
        wh.today = TUESDAY + timedelta(days=2)
        assert self.counts(wh) == (1, 0)

    def test_the_night_does_not_count_towards_the_day(self):
        wh = self.judge(gap=[("00:10", 300)], morning="first")
        (health,) = wh.rows("collector_health")
        assert (health["polls"], health["expected_polls"], health["uptime_pct"]) == (1440, 1440, 1.0)
        assert (health["missed_minutes"], health["complete"]) == (0, True)

    def test_a_day_loaded_without_its_night_is_not_an_outage(self):
        wh = one_day(TUESDAY, night=["24:50:00", "25:10:00"])
        wh.collect(TUESDAY)
        assert self.counts(wh) == (1, 0)
        assert wh.rows("int_collector_gaps") == []

    def test_a_night_with_no_polls_at_all_is_an_outage(self):
        assert self.counts(self.judge(gap=[("00:00", 360)], morning="first")) == (0, 1)


class TestIncrementalRuns:
    """The big models only rebuild recent days, and only read the schedule files those days use."""

    TODAY = date(2026, 12, 16)

    def warehouse(self) -> Warehouse:
        wh = Warehouse(today=self.TODAY)
        wh.incremental = True
        old = (DAILY, date(2026, 12, 1), date(2026, 12, 14))
        new = (DAILY, date(2026, 12, 15), date(2026, 12, 31))
        wh.add_schedule("20261101", services={"A": (DAILY, *YEAR)}, trips={"unused": ("A", TIMES)})
        wh.add_schedule("20261205", services={"A": old}, trips={"old": ("A", TIMES)})
        wh.add_schedule("20261210", services={"A": new}, trips={"new": ("A", TIMES)})
        for day in range(8, 16):
            wh.collect(date(2026, 12, day))
        return wh

    def test_a_recent_day_keeps_its_rows_from_an_older_schedule(self):
        # Dec 13 and 14 still use the file fetched on the 5th, though a newer one has been out since the 10th.
        rows = self.warehouse().rows("int_scheduled_timepoints")
        trips = {(r["service_date"].day, r["trip_id"]) for r in rows}
        assert trips == {(13, "old"), (14, "old"), (15, "new")}
        assert len(rows) == 9

    @pytest.mark.parametrize("since, first", [("2026-12-09", 9), ("2026-12-15", 13)])
    def test_rebuild_from_can_only_widen_the_window(self, since, first):
        wh = self.warehouse()
        wh.vars = {"rebuild_from": since}
        for model in ("int_scheduled_timepoints", "ghost_trips_daily"):
            assert {r["service_date"].day for r in wh.rows(model)} == set(range(first, 16))

    @pytest.mark.parametrize(
        "model", ["int_scheduled_timepoints", "int_trips_mislabelled", "ghost_trips_daily"]
    )
    def test_the_schedule_is_filtered_by_dates_written_into_the_query(self, model):
        # BigQuery can only skip partitions, and lower its estimate, for dates it reads in the query itself.
        sql = self.warehouse().render(MODELS[model])
        assert "date '2026-12-05', date '2026-12-10'" in sql
        assert "2026-11-01" not in sql

    def test_rows_loaded_before_the_table_was_partitioned_are_still_read(self):
        wh = self.warehouse()
        for row in wh.raw["static_stop_times"]:
            row["fetched_date"] = None
        assert len(wh.rows("int_scheduled_timepoints")) == 9

    def test_the_models_build_before_the_table_is_partitioned(self):
        wh = self.warehouse()
        for table in ("static_stop_times", "static_trips"):
            wh.con.execute(f"alter table raw.{table} drop column fetched_date")
        assert len(wh.rows("int_scheduled_timepoints")) == 9
        assert wh.rows("ghost_trips_daily")


def test_a_malformed_calendar_date_does_not_stop_the_models():
    # The loader rejects these, so this is a backstop for one that got in: only its own service is lost,
    # and the not_null tests on the staging models say so.
    wh = one_day(TUESDAY, t1=TIMES)
    wh.collect(TUESDAY)
    good = wh.raw["static_calendar"][0]
    wh.raw["static_calendar"].append(good | {"service_id": "BAD", "start_date": "2026-01-01"})
    exception = {"feed_version": "20260101", "service_id": "BAD", "date": "Dec 8", "exception_type": "1"}
    wh.raw["static_calendar_dates"].append(exception)
    assert [r["trip_id"] for r in wh.rows("int_scheduled_trips")] == ["t1"]
    assert [r["service_id"] for r in wh.rows("stg_calendar") if r["start_date"] is None] == ["BAD"]
    assert [r["service_date"] for r in wh.rows("stg_calendar_dates")] == [None]
