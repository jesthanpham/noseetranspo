"""Export the dbt marts to the JSON files the static site reads.

Run: python -m transit.export --out site    (writes site/data/*.json)

The home page's four files come first. ops.json, for /ops, is written after them and can't stop them: it is
skipped when OPS_OUTCOME (the outcome of the workflow's ops build) is set to anything but "success", and an
error while writing it is printed and reported as ops_export=failed in GITHUB_OUTPUT.
"""

import argparse
import json
import os
import threading
import traceback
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

# /ops reads models/ops. Runtimes are in unrounded seconds here and in the file.
OPS_QUERIES = {
    "ops_meta": "select * from `{ds}.ops_meta`",
    "ops_weekday_window": "select service_date from `{ds}.ops_weekday_window` order by service_date",
    "ops_excluded_days": "select * from `{ds}.ops_excluded_days` order by from_date",
    "ops_headsigns": (
        "select * from `{ds}.ops_headsigns` order by route_short_name, direction_id, headsign_rank"
    ),
    "ops_runtime_cells": (
        "select * from `{ds}.ops_runtime_cells` order by route_short_name, direction_id, row_order, band"
    ),
    "ops_adherence": (
        "select * from `{ds}.ops_adherence` order by route_short_name, direction_id, row_order, band"
    ),
    "ops_health_daily": (
        "select * from `{ds}.ops_health_daily` where complete order by service_date desc limit 1"
    ),
}
BANDS = ["am", "mid", "pm", "eve"]
OPS_TIMEOUT_S = 300  # for all the ops queries together. They normally take a few seconds.
FALLBACK_VIEW = {"route": "7", "dir": 0, "band": "mid"}


def _plain(row) -> dict:
    return {k: v.isoformat() if isinstance(v, date | datetime) else v for k, v in dict(row).items()}


def _rows(client, dataset: str, name: str) -> list[dict]:
    return [_plain(r) for r in client.query((QUERIES | OPS_QUERIES)[name].format(ds=dataset)).result()]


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


def ops_headline(cells: list[dict], floor_s: float) -> dict:
    """What the headline of one route and direction says. The page only puts it into words."""
    measured = [c for c in cells if c["meets_minimum"]]
    if not measured:
        return {"rule": "not_enough"}
    short = [c for c in measured if not c["is_held"] and c["excess_median_s"] >= floor_s]
    if short:
        worst = min(short, key=lambda c: (-c["excess_median_s"], c["row_order"], BANDS.index(c["band"])))
        return {"rule": "segment", "cell": worst}
    return {
        "rule": "none_over",
        "cells": len(measured),
        "over_but_held": sum(c["excess_median_s"] >= floor_s for c in measured),
        "first_date": min(c["first_date"] for c in measured),
        "last_date": max(c["last_date"] for c in measured),
    }


def ops_default_view(directions: list[dict]) -> dict:
    """The view /ops opens on: the largest median excess any headline names. Ties go to the lower route
    number, then direction 0."""
    named = [d for d in directions if d["headline"] and d["headline"]["rule"] == "segment"]
    if not named:
        return FALLBACK_VIEW
    top = min(named, key=lambda d: (-d["headline"]["cell"]["excess_median_s"], int(d["route"]), d["dir"]))
    return {"route": top["route"], "dir": top["dir"], "band": top["headline"]["cell"]["band"]}


def ops_payload(client, dataset: str, now: datetime) -> dict:
    (meta,) = _rows(client, dataset, "ops_meta")
    days = [r["service_date"] for r in _rows(client, dataset, "ops_weekday_window")]
    enough = len(days) >= meta["min_days"]

    by_direction: dict[str, dict] = {}
    for name in ("ops_headsigns", "ops_runtime_cells", "ops_adherence"):
        by_direction[name] = defaultdict(list)
        for r in _rows(client, dataset, name):
            key = (r.pop("route_short_name"), r.pop("direction_id"))
            by_direction[name][key].append(r)

    directions = []
    for route in sorted(meta.pop("routes").split(","), key=int):
        for direction in (0, 1):
            key = (route, direction)
            # With too few weekdays the numbers stay out of the file, so nothing can show them.
            cells = by_direction["ops_runtime_cells"][key] if enough else []
            directions.append(
                {
                    "route": route,
                    "dir": direction,
                    "headsigns": [r["trip_headsign"] for r in by_direction["ops_headsigns"][key]],
                    "headline": ops_headline(cells, meta["floor_s"]) if enough else None,
                    "cells": cells,
                    "adherence": by_direction["ops_adherence"][key] if enough else [],
                }
            )

    # Only the latest complete day will do. An older one would pass for it.
    health = _rows(client, dataset, "ops_health_daily")
    is_latest = bool(health) and health[0]["service_date"] == meta["latest_complete_day"]
    return {
        "meta": {"generated_at": now.isoformat(), **meta},
        "window": {"days": days, "enough": enough},
        "default": ops_default_view(directions),
        "directions": directions,
        "health": health[0] if is_latest else None,
        "excluded": _rows(client, dataset, "ops_excluded_days"),
    }


def _within(seconds: float, work):
    """work(), or a TimeoutError once the time is up. The client's own timeout is per request, and it goes on
    asking for as long as a query runs. The thread is a daemon, so a hung one doesn't keep the job alive."""
    result: dict = {}

    def run():
        try:
            result["value"] = work()
        except Exception as error:  # noqa: BLE001 - raised again below
            result["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f"the ops queries took more than {seconds} seconds")
    if "error" in result:
        raise result["error"]
    return result["value"]


def export_ops(client, dataset: str, out_dir: Path, now: datetime | None = None) -> Path:
    """Write ops.json whole or not at all: a half-written file would be deployed."""
    now = now or datetime.now(UTC)
    payload = _within(OPS_TIMEOUT_S, lambda: ops_payload(client, dataset, now))
    text = json.dumps(payload, indent=1, allow_nan=False)
    path = out_dir / "data" / "ops.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name("ops.json.partial")
    try:
        partial.write_text(text)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def export_all(client, dataset: str, out_dir: Path, ops_outcome: str | None = None) -> str:
    """The home page's files, then ops.json. Returns what became of ops.json: written, skipped or failed."""
    for path in export_site_data(client, dataset, out_dir):
        print(f"wrote {path}")
    if ops_outcome not in (None, "success"):
        print(f"ops.json not written: the ops build ended as {ops_outcome or 'unknown'}")
        return "skipped"
    try:
        print(f"wrote {export_ops(client, dataset, out_dir)}")
    except Exception:  # noqa: BLE001  (whatever it is, the home page still has to be published)
        traceback.print_exc()
        print("ops.json not written: see the error above")
        return "failed"
    return "written"


def main(argv: list[str] | None = None) -> None:
    from google.cloud import bigquery

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("site"))
    args = parser.parse_args(argv)
    project = os.environ["BQ_PROJECT"]
    dataset = f"{project}.{os.environ.get('BQ_ANALYTICS_DATASET', 'analytics')}"
    ops = export_all(bigquery.Client(project=project), dataset, args.out, os.environ.get("OPS_OUTCOME"))
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a") as f:
            f.write(f"ops_export={ops}\n")


if __name__ == "__main__":
    main()
