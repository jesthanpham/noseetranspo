import json
import threading
import time
from datetime import UTC, date, datetime

import pytest

from transit.export import export_all, export_site_data, main, ops_default_view, ops_headline


class FakeClient:
    def __init__(self, tables):
        self.tables = tables

    def query(self, sql):
        name = next(t for t in self.tables if f".{t}`" in sql)

        class Q:
            def result(_):
                return self.tables[name]

        return Q()


ROWS = {
    "network_daily": [
        {
            "service_date": date(2026, 12, 5),
            "arrivals": 900,
            "avg_min_late": 2.345,
            "pct_on_time": 0.7712,
            "ghost_pct": 0.031,
            "canceled_pct": 0.004,
            "complete": True,
        },
    ],
    "collector_health": [{"days_collected": 3, "uptime_pct": 0.9987}],
    "hall_of_shame": [
        {
            "shame_rank": 1,
            "route_short_name": "95",
            "route_long_name": "Barrhaven",
            "avg_min_late": 6.0,
            "pct_on_time": 0.5,
            "arrivals": 4000,
            "from_date": date(2026, 11, 29),
            "to_date": date(2026, 12, 5),
        },
    ],
    "otrain_daily": [{"route_short_name": "1", "pct_on_time": 0.9, "avg_min_late": 0.4, "arrivals": 300}],
    "route_daily": [
        {
            "route_short_name": "95",
            "route_long_name": "Barrhaven",
            "service_date": date(2026, 12, 5),
            "avg_min_late": 6.0,
            "pct_on_time": 0.5,
            "arrivals": 600,
            "complete": True,
        },
    ],
    "route_hour": [
        {
            "route_short_name": "95",
            "scheduled_hour": 8,
            "avg_min_late": 9.0,
            "pct_on_time": 0.3,
            "arrivals": 80,
        }
    ],
}


def read(out, name):
    return json.loads((out / "data" / f"{name}.json").read_text())


def test_exports_every_file(tmp_path):
    paths = export_site_data(
        FakeClient(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC)
    )
    assert sorted(p.name for p in paths) == [
        "hall_of_shame.json",
        "otrain.json",
        "routes.json",
        "summary.json",
    ]


def test_summary_has_latest_day_and_meta(tmp_path):
    export_site_data(FakeClient(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    s = read(tmp_path, "summary")
    assert s["latest"]["service_date"] == "2026-12-05"
    assert s["latest"]["pct_on_time"] == 0.7712
    assert s["meta"] == {
        "generated_at": "2026-12-06T00:00:00+00:00",
        "days_collected": 3,
        "uptime_pct": 0.9987,
    }


@pytest.mark.parametrize("days", [4, 0])
def test_summary_has_the_missing_trips_of_the_last_full_days(tmp_path, days):
    # An aggregate always returns a row, so no countable day yet means days = 0.
    totals = {"days": days, "from_date": date(2026, 12, 1), "ghost_trips": 157, "canceled_trips": 67}

    class Client(FakeClient):
        def query(self, sql):
            self.tables = ROWS | ({"network_daily": [totals]} if "sum(ghost_trips)" in sql else {})
            return super().query(sql)

    export_site_data(Client(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    s = read(tmp_path, "summary")
    assert s["latest"]["service_date"] == "2026-12-05"
    assert s["missing"] == (totals | {"from_date": "2026-12-01"} if days else None)


def test_routes_are_grouped_with_days_and_hours(tmp_path):
    export_site_data(FakeClient(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    r = read(tmp_path, "routes")["95"]
    assert r["name"] == "95 Barrhaven"
    assert r["days"][0]["service_date"] == "2026-12-05"
    assert r["hours"] == [{"scheduled_hour": 8, "avg_min_late": 9.0, "pct_on_time": 0.3, "arrivals": 80}]


def test_route_with_hours_but_no_days_is_left_out(tmp_path):
    rows = ROWS | {"route_hour": ROWS["route_hour"] + [ROWS["route_hour"][0] | {"route_short_name": "6"}]}
    export_site_data(FakeClient(rows), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    assert list(read(tmp_path, "routes")) == ["95"]


def test_no_data_yet_gives_null_latest(tmp_path):
    empty = {k: [] for k in ROWS} | {"collector_health": [{"days_collected": 0, "uptime_pct": None}]}
    export_site_data(FakeClient(empty), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    assert read(tmp_path, "summary")["latest"] is None
    assert read(tmp_path, "summary")["missing"] is None
    assert read(tmp_path, "hall_of_shame") == []


# --- ops.json, for /ops ---


def cell(excess=0.0, *, band="mid", row=1001, trips=40, held=False, meets=True, **other):
    return {
        "stop_id": "s2",
        "to_stop_id": "s3",
        "from_stop_name": "A",
        "to_stop_name": "B",
        "band": band,
        "row_order": row,
        "in_main_pattern": True,
        "trips": trips,
        "days": 3,
        "first_date": date(2027, 1, 5),
        "last_date": date(2027, 1, 7),
        "excess_median_s": excess,
        "is_held": held,
        "meets_minimum": meets,
    } | other


def at(route, direction, row):
    return {"route_short_name": route, "direction_id": direction} | row


OPS_ROWS = {
    "ops_meta": [
        {
            "newest_loaded_day": date(2027, 1, 7),
            "newest_loaded_day_complete": True,
            "latest_complete_day": date(2027, 1, 7),
            "routes": "6,7,11,88",
            "min_days": 3,
            "floor_s": 60,
        }
    ],
    "ops_weekday_window": [{"service_date": date(2027, 1, d)} for d in (5, 6, 7)],
    "ops_excluded_days": [
        {"from_date": date(2027, 2, 15), "to_date": date(2027, 2, 15), "reason": "Family Day"}
    ],
    "ops_headsigns": [
        at("11", 1, {"trip_headsign": "Lincoln Fields", "headsign_rank": 1}),
        at("11", 1, {"trip_headsign": "Bayshore", "headsign_rank": 2}),
    ],
    "ops_runtime_cells": [at("11", 1, cell(90.5, band="pm")), at("6", 0, cell(59.9))],
    "ops_adherence": [at("11", 1, {"band": "pm", "stop_id": None, "arrivals": 12, "pct_early": None})],
    "ops_health_daily": [{"service_date": date(2027, 1, 7), "low_polls": None, "stale_polls": 0}],
}
ALL_ROWS = ROWS | OPS_ROWS
SITE_FILES = ["hall_of_shame.json", "otrain.json", "routes.json", "summary.json"]


def files(out):
    return sorted(p.name for p in (out / "data").iterdir())


def export(out, rows, outcome=None):
    return export_all(FakeClient(rows), "proj.analytics", out, outcome)


@pytest.mark.parametrize("outcome", [None, "success"])
def test_ops_json_is_written_with_the_other_four(tmp_path, outcome):
    assert export(tmp_path, ALL_ROWS, outcome) == "written"
    assert files(tmp_path) == sorted([*SITE_FILES, "ops.json"])


@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped", ""])
def test_ops_json_is_skipped_unless_its_build_succeeded(tmp_path, outcome):
    assert export(tmp_path, ALL_ROWS, outcome) == "skipped"
    assert files(tmp_path) == SITE_FILES


@pytest.mark.parametrize(
    "broken",
    [
        ROWS,  # no ops tables at all
        ALL_ROWS | {"ops_meta": []},
        ALL_ROWS | {"ops_health_daily": [OPS_ROWS["ops_health_daily"][0] | {"stale_polls": float("nan")}]},
    ],
)
def test_an_ops_error_leaves_the_other_four_and_no_partial_file(tmp_path, broken):
    assert export(tmp_path, broken) == "failed"
    assert files(tmp_path) == SITE_FILES


def test_a_failed_write_leaves_no_partial_file(tmp_path, monkeypatch):
    def full_disk(*_):
        raise OSError("no space left")

    monkeypatch.setattr("pathlib.Path.replace", full_disk)
    assert export(tmp_path, ALL_ROWS) == "failed"
    assert files(tmp_path) == SITE_FILES


def test_a_hung_ops_query_fails_ops_only(tmp_path, monkeypatch):
    class Hung(FakeClient):
        def query(self, sql):
            if ".ops_runtime_cells`" in sql:
                threading.Event().wait(30)
            return super().query(sql)

    monkeypatch.setattr("transit.export.OPS_TIMEOUT_S", 0.1)
    started = time.monotonic()
    assert export_all(Hung(ALL_ROWS), "proj.analytics", tmp_path) == "failed"
    assert time.monotonic() - started < 5
    assert files(tmp_path) == SITE_FILES


@pytest.mark.parametrize(
    "outcome, rows, said",
    [("success", ALL_ROWS, "written"), ("failure", ROWS, "skipped"), ("success", ROWS, "failed")],
)
def test_main_tells_the_workflow_and_never_fails_over_ops(tmp_path, monkeypatch, outcome, rows, said):
    monkeypatch.setattr("google.cloud.bigquery.Client", lambda project: FakeClient(rows))
    monkeypatch.setenv("BQ_PROJECT", "proj")
    monkeypatch.setenv("OPS_OUTCOME", outcome)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    main(["--out", str(tmp_path)])
    assert (tmp_path / "output").read_text() == f"ops_export={said}\n"


def test_ops_json_has_every_direction_in_route_order(tmp_path):
    export(tmp_path, ALL_ROWS)
    ops = read(tmp_path, "ops")
    assert [(d["route"], d["dir"]) for d in ops["directions"]] == [
        (route, direction) for route in ("6", "7", "11", "88") for direction in (0, 1)
    ]
    by_key = {(d["route"], d["dir"]): d for d in ops["directions"]}
    assert by_key["11", 1]["headsigns"] == ["Lincoln Fields", "Bayshore"]
    assert by_key["11", 1]["headline"]["cell"]["excess_median_s"] == 90.5  # not rounded
    assert by_key["11", 1]["adherence"][0]["pct_early"] is None
    assert by_key["6", 0]["headline"]["rule"] == "none_over"
    assert by_key["88", 0]["headline"] == {"rule": "not_enough"}
    assert ops["default"] == {"route": "11", "dir": 1, "band": "pm"}
    assert ops["window"] == {"days": ["2027-01-05", "2027-01-06", "2027-01-07"], "enough": True}
    assert ops["health"]["low_polls"] is None
    assert ops["excluded"][0]["reason"] == "Family Day"


def test_too_few_weekdays_leave_the_numbers_out(tmp_path):
    export(tmp_path, ALL_ROWS | {"ops_weekday_window": OPS_ROWS["ops_weekday_window"][:2]})
    ops = read(tmp_path, "ops")
    assert ops["window"] == {"days": ["2027-01-05", "2027-01-06"], "enough": False}
    assert all(d["cells"] == d["adherence"] == [] and d["headline"] is None for d in ops["directions"])
    assert ops["default"] == {"route": "7", "dir": 0, "band": "mid"}
    assert ops["health"]["stale_polls"] == 0


def test_health_of_an_older_day_is_not_passed_off_as_the_latest(tmp_path):
    older = OPS_ROWS["ops_health_daily"][0] | {"service_date": date(2027, 1, 6)}
    export(tmp_path, ALL_ROWS | {"ops_health_daily": [older]})
    assert read(tmp_path, "ops")["health"] is None


class TestHeadline:
    def rule(self, *cells):
        return ops_headline(list(cells), 60)

    def test_names_the_largest_excess(self):
        assert self.rule(cell(61), cell(200, row=1002), cell(90))["cell"]["row_order"] == 1002

    def test_ties_go_to_the_first_row_then_the_first_band(self):
        tied = cell(90, row=1002, band="am"), cell(90, band="pm"), cell(90, band="mid")
        best = self.rule(*tied)["cell"]
        assert (best["row_order"], best["band"]) == (1001, "mid")

    @pytest.mark.parametrize("excess, rule", [(60, "segment"), (59.99, "none_over")])
    def test_floor_is_sixty_unrounded_seconds(self, excess, rule):
        assert self.rule(cell(excess))["rule"] == rule

    def test_cells_under_the_minimum_never_count(self):
        assert self.rule(cell(300, meets=False)) == {"rule": "not_enough"}
        assert self.rule(cell(300, meets=False), cell(5))["cells"] == 1

    def test_holding_is_never_named_but_is_owned_up_to(self):
        assert self.rule(cell(300, held=True), cell(70))["cell"]["excess_median_s"] == 70
        said = self.rule(cell(300, held=True), cell(5), cell(-80, held=True))
        assert (said["rule"], said["cells"], said["over_but_held"]) == ("none_over", 3, 1)

    def test_dates_are_those_the_cells_use(self):
        said = self.rule(
            cell(5, first_date=date(2027, 1, 6)),
            cell(5, last_date=date(2027, 1, 6)),
            cell(5, meets=False, first_date=date(2027, 1, 1), last_date=date(2027, 1, 31)),
        )
        assert (said["first_date"], said["last_date"]) == (date(2027, 1, 5), date(2027, 1, 7))


class TestDefaultView:
    def view(self, *named):
        return ops_default_view(
            [{"route": r, "dir": d, "headline": ops_headline([cell(x, band="eve")], 60)} for r, d, x in named]
        )

    def test_largest_excess_wins(self):
        assert self.view(("6", 0, 70), ("88", 1, 90)) == {"route": "88", "dir": 1, "band": "eve"}

    def test_ties_go_to_the_lower_route_number_then_direction_0(self):
        assert self.view(("11", 0, 90), ("7", 1, 90), ("7", 0, 90)) == {"route": "7", "dir": 0, "band": "eve"}

    def test_falls_back_to_route_7_direction_0_midday(self):
        assert self.view(("6", 0, 59), ("88", 1, 10)) == {"route": "7", "dir": 0, "band": "mid"}
