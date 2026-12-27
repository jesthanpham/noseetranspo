"""When ghost and cancellation shares may be published, and the data tests that guard a day."""

from datetime import date, timedelta

import pytest

from tests.dbt.harness import DATA_TESTS, Warehouse, ottawa

DAY = date(2026, 12, 8)  # a Tuesday
EVERY_DAY = {"ALL": ("1111111", date(2026, 12, 1), date(2026, 12, 31))}


def warehouse(trips=10) -> Warehouse:
    """Ten scheduled trips a day: t0, t1, ... at 08:00, 08:10, 08:20 and 08:30."""
    wh = Warehouse(today=DAY + timedelta(days=1))
    times = ["08:00:00", "08:10:00", "08:20:00", "08:30:00"]
    wh.add_schedule("20261201", services=EVERY_DAY, trips={f"t{i}": ("ALL", times) for i in range(trips)})
    return wh


def run_trips(wh, day, *trips):
    for trip in trips:
        wh.see(day, trip, {2: ottawa(day, "08:12"), 3: ottawa(day, "08:23")})


def known(n):
    return [f"t{i}" for i in range(n)]


def unknown(n):
    return [f"x{i}" for i in range(n)]


def test_trips_missing_from_the_schedule_withhold_ghost_share():
    # Nine of the ten buses seen use trip ids the schedule doesn't have. The arrivals of the one
    # known trip all match, so the arrival match rate alone looks perfect.
    wh = warehouse()
    wh.collect(DAY)
    run_trips(wh, DAY, *known(1), *unknown(9))
    (day,) = wh.rows("network_daily")
    assert (day["scheduled_trips"], day["complete"]) == (10, True)
    (raw,) = wh.rows("ghost_trips_daily")
    assert raw["ghost_trips"] == 9  # the raw count is still there, just not published
    assert day["schedule_match_rate"] == 1.0
    assert day["trip_match_rate"] == pytest.approx(0.1)
    assert day["trip_counts_reliable"] is False
    assert day["ghost_pct"] is None and day["canceled_pct"] is None
    assert day["ghost_trips"] is None and day["canceled_trips"] is None
    assert wh.failures("assert_schedule_match_rate")  # and the warning says why


@pytest.mark.parametrize("matched, reliable", [(8, True), (7, False)])
def test_eighty_percent_of_trips_seen_must_be_scheduled(matched, reliable):
    wh = warehouse()
    wh.collect(DAY)
    run_trips(wh, DAY, *known(matched), *unknown(10 - matched))
    (day,) = wh.rows("network_daily")
    assert day["trip_match_rate"] == pytest.approx(matched / 10)
    assert day["trip_counts_reliable"] is reliable
    assert day["ghost_pct"] == (pytest.approx(0.2) if reliable else None)
    assert day["ghost_trips"] == (2 if reliable else None)
    assert day["canceled_trips"] == (0 if reliable else None)


def test_zero_trips_seen_is_not_reliable():
    wh = warehouse()
    wh.collect(DAY)
    run_trips(wh, DAY, *known(10))
    wh.raw["trips_seen"].clear()
    (day,) = wh.rows("network_daily")
    assert day["trip_match_rate"] is None
    assert day["trip_counts_reliable"] is False
    assert day["ghost_pct"] is None


def test_incomplete_day_still_counts_ghosts_when_the_gap_hid_few_trips():
    # A 50-minute gap at noon can't hide the morning's trips, so a missing one is a real no-show.
    wh = warehouse()
    wh.collect(DAY, missed=[("12:00", 50)])
    run_trips(wh, DAY, *known(9))
    (day,) = wh.rows("network_daily")
    assert (day["complete"], day["trip_counts_reliable"]) == (False, True)
    assert (day["ghost_trips"], day["unknown_trips"], day["canceled_trips"]) == (1, 0, 0)
    assert day["ghost_pct"] == pytest.approx(0.1)


@pytest.mark.parametrize("hidden, reliable", [(1, True), (2, False)])
def test_at_most_ten_percent_of_trips_may_be_hidden(hidden, reliable):
    wh = warehouse()
    wh.collect(DAY, missed=[("07:50", 40)])  # covers every trip
    run_trips(wh, DAY, *known(10 - hidden))
    (day,) = wh.rows("network_daily")
    assert (day["schedule_match_rate"], day["trip_match_rate"]) == (1.0, 1.0)
    assert day["trip_counts_reliable"] is reliable
    assert day["unknown_trips"] == (hidden if reliable else None)
    assert day["ghost_trips"] == (0 if reliable else None)
    assert day["canceled_trips"] == (0 if reliable else None)
    assert day["ghost_pct"] == (0 if reliable else None)


def test_low_arrival_match_rate_withholds_ghost_share():
    # Right trip ids, but stop 3 was renamed in the realtime data: half the arrivals don't match.
    wh = warehouse()
    wh.collect(DAY)
    run_trips(wh, DAY, *known(10))
    for a in wh.raw["arrivals"]:
        if a["stop_sequence"] == 3:
            a["stop_id"] = "renamed"
    (day,) = wh.rows("network_daily")
    assert (day["schedule_match_rate"], day["trip_match_rate"]) == (0.5, 1.0)
    assert day["trip_counts_reliable"] is False


def test_every_data_test_passes_on_healthy_days():
    wh = warehouse()
    for day in (DAY - timedelta(days=1), DAY):
        wh.collect(day)
        run_trips(wh, day, *known(10))
    assert {name: wh.failures(name) for name in DATA_TESTS} == {name: [] for name in DATA_TESTS}


class TestCompleteDaysHaveLateness:
    """dbt/tests/assert_complete_days_have_lateness.sql: it blocks the site, so no false alarms."""

    NAME = "assert_complete_days_have_lateness"
    BEFORE = DAY - timedelta(days=1)

    def good_day_before(self):
        wh = warehouse()
        wh.collect(self.BEFORE)
        run_trips(wh, self.BEFORE, *known(10))
        return wh

    def test_fails_when_no_arrival_matched_the_schedule(self):
        wh = self.good_day_before()
        wh.collect(DAY)
        run_trips(wh, DAY, *unknown(10))
        assert [r["service_date"] for r in wh.failures(self.NAME)] == [DAY]
        # The day is gone from the mart, which is why nothing else notices.
        assert list(wh.by_day("network_daily")) == [self.BEFORE]

    def test_fails_when_there_are_no_arrivals_at_all(self):
        wh = warehouse()
        wh.collect(DAY)
        for trip in known(10):
            wh.see(DAY, trip)
        assert [(r["service_date"], r["trips_seen"]) for r in wh.failures(self.NAME)] == [(DAY, 10)]

    def test_passes_on_an_incomplete_day(self):
        wh = self.good_day_before()
        wh.collect(DAY, missed=[("07:00", 120)])
        run_trips(wh, DAY, *unknown(10))
        assert wh.failures(self.NAME) == []

    def test_passes_on_a_day_with_no_polls(self):
        wh = self.good_day_before()
        assert wh.by_day("int_day_completeness")[DAY]["complete"] is False
        assert wh.failures(self.NAME) == []

    def test_passes_on_a_complete_day_with_no_buses(self):
        wh = self.good_day_before()
        wh.collect(DAY)
        assert wh.by_day("int_day_completeness")[DAY]["complete"] is True
        assert wh.failures(self.NAME) == []

    def test_passes_before_collection_began(self):
        wh = self.good_day_before()
        wh.collect(DAY)
        run_trips(wh, DAY, *known(10))
        run_trips(wh, date(2026, 12, 2), *unknown(10))
        assert wh.failures(self.NAME) == []

    @pytest.mark.parametrize("days_later, blocks", [(7, True), (8, False)])
    def test_stops_blocking_after_a_week(self, days_later, blocks):
        wh = self.good_day_before()
        wh.collect(DAY)
        run_trips(wh, DAY, *unknown(10))
        wh.today = DAY + timedelta(days=days_later)
        assert bool(wh.failures(self.NAME)) is blocks

    def test_passes_on_today_still_in_progress(self):
        wh = self.good_day_before()
        wh.collect(DAY, missed=[("12:00", 720)])
        run_trips(wh, DAY, *unknown(10))
        wh.today = DAY
        assert wh.failures(self.NAME) == []


class TestMissingBusesJump:
    """dbt/tests/assert_no_jump_in_missing_buses.sql"""

    NAME = "assert_no_jump_in_missing_buses"

    def days(self, *no_trace, today_after=1, trips=100) -> Warehouse:
        """`trips` a day, the last day being DAY; no_trace: how many no bus ran on each."""
        wh = warehouse(trips=trips)
        for back, ghosts in enumerate(reversed(no_trace)):
            day = DAY - timedelta(days=back)
            wh.collect(day)
            run_trips(wh, day, *known(trips - ghosts))
        wh.today = DAY + timedelta(days=today_after)
        return wh

    def test_a_jump_is_flagged_with_what_is_usual(self):
        (row,) = self.days(1, 1, 2, 5).failures(self.NAME)
        assert (row["service_date"], row["ghost_trips"]) == (DAY, 5)
        assert (row["ghost_pct"], row["usual_pct"]) == (pytest.approx(0.05), pytest.approx(0.01))

    @pytest.mark.parametrize(
        "why, no_trace",
        [
            ("three times the usual, not more", (2, 2, 2, 6)),
            ("too few days to know what is usual", (1, 1, 9)),
        ],
    )
    def test_not_a_jump(self, why, no_trace):
        assert self.days(*no_trace).failures(self.NAME) == [], why

    def test_a_jump_under_one_point_is_not_flagged(self):
        assert self.days(0, 0, 0, 1, trips=200).failures(self.NAME) == []

    def test_one_bad_day_does_not_change_what_is_usual(self):
        rows = self.days(1, 1, 1, 9, 9).failures(self.NAME)
        assert sorted(r["service_date"] for r in rows) == [DAY - timedelta(days=1), DAY]

    @pytest.mark.parametrize("today_after, flagged", [(3, True), (4, False)])
    def test_an_old_jump_stops_being_flagged(self, today_after, flagged):
        assert bool(self.days(1, 1, 1, 9, today_after=today_after).failures(self.NAME)) is flagged


class TestBusesOnTheWrongRoute:
    """dbt/tests/assert_buses_match_their_trips_route.sql"""

    NAME = "assert_buses_match_their_trips_route"

    def failures(self, buses, *, trip="t1", route="99", today_after=1):
        wh = warehouse()
        wh.collect(DAY)
        for n in range(buses):
            wh.drive(DAY, f"bus{n}", trip, "08:00", 20, (1, 3))
        for p in wh.raw["positions"]:
            p["route_id"] = route
        wh.today = DAY + timedelta(days=today_after)
        return wh.failures(self.NAME)

    def test_buses_whose_route_is_not_their_trips_are_flagged(self):
        assert self.failures(5) == [{"service_date": DAY, "wrong_route": 5}]

    def test_a_few_are_normal(self):
        assert self.failures(4) == []

    @pytest.mark.parametrize("route", ["10", "10-1", None])  # number, route_id, or not sent
    def test_the_right_route_is_fine(self, route):
        assert self.failures(5, route=route) == []

    def test_ids_that_are_not_in_the_schedule_are_not_judged(self):
        assert self.failures(5, trip="-123") == []

    def test_an_old_day_stops_being_flagged(self):
        assert self.failures(5, today_after=3)
        assert self.failures(5, today_after=4) == []


@pytest.mark.parametrize("today_after, flagged", [(3, True), (4, False)])
def test_impossible_lateness_is_flagged_while_it_is_recent(today_after, flagged):
    wh = warehouse()
    wh.collect(DAY)
    wh.see(DAY, "t1", {2: ottawa(DAY, "02:00")})
    wh.today = DAY + timedelta(days=today_after)
    assert bool(wh.failures("assert_lateness_sane")) is flagged
