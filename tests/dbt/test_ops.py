"""The /ops models (dbt/models/ops). Expected values are worked out by hand from the page's rules.

Most fixtures give each case its own pair of stops, so one warehouse serves many tests. A bus's lateness
is set at each timepoint, so a segment's excess is lateness at its end minus lateness at its start.
"""

import re
from datetime import date, timedelta

import pytest

from tests.dbt.harness import DBT, MODELS, Warehouse, ottawa, yaml

DAYS = [date(2027, 1, 12), date(2027, 1, 13), date(2027, 1, 14)]  # Tuesday to Thursday
D1, D2, D3 = DAYS
SERVICE = {"ALL": ("1111111", date(2026, 12, 1), date(2027, 3, 31))}
ROUTES = {"ops_routes": ["10"]}
FIRST, LAST = 1, 99  # every trip's first and last stop


def hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def at(hhmm: str) -> int:
    """A GTFS "HH:MM" as seconds. Hours may be 24 or more."""
    hours, minutes = hhmm.split(":")
    return int(hours) * 3600 + int(minutes) * 60


def arrive(day: date, seconds: int):
    return ottawa(day, "00:00") + timedelta(seconds=seconds)


class Trips:
    """Scheduled trips and the arrivals they get, then the warehouse with them in it."""

    def __init__(self):
        self.times, self.stops, self.directions, self.seen = {}, {}, {}, []

    def add(self, trip, timepoints, direction=0, ends=(FIRST, LAST)):
        """timepoints: [(stop number, scheduled seconds)] between the first and last stop."""
        numbers, seconds = zip(*timepoints, strict=True)
        self.stops[trip] = [ends[0], *numbers, ends[1]]
        self.times[trip] = [seconds[0] - 60, *seconds, seconds[-1] + 60]
        self.directions[trip] = str(direction)

    def run(self, day, trip, lateness):
        """lateness: {stop number: seconds}. Stops left out get no arrival."""
        scheduled = dict(zip(self.stops[trip], self.times[trip], strict=True))
        self.seen.append((day, trip, {n: arrive(day, scheduled[n] + s) for n, s in lateness.items()}))

    def warehouse(self, today=D3 + timedelta(days=1), days=DAYS) -> Warehouse:
        wh = Warehouse(today=today)
        wh.vars = dict(ROUTES)
        wh.add_schedule(
            "20261201",
            services=SERVICE,
            trips={t: ("ALL", [hms(s) for s in times]) for t, times in self.times.items()},
            stops=self.stops,
            directions=self.directions,
        )
        for day in days:
            wh.collect(day)
        for day, trip, arrivals in self.seen:
            wh.see(day, trip, arrivals)
        return wh


def segment(
    trips, name, pair, start, *, direction=0, count=10, days=DAYS, scheduled=300, late=0, excess=0, skip=()
):
    """`count` trips a day over one segment. scheduled, late (at the from-stop) and excess are a number or a
    function of the trip's index. skip: (day, index) runs that never happened."""

    def pick(value, i):
        return value(i) if callable(value) else value

    a, b = pair
    for i in range(count):
        trip = f"{name}{i}"
        leaves = at(start) + 60 * i
        trips.add(trip, [(a, leaves), (b, leaves + pick(scheduled, i))], direction)
        for day in days:
            if (day, i) not in skip:
                trips.run(day, trip, {a: pick(late, i), b: pick(late, i) + pick(excess, i)})


BAND_STARTS = {
    "05:59": None,
    "06:00": "am",
    "08:59": "am",
    "09:00": "mid",
    "14:59": "mid",
    "15:00": "pm",
    "17:59": "pm",
    "18:00": "eve",
    "23:59": "eve",
    "25:15": None,
    "30:30": None,  # 06:30 the next morning is still past midnight
}


@pytest.fixture(scope="module")
def runtimes():
    t = Trips()
    # AM: the three-per-band limit and the holding rule.
    segment(t, "big", (10, 11), "07:00", excess=200)
    segment(t, "mid", (12, 13), "07:00", excess=150)
    segment(t, "small", (14, 15), "07:00", excess=100)
    segment(t, "least", (16, 17), "07:00", excess=90)
    segment(t, "held", (18, 19), "07:00", late=-61, excess=500)
    segment(t, "edge", (20, 21), "07:00", late=-60, excess=300)
    segment(t, "otherway", (22, 23), "07:00", direction=1, excess=100)
    # Midday: the floor, and stopping patterns.
    segment(t, "under", (24, 25), "10:00", excess=59)
    segment(t, "floor", (26, 27), "10:00", excess=60)
    for name, stops in {"full": (40, 41, 42), "skips": (40, 42), "tail": (39, 40, 42)}.items():
        for i in range(5):
            trip = f"{name}{i}"
            t.add(trip, [(n, at("11:00") + 60 * i + 300 * k) for k, n in enumerate(stops)])
            for day in DAYS:
                t.run(day, trip, dict.fromkeys(stops, 0))
    for i in range(10):  # arrivals at both ends, none at the timepoint between them
        t.add(f"hole{i}", [(n, at("12:00") + 60 * i + 300 * k) for k, n in enumerate((44, 45, 46))])
        for day in DAYS:
            t.run(day, f"hole{i}", {FIRST: 0, 44: 0, 46: 0, LAST: 0})
    # PM: per-trip excess.
    segment(t, "spare", (50, 51), "15:10", excess=lambda i: -60 if i < 2 else -200)
    segment(t, "almost", (52, 53), "15:10", excess=lambda i: -59 if i < 2 else -200)
    # All trips 90 s under, but the observed 85th percentile (510) is above the scheduled median (450).
    segment(t, "varies", (54, 55), "15:30", scheduled=lambda i: 300 if i < 5 else 600, excess=-90)
    # Every bus takes 300 s. 4 in 10 are 60 s over, though the scheduled median is 600.
    segment(
        t,
        "looks",
        (56, 57),
        "15:50",
        scheduled=lambda i: 600 if i < 6 else 240,
        excess=lambda i: -300 if i < 6 else 60,
    )
    # Median excess +100, while observed median 500 minus scheduled median 600 is -100.
    segment(
        t,
        "diff",
        (58, 59),
        "16:10",
        scheduled=lambda i: 300 if i < 4 else 600 if i < 6 else 900,
        excess=lambda i: -100 if i in (4, 5) else 100,
    )
    segment(t, "east", (62, 63), "16:30", excess=120)
    segment(t, "west", (62, 63), "16:30", direction=1, excess=-120)
    # Evening: the cell minimum.
    segment(t, "few", (70, 71), "19:00", excess=120, skip=[(D3, 9)])
    segment(t, "enough", (72, 73), "19:00", excess=120)
    segment(t, "twodays", (74, 75), "19:30", count=15, days=[D1, D2], excess=120)
    segment(t, "never", (76, 77), "20:00", days=[])
    # Two buses on one trip: the next stop's earliest arrival is before, or the same second as, this one's.
    segment(t, "twobuses", (78, 79), "20:30", excess=lambda i: (-900, -300, -299)[min(i, 2)])
    # One trip at each edge of the time bands.
    for start in BAND_STARTS:
        trip = f"at{start}"
        t.add(trip, [(80, at(start)), (81, at(start) + 360)])
        t.run(D1, trip, {80: 0, 81: 30})
    return t.warehouse()


@pytest.fixture(scope="module")
def cells(runtimes):
    rows = runtimes.rows("ops_runtime_cells")
    found = {(r["direction_id"], r["stop_id"], r["to_stop_id"], r["band"]): r for r in rows}
    assert len(found) == len(rows)
    return found


def cell(cells, pair, band, direction=0):
    return cells[(direction, f"s{pair[0]}", f"s{pair[1]}", band)]


# --- time bands and service days ---


def daily(wh, trip, stop):
    return [r for r in wh.rows("ops_runtime_daily") if r["trip_id"] == trip and r["stop_id"] == f"s{stop}"]


@pytest.mark.parametrize("start, band", BAND_STARTS.items())
def test_band_goes_by_the_scheduled_time_at_the_from_stop(runtimes, start, band):
    rows = daily(runtimes, f"at{start}", 80)
    assert [r["band"] for r in rows] == [band] * len(DAYS)


def test_trip_past_midnight_stays_on_its_service_day(runtimes):
    rows = {r["service_date"]: r for r in daily(runtimes, "at25:15", 80)}
    assert sorted(rows) == DAYS
    assert (rows[D1]["band"], rows[D1]["scheduled_s"], rows[D1]["observed_s"]) == (None, 360, 390)


def test_trips_outside_the_bands_make_no_cell(cells):
    got = {band: r["scheduled_trips"] for (_, a, _, band), r in cells.items() if a == "s80"}
    assert got == {"am": 6, "mid": 6, "pm": 6, "eve": 6}  # two trips each, three days


# --- segments ---


def test_a_cell_reports_its_counts_and_dates(cells):
    c = cell(cells, (10, 11), "am")
    assert (c["scheduled_trips"], c["trips"], c["days"]) == (30, 30, 3)
    assert (c["first_date"], c["last_date"]) == (D1, D3)
    assert (c["scheduled_median_s"], c["observed_median_s"], c["observed_p85_s"]) == (300, 500, 500)


def test_a_skipped_timepoint_makes_its_own_pair_pooled_across_patterns(cells):
    assert cell(cells, (40, 42), "mid")["trips"] == 30  # "skips" and "tail"
    assert cell(cells, (40, 41), "mid")["trips"] == 15
    assert cell(cells, (41, 42), "mid")["trips"] == 15
    assert cell(cells, (39, 40), "mid")["trips"] == 15


def test_a_missing_arrival_is_not_bridged(cells):
    assert cell(cells, (44, 45), "mid")["trips"] == 0
    assert cell(cells, (45, 46), "mid")["trips"] == 0
    assert not [k for k in cells if k[1:3] == ("s44", "s46")]


def test_first_and_last_stop_never_form_a_segment(runtimes, cells):
    assert not [k for k in cells if k[1] == f"s{FIRST}" or k[2] == f"s{LAST}"]
    assert not {r["stop_id"] for r in runtimes.rows("ops_runtime_daily")} & {f"s{FIRST}", f"s{LAST}"}


def test_a_runtime_of_zero_or_less_is_not_measured(runtimes, cells):
    observed = {i: {r["observed_s"] for r in daily(runtimes, f"twobuses{i}", 78)} for i in range(3)}
    assert observed == {0: {None}, 1: {None}, 2: {1}}
    c = cell(cells, (78, 79), "eve")
    assert (c["scheduled_trips"], c["trips"]) == (30, 24)


def test_negative_excess_is_kept(cells):
    c = cell(cells, (62, 63), "pm", direction=1)
    assert (c["excess_median_s"], c["observed_median_s"]) == (-120, 180)
    assert (c["too_little_time"], c["more_time_than_needed"]) == (False, True)


def test_two_directions_are_never_mixed(cells):
    east, west = cell(cells, (62, 63), "pm"), cell(cells, (62, 63), "pm", direction=1)
    assert (east["trips"], east["excess_median_s"]) == (30, 120)
    assert (west["trips"], west["excess_median_s"]) == (30, -120)


def test_29_trips_are_too_few(cells):
    c = cell(cells, (70, 71), "eve")
    assert (c["trips"], c["days"], c["meets_minimum"]) == (29, 3, False)
    assert (c["too_little_time"], c["more_time_than_needed"]) == (False, False)
    c = cell(cells, (72, 73), "eve")
    assert (c["trips"], c["meets_minimum"], c["too_little_time"]) == (30, True, True)


def test_30_trips_from_2_days_are_too_few(cells):
    c = cell(cells, (74, 75), "eve")
    assert (c["trips"], c["days"], c["meets_minimum"], c["too_little_time"]) == (30, 2, False, False)


def test_a_segment_never_measured_keeps_its_row(cells):
    c = cell(cells, (76, 77), "eve")
    assert (c["scheduled_trips"], c["trips"], c["days"]) == (30, 0, 0)
    assert (c["meets_minimum"], c["too_little_time"], c["more_time_than_needed"]) == (False, False, False)
    assert c["observed_median_s"] is None and c["excess_median_s"] is None


# --- highlights ---


@pytest.mark.parametrize("pair, excess, flagged", [((24, 25), 59, False), ((26, 27), 60, True)])
def test_too_little_time_starts_at_60_seconds(cells, pair, excess, flagged):
    c = cell(cells, pair, "mid")
    assert (c["excess_median_s"], c["too_little_time"]) == (excess, flagged)


def test_bus_60_seconds_early_at_the_from_stop_is_not_holding(cells):
    c = cell(cells, (20, 21), "am")
    assert (c["from_lateness_median_s"], c["is_held"], c["too_little_time"]) == (-60, False, True)


def test_bus_61_seconds_early_is_holding_and_never_too_little_time(cells):
    c = cell(cells, (18, 19), "am")
    assert (c["from_lateness_median_s"], c["excess_median_s"]) == (-61, 500)
    assert (c["is_held"], c["too_little_time"]) == (True, False)


def test_at_most_three_per_band_and_they_have_the_largest_excess(cells):
    flagged = {
        r["excess_median_s"]
        for (direction, _, _, band), r in cells.items()
        if direction == 0 and band == "am" and r["too_little_time"]
    }
    assert flagged == {300, 200, 150}  # not 100 or 90, and the held 500 takes no place


def test_the_limit_of_three_is_per_direction(cells):
    assert cell(cells, (22, 23), "am", direction=1)["too_little_time"]


@pytest.mark.parametrize("pair, p85, flagged", [((50, 51), -60, True), ((52, 53), -59, False)])
def test_more_time_than_needed_goes_by_the_85th_percentile_of_excess(cells, pair, p85, flagged):
    c = cell(cells, pair, "pm")
    assert (c["excess_p85_s"], c["more_time_than_needed"]) == (p85, flagged)


def test_varying_scheduled_runtime_is_judged_trip_by_trip(cells):
    c = cell(cells, (54, 55), "pm")
    assert (c["observed_p85_s"], c["scheduled_median_s"]) == (510, 450)
    assert (c["excess_p85_s"], c["more_time_than_needed"]) == (-90, True)
    c = cell(cells, (56, 57), "pm")
    assert (c["observed_p85_s"], c["scheduled_median_s"]) == (300, 600)
    assert (c["excess_p85_s"], c["more_time_than_needed"]) == (60, False)


def test_median_excess_is_not_the_difference_of_the_medians(cells):
    c = cell(cells, (58, 59), "pm")
    assert (c["observed_median_s"], c["scheduled_median_s"]) == (500, 600)
    assert (c["excess_median_s"], c["too_little_time"]) == (100, True)


# --- row order ---


@pytest.fixture(scope="module")
def patterns():
    t = Trips()
    # name: (timepoints, trips). The two with 2 trips tie, and the one from s3 must come first.
    for name, (stops, count) in {
        "atie": ((8, 9), 2),
        "main": ((5, 6, 7), 4),
        "second": ((2, 6), 3),
        "ztie": ((3, 4), 2),
    }.items():
        for i in range(count):
            t.add(f"{name}{i}", [(n, at("10:00") + 60 * i + 300 * k) for k, n in enumerate(stops)])
            for day in DAYS:
                t.run(day, f"{name}{i}", dict.fromkeys(stops, 0))
    return t.warehouse()


def test_segments_run_main_pattern_first_then_by_trips_then_first_stop(patterns):
    rows = sorted(patterns.rows("ops_runtime_cells"), key=lambda r: r["row_order"])
    assert [(r["stop_id"], r["to_stop_id"], r["in_main_pattern"]) for r in rows] == [
        ("s5", "s6", True),
        ("s6", "s7", True),
        ("s2", "s6", False),
        ("s3", "s4", False),
        ("s8", "s9", False),
    ]


def test_adherence_stops_are_in_the_same_order(patterns):
    rows = [r for r in patterns.rows("ops_adherence") if r["stop_id"] is not None]
    rows.sort(key=lambda r: r["row_order"])
    assert [r["stop_id"] for r in rows] == ["s5", "s6", "s7", "s2", "s3", "s4", "s8", "s9"]
    assert [r["in_main_pattern"] for r in rows] == [True] * 3 + [False] * 5


# --- schedule versions ---


@pytest.fixture(scope="module")
def versions():
    wh = Warehouse(today=D3 + timedelta(days=1))
    wh.vars = dict(ROUTES)
    times = ["10:00:00", "10:05:00", "10:10:00", "10:15:00"]
    # The third is fetched today, so no day in the window uses it.
    for version, direction, sign in [
        ("20261201", "0", "Old"),
        ("20270113", "1", "New"),
        ("20270115", "0", "Next"),
    ]:
        wh.add_schedule(
            version,
            services=SERVICE,
            trips={"t": ("ALL", times)},
            directions={"t": direction},
            headsigns={"t": sign},
            stop_names={"s2": f"{sign} name"},
        )
    for day in DAYS:
        wh.collect(day)
        wh.see(day, "t", {2: ottawa(day, "10:05"), 3: ottawa(day, "10:10")})
    return wh


def test_a_reused_trip_id_takes_direction_and_headsign_from_that_days_version(versions):
    got = versions.by_day("ops_trips_daily")
    assert {d: (r["direction_id"], r["trip_headsign"]) for d, r in got.items()} == {
        D1: (0, "Old"),
        D2: (1, "New"),
        D3: (1, "New"),
    }


def test_stop_name_comes_from_the_newest_version_in_the_window(versions):
    names = {r["stop_id"]: r["stop_name"] for r in versions.rows("ops_stop_names")}
    assert names["s2"] == "New name"


# --- headsigns ---

SATURDAY = date(2027, 1, 16)


@pytest.fixture(scope="module")
def signs():
    wh = Warehouse(today=date(2027, 1, 18))
    # 20 weekday trips: 9, 8, 2 (exactly 10%) and 1 (5%).
    weekday = ["Zulu"] * 9 + ["Mike"] * 8 + ["Alpha"] * 2 + ["Bravo"]
    names = {f"w{i}": sign for i, sign in enumerate(weekday)} | {"sat": "Weekend"}
    times = ["10:00:00", "10:05:00", "10:10:00"]
    wh.add_schedule(
        "20261201",
        services={
            "WD": ("1111100", date(2026, 12, 1), date(2027, 3, 31)),
            "SAT": ("0000010", date(2026, 12, 1), date(2027, 3, 31)),
        },
        trips={t: ("SAT" if t == "sat" else "WD", times) for t in names},
        directions=dict.fromkeys(names, "0"),
        headsigns=names,
    )
    for day in [*DAYS, SATURDAY]:
        wh.collect(day)
        wh.see(day, "sat" if day == SATURDAY else "w0", {2: ottawa(day, "10:05")})
    return wh


def rebuild(wh, **extra):
    """Drop the /ops tables so the next query builds them with these vars."""
    found = wh.con.execute(
        "select table_name from information_schema.tables "
        "where table_schema = 'analytics' and starts_with(table_name, 'ops_')"
    ).fetchall()
    for (name,) in found:
        wh.con.execute(f"drop table analytics.{name}")
    wh.vars = ROUTES | extra


def headsigns(wh):
    rows = sorted(wh.rows("ops_headsigns"), key=lambda r: r["headsign_rank"])
    return [r["trip_headsign"] for r in rows]


def test_headsigns_with_a_tenth_of_trips_most_common_first(signs):
    rebuild(signs)
    assert headsigns(signs) == ["Zulu", "Mike", "Alpha"]


def test_headsigns_fall_back_to_the_latest_complete_day(signs):
    rebuild(signs, ops_excluded_days=[{"from": "2027-01-13", "to": "2027-01-14", "reason": "x"}])
    assert headsigns(signs) == ["Weekend"]


# --- the weekday window ---

TODAY = date(2027, 2, 26)  # a Friday. 45 days before it is January 12.
BREAK_DAY = date(2026, 12, 22)
SAT, SUN, FAMILY_DAY, INCOMPLETE, UNRELIABLE, NO_ARRIVALS = (
    date(2027, 2, n) for n in (13, 14, 15, 17, 18, 19)
)


def feb(*numbers):
    return [date(2027, 2, n) for n in numbers]


NEWEST_TEN = feb(8, 9, 10, 11, 12, 16, 22, 23, 24, 25)


@pytest.fixture(scope="module")
def calendar():
    wh = Warehouse(today=TODAY)
    times = ["10:00:00", "10:05:00", "10:10:00", "10:15:00"]
    wh.add_schedule("20261201", services=SERVICE, trips={"t": ("ALL", times)}, directions={"t": "0"})
    days = [BREAK_DAY, date(2027, 1, 11), date(2027, 1, 12), *feb(1, 2, 3, 4, 5), *NEWEST_TEN]
    for day in [*days, SAT, SUN, FAMILY_DAY, INCOMPLETE, UNRELIABLE, NO_ARRIVALS, TODAY]:
        wh.collect(day, missed=[("12:00", 40)] if day == INCOMPLETE else [])
        if day == NO_ARRIVALS:
            continue
        wh.see(day, "t", {2: ottawa(day, "10:05")})
        if day == UNRELIABLE:
            for i in range(9):
                wh.see(day, f"x{i}")
    return wh


def window(wh, **extra):
    rebuild(wh, **extra)
    return sorted(r["service_date"] for r in wh.rows("ops_weekday_window"))


def test_the_window_fixture_days_fail_for_the_reason_named(calendar):
    network = calendar.by_day("network_daily")
    assert (network[INCOMPLETE]["complete"], network[INCOMPLETE]["trip_counts_reliable"]) == (False, True)
    assert (network[UNRELIABLE]["complete"], network[UNRELIABLE]["trip_counts_reliable"]) == (True, False)
    assert NO_ARRIVALS not in network
    for day in (SAT, SUN, FAMILY_DAY):
        assert (network[day]["complete"], network[day]["trip_counts_reliable"]) == (True, True)


def test_window_is_the_newest_ten_good_weekdays(calendar):
    assert window(calendar) == NEWEST_TEN


@pytest.mark.parametrize(
    "day",
    [SAT, SUN, FAMILY_DAY, INCOMPLETE, UNRELIABLE, NO_ARRIVALS, TODAY],
    ids=["saturday", "sunday", "holiday", "incomplete", "unreliable", "no_network_daily_row", "today"],
)
def test_day_is_left_out_of_the_window(calendar, day):
    assert day not in window(calendar)


def test_school_break_date_is_left_out(calendar):
    assert window(calendar, ops_as_of="2027-01-15") == [date(2027, 1, 11), date(2027, 1, 12)]


def test_window_looks_back_45_days(calendar):
    no_february = [{"from": "2027-02-01", "to": "2027-02-28", "reason": "x"}]
    assert window(calendar, ops_excluded_days=no_february) == [date(2027, 1, 12)]


def test_as_of_moves_the_window_and_leaves_that_day_out(calendar):
    got = window(calendar, ops_as_of="2027-02-05")
    assert got == [date(2027, 1, 11), date(2027, 1, 12), *feb(1, 2, 3, 4)]


def test_extra_days_lets_a_school_break_date_back_in(calendar):
    got = window(calendar, ops_as_of="2027-01-15", ops_extra_days=["2026-12-22"])
    assert got == [BREAK_DAY, date(2027, 1, 11), date(2027, 1, 12)]


def test_extra_days_only_gets_past_the_excluded_list(calendar):
    extra = [str(d) for d in (SAT, SUN, FAMILY_DAY, INCOMPLETE, UNRELIABLE, NO_ARRIVALS)]
    assert window(calendar, ops_extra_days=extra) == sorted([*NEWEST_TEN[1:], FAMILY_DAY])


def test_empty_extra_days_renders_no_empty_in_list(calendar):
    rebuild(calendar, ops_extra_days=[])
    sql = calendar.render(MODELS["ops_weekday_window"])
    assert not re.search(r"\bin\s*\(\s*\)", sql)


# --- schedule adherence ---


@pytest.fixture(scope="module")
def punctual():
    t = Trips()
    lateness = [-61, -60, 0, 300, 301]
    for i in range(10):
        trip = f"t{i}"
        t.add(trip, [(n, at("07:00") + 60 * i + 300 * n) for n in (2, 3, 4)])
        for day in DAYS:
            late = lateness[i % 5]
            run = {FIRST: 900, 2: late, 3: late, 4: 0, LAST: 900}
            if (day, i) == (D3, 0):
                del run[3]  # 29 arrivals at s3, the missing one early
            t.run(day, trip, run)
    return t.warehouse()


@pytest.fixture(scope="module")
def adherence(punctual):
    return {(r["band"], r["stop_id"]): r for r in punctual.rows("ops_adherence")}


def shares(row):
    return row["pct_early"], row["pct_on_time"], row["pct_late"]


def test_on_time_is_one_minute_early_to_five_minutes_late(adherence):
    row = adherence[("am", "s2")]  # 6 each of -61, -60, 0, 300 and 301
    assert row["arrivals"] == 30
    assert shares(row) == pytest.approx((0.2, 0.6, 0.2))


def test_under_30_arrivals_shows_the_count_and_no_percentages(adherence):
    row = adherence[("am", "s3")]
    assert row["arrivals"] == 29
    assert shares(row) == (None, None, None)


def test_band_row_agrees_with_its_stop_rows(adherence):
    # 89 arrivals: 30 at s2, 29 at s3, 30 at s4 (all on time). First and last stops add nothing.
    assert set(adherence) == {("am", None), ("am", "s2"), ("am", "s3"), ("am", "s4")}
    row = adherence[("am", None)]
    assert row["arrivals"] == 89 == sum(adherence[("am", s)]["arrivals"] for s in ("s2", "s3", "s4"))
    # Early: 6 at s2, 5 at s3. Late: 6 at each. On time: 18 + 18 + 30.
    assert shares(row) == pytest.approx((11 / 89, 66 / 89, 12 / 89))


# --- the guard test ---

GUARD = "assert_ops_runtime_has_every_window_day"


def test_guard_passes_on_healthy_days(punctual):
    rebuild(punctual)
    assert punctual.failures(GUARD) == []


def test_guard_fails_when_a_window_day_is_missing_from_the_runtime_model(punctual):
    rebuild(punctual)
    punctual.rows("ops_runtime_daily")
    punctual.con.execute(f"delete from analytics.ops_runtime_daily where service_date = date '{D2}'")
    try:
        assert [r["service_date"] for r in punctual.failures(GUARD)] == [D2]
    finally:
        rebuild(punctual)


def test_guard_passes_with_the_default_routes(punctual):
    rebuild(punctual)
    punctual.vars = {}
    try:
        assert punctual.failures(GUARD) == []
    finally:
        rebuild(punctual)


# --- feed and data health ---


def set_feed_ts(wh, day, start, minutes, age):
    """Vehicle polls in this stretch, every stored copy, get a feed `age` old (None: no timestamp)."""
    first = ottawa(day, start)
    for poll in wh.raw["polls"]:
        if poll["feed"] == "vehicle_positions" and first <= poll["polled_at"] < first + timedelta(
            minutes=minutes
        ):
            poll["feed_ts"] = None if age is None else poll["polled_at"] - age


@pytest.fixture(scope="module")
def health():
    wh = Warehouse(today=D3 + timedelta(days=1))
    wh.vars = dict(ROUTES)
    # Ten bus trips out from 08:00 to 09:00, five timed stops each, and one train.
    times = ["08:00:00", "08:15:00", "08:30:00", "08:45:00", "09:00:00"]
    trips = {f"t{i}": ("ALL", times) for i in range(10)} | {"r0": ("ALL", times)}
    wh.add_schedule("20261201", services=SERVICE, trips=trips, rail=("r0",))

    # D1: vehicles counted. Empty with buses due (low), empty overnight (not due), empty but stale.
    wh.collect(D1, empty=[("03:00", 5), ("08:30", 5), ("08:40", 3)])
    set_feed_ts(wh, D1, "08:40", 3, timedelta(hours=1))
    # D2: loaded before vehicles were counted.
    wh.collect(D2)
    # D3: vehicles counted, none low. Its first polls of the day are stored under D2 as well.
    wh.collect(D3, buses=50)
    early = [
        p | {"service_date": D2}
        for p in wh.raw["polls"]
        if p["feed"] == "vehicle_positions" and ottawa(D3, "01:00") <= p["polled_at"] < ottawa(D3, "01:10")
    ]
    assert len(early) == 10
    wh.raw["polls"].extend(early)
    set_feed_ts(wh, D3, "01:00", 7, timedelta(minutes=4))
    set_feed_ts(wh, D3, "01:07", 3, None)

    stop = {n: ottawa(D1, t) for n, t in enumerate(times, start=1)}
    wh.see(D1, "t0", stop)
    wh.see(D1, "t1", {2: stop[2]})
    wh.see(D1, "t2", {1: stop[1], 5: stop[5]})
    for other in ("r0", "x0", "x1"):  # the train, then two ids the schedule lacks
        wh.see(D1, other)
    wh.see(D3, "t0", {n: ottawa(D3, t) for n, t in enumerate(times, start=1)})
    return wh.by_day("ops_health_daily")


def test_stale_polls_stored_twice_are_counted_once(health):
    assert health[D3]["stale_polls"] == 10  # 7 too old, 3 with no timestamp
    assert health[D1]["stale_polls"] == 3
    assert health[D2]["stale_polls"] == 0


def test_empty_fresh_poll_is_low_only_with_buses_due_and_not_stale(health):
    assert health[D1]["low_polls"] == 5


def test_low_polls_is_zero_when_counted_and_none_low(health):
    assert health[D3]["low_polls"] == 0


def test_low_polls_is_null_when_vehicles_were_not_counted(health):
    assert health[D2]["low_polls"] is None


def test_live_trip_ids_that_match_nothing(health):
    assert (health[D1]["live_trip_ids"], health[D1]["unmatched_trip_ids"]) == (6, 2)


def test_relabelled_is_zero_when_trips_were_seen(health):
    assert health[D3]["relabelled_trips"] == 0


def test_relabelled_counts_trips_a_bus_ran_under_another_label():
    wh = Warehouse(today=D1 + timedelta(days=1))
    trips = {
        "first": ("ALL", ["08:00:00", "08:10:00", "08:20:00"]),
        "second": ("ALL", ["08:40:00", "08:50:00", "09:00:00"]),
    }
    wh.add_schedule("20261201", services=SERVICE, trips=trips, blocks=dict.fromkeys(trips, "A"))
    wh.collect(D1)
    wh.see(D1, "first")
    wh.drive(D1, "bus1", "first", "08:00", 20, (1, 3))
    wh.drive(D1, "bus1", "first", "08:45", 20, (1, 3))
    (row,) = wh.rows("ops_health_daily")
    assert row["relabelled_trips"] == 1


def test_relabelled_is_null_when_no_trips_were_seen(health):
    assert health[D2]["relabelled_trips"] is None
    assert health[D2]["unmatched_trip_ids"] is None


def test_timepoints_without_an_arrival(health):
    # t0, t1 and t2 have three middle timepoints each: 0, 2 and 3 missed. Unseen trips and the train
    # don't count.
    assert (health[D1]["timepoints"], health[D1]["timepoints_without_arrival"]) == (9, 5)
    assert (health[D3]["timepoints"], health[D3]["timepoints_without_arrival"]) == (3, 0)


# --- tags: nothing of /ops may run in the home page's build ---


@pytest.mark.parametrize("model", ["ops_trips_daily", "ops_runtime_daily", "ops_health_daily"])
def test_an_incremental_run_writes_the_last_three_days_as_a_full_build_does(model):
    """Two schedule versions, so that the run has to look up which ones its days use."""
    days = [D1 + timedelta(days=n) for n in range(6)]
    times = ["10:00:00", "10:05:00", "10:10:00", "10:15:00"]

    def build(incremental):
        wh = Warehouse(today=days[-1] + timedelta(days=1))
        wh.incremental = incremental
        wh.vars = dict(ROUTES)
        for version, direction in (("20261201", "0"), (f"{days[4]:%Y%m%d}", "1")):
            wh.add_schedule(
                version, services=SERVICE, trips={"t": ("ALL", times)}, directions={"t": direction}
            )
        for day in days:
            wh.collect(day, buses=50)
            wh.see(day, "t", {2: ottawa(day, "10:05"), 3: ottawa(day, "10:11")})
        return sorted(wh.rows(model), key=lambda r: [str(v) for v in r.values()])

    full, recent = build(False), build(True)
    assert {r["service_date"] for r in full} == set(days)
    assert {r["service_date"] for r in recent} == set(days[-3:])
    assert recent == [r for r in full if r["service_date"] in days[-3:]]
    if "direction_id" in full[0]:
        assert {r["direction_id"] for r in recent} == {0, 1}


def test_grain_test_passes_on_healthy_days_and_finds_a_duplicate(punctual):
    name = "assert_ops_daily_one_row_per_grain"
    rebuild(punctual)
    assert punctual.failures(name) == []
    for model in ("ops_trips_daily", "ops_runtime_daily"):
        punctual.con.execute(f"insert into analytics.{model} select * from analytics.{model} limit 1")
    assert {r["model"] for r in punctual.failures(name)} == {"ops_trips_daily", "ops_runtime_daily"}
    rebuild(punctual)


def test_ops_models_are_tagged_by_folder():
    project = yaml.safe_load((DBT / "dbt_project.yml").read_text())
    assert project["models"]["transit"]["ops"]["+tags"] in ("ops", ["ops"])
    assert list(DBT.glob("models/ops/*.sql"))
    assert not [p for p in DBT.glob("models/**/ops_*.sql") if p.parent.name != "ops"]


def test_the_ops_data_test_is_tagged():
    sql = (DBT / f"tests/{GUARD}.sql").read_text()
    assert re.search(r"config\(\s*tags=\['ops'\]\s*\)", sql)


def test_every_test_in_ops_yml_is_tagged():
    schema = yaml.safe_load((DBT / "models/ops/ops.yml").read_text())
    found = []
    for model in schema["models"]:
        for node in [model, *model.get("columns", [])]:
            found += node.get("data_tests", []) + node.get("tests", [])
    assert found
    for test in found:
        assert isinstance(test, dict), f"{test} has no config"
        (body,) = test.values()
        assert "ops" in body["config"]["tags"], test
