import json
from datetime import UTC, date, datetime

from transit.export import export_site_data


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


def test_summary_has_the_newest_day_whose_missed_buses_could_be_counted(tmp_path):
    bad = {"service_date": date(2026, 12, 5), "trip_counts_reliable": False, "ghost_trips": None}
    good = {"service_date": date(2026, 12, 4), "trip_counts_reliable": True, "ghost_trips": 51}

    class Client(FakeClient):
        def query(self, sql):
            self.tables = ROWS | {"network_daily": [good if "where trip_counts_reliable" in sql else bad]}
            return super().query(sql)

    export_site_data(Client(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    s = read(tmp_path, "summary")
    assert s["latest"]["service_date"] == "2026-12-05"
    assert (s["counted"]["service_date"], s["counted"]["ghost_trips"]) == ("2026-12-04", 51)


def test_routes_are_grouped_with_days_and_hours(tmp_path):
    export_site_data(FakeClient(ROWS), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    r = read(tmp_path, "routes")["95"]
    assert r["name"] == "95 Barrhaven"
    assert r["days"][0]["service_date"] == "2026-12-05"
    assert r["hours"] == [{"scheduled_hour": 8, "avg_min_late": 9.0, "pct_on_time": 0.3, "arrivals": 80}]


def test_no_data_yet_gives_null_latest(tmp_path):
    empty = {k: [] for k in ROWS} | {"collector_health": [{"days_collected": 0, "uptime_pct": None}]}
    export_site_data(FakeClient(empty), "proj.analytics", tmp_path, now=datetime(2026, 12, 6, tzinfo=UTC))
    assert read(tmp_path, "summary")["latest"] is None
    assert read(tmp_path, "summary")["counted"] is None
    assert read(tmp_path, "hall_of_shame") == []
