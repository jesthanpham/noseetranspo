"""Export the dbt marts to the JSON files the static site reads.

Run: python -m transit.export --out site    (writes site/data/*.json)
"""

import argparse
import json
import os
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

QUERIES = {
    "network_daily": "select * from `{ds}.network_daily` order by service_date desc limit 1",
    # Trips no bus ran, over the last 7 full days whose trips could be counted.
    "missing": (
        "select count(*) as days, min(service_date) as from_date, max(service_date) as to_date, "
        "sum(scheduled_trips) as scheduled_trips, sum(canceled_trips) as canceled_trips, "
        "sum(ghost_trips) as ghost_trips, sum(unknown_trips) as unknown_trips "
        "from (select * from `{ds}.network_daily` where complete and trip_counts_reliable "
        "order by service_date desc limit 7)"
    ),
    "collector_health": (
        "select count(*) as days_collected, safe_divide(sum(polls), sum(expected_polls)) as uptime_pct "
        "from `{ds}.collector_health`"
    ),
    "hall_of_shame": "select * from `{ds}.hall_of_shame` where shame_rank <= 10 order by shame_rank",
    "otrain_daily": (
        "select route_short_name, sum(arrivals) as arrivals, "
        "safe_divide(sum(avg_min_late * arrivals), sum(arrivals)) as avg_min_late, "
        "safe_divide(sum(pct_on_time * arrivals), sum(arrivals)) as pct_on_time "
        "from `{ds}.otrain_daily` where complete "
        "and service_date >= date_sub(current_date('America/Toronto'), interval 7 day) "
        "group by route_short_name order by route_short_name"
    ),
    "route_daily": (
        "select * from `{ds}.route_daily` "
        "where service_date >= date_sub(current_date('America/Toronto'), interval 14 day) "
        "order by route_short_name, service_date"
    ),
    "route_hour": "select * from `{ds}.route_hour` order by route_short_name, scheduled_hour",
}


def _plain(row) -> dict:
    return {k: v.isoformat() if isinstance(v, date | datetime) else v for k, v in dict(row).items()}


def _rows(client, dataset: str, name: str) -> list[dict]:
    return [_plain(r) for r in client.query(QUERIES[name].format(ds=dataset)).result()]


def _write(out_dir: Path, name: str, payload) -> Path:
    path = out_dir / "data" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1))
    return path


def export_site_data(client, dataset: str, out_dir: Path, now: datetime | None = None) -> list[Path]:
    now = now or datetime.now(UTC)
    latest = _rows(client, dataset, "network_daily")
    missing = _rows(client, dataset, "missing")
    (health,) = _rows(client, dataset, "collector_health") or [{"days_collected": 0, "uptime_pct": None}]
    summary = {
        "latest": latest[0] if latest else None,
        "missing": missing[0] if missing and missing[0].get("days") else None,
        "meta": {"generated_at": now.isoformat(), **health},
    }

    routes: dict[str, dict] = defaultdict(lambda: {"name": "", "days": [], "hours": []})
    for r in _rows(client, dataset, "route_daily"):
        route = routes[r["route_short_name"]]
        route["name"] = " ".join(x for x in (r.pop("route_short_name"), r.pop("route_long_name")) if x)
        r.pop("route_type", None)
        route["days"].append(r)
    for r in _rows(client, dataset, "route_hour"):
        num = r.pop("route_short_name")
        if num in routes:  # no day in the last 14: leave the route out
            routes[num]["hours"].append(r)

    return [
        _write(out_dir, "summary", summary),
        _write(out_dir, "hall_of_shame", _rows(client, dataset, "hall_of_shame")),
        _write(out_dir, "otrain", _rows(client, dataset, "otrain_daily")),
        _write(out_dir, "routes", dict(routes)),
    ]


def main(argv: list[str] | None = None) -> None:
    from google.cloud import bigquery

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("site"))
    args = parser.parse_args(argv)
    project = os.environ["BQ_PROJECT"]
    dataset = f"{project}.{os.environ.get('BQ_ANALYTICS_DATASET', 'analytics')}"
    for path in export_site_data(bigquery.Client(project=project), dataset, args.out):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
