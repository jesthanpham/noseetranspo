"""Daily batch: turn one service day's raw feed objects in S3 into Parquet tables and load them
into BigQuery.

Run: python -m transit.daily [--date YYYY-MM-DD]   (default: yesterday, Ottawa time,
plus any of the few days before it that an earlier run missed)
"""

import argparse
import csv
import gzip
import os
import sys
import tempfile
import traceback
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from google.protobuf.message import DecodeError

from transit.arrivals import infer_arrivals
from transit.config import TZ
from transit.geometry import TripGeometry
from transit.parse import header_timestamp, parse_trip_updates, parse_vehicle_positions
from transit.static import (
    Label,
    check_calendar,
    covers,
    load_trip_geometries,
    reissued_trips,
    scheduled_trips,
)

VP_FEED, TU_FEED = "vehicle_positions", "trip_updates"
WINDOW_END_HOUR_NEXT_DAY = 6  # trips that started on the service date can run past midnight

# Without --date, the last 3 service dates are checked for missed loads. Same as dbt's lookback_days:
# a day loaded later than that would need `rebuild_from` to reach the lateness model.
LOOKBACK_DAYS = 3
EXIT_MISSED_DAY_FAILED = 3  # yesterday loaded, an older missed day didn't: daily.yml publishes, then fails

# Raw positions are the bulk of the data. S3 keeps them forever; BigQuery keeps a recent window
# so storage stays inside the free 10 GB. Arrivals, statuses and polls are small and kept.
PARTITION_EXPIRY_DAYS = {"positions": 60}

SCHEMAS = {
    "positions": pa.schema(
        [
            ("service_date", pa.date32()),
            ("vehicle_id", pa.string()),
            ("trip_id", pa.string()),
            ("route_id", pa.string()),
            ("start_date", pa.string()),
            ("stop_id", pa.string()),
            ("stop_sequence", pa.int64()),
            ("status", pa.string()),
            ("lat", pa.float64()),
            ("lon", pa.float64()),
            ("ts", pa.timestamp("s", tz="UTC")),
        ]
    ),
    "arrivals": pa.schema(
        [
            ("service_date", pa.date32()),
            ("trip_id", pa.string()),
            ("route_id", pa.string()),
            ("stop_id", pa.string()),
            ("stop_sequence", pa.int64()),
            ("arrived_at", pa.timestamp("s", tz="UTC")),
            ("method", pa.string()),
        ]
    ),
    # One row per trip with at least one ping. A ghost bus is a scheduled trip missing from here.
    "trips_seen": pa.schema(
        [
            ("service_date", pa.date32()),
            ("trip_id", pa.string()),
            ("route_id", pa.string()),
            ("pings", pa.int64()),
            ("first_ping", pa.timestamp("s", tz="UTC")),
            ("last_ping", pa.timestamp("s", tz="UTC")),
        ]
    ),
    "trip_statuses": pa.schema(
        [
            ("service_date", pa.date32()),
            ("trip_id", pa.string()),
            ("route_id", pa.string()),
            ("ever_canceled", pa.bool_()),
            ("last_relationship", pa.string()),
            ("last_seen", pa.timestamp("s", tz="UTC")),
        ]
    ),
    "polls": pa.schema(
        [
            ("service_date", pa.date32()),
            ("feed", pa.string()),
            ("polled_at", pa.timestamp("s", tz="UTC")),
            ("feed_ts", pa.timestamp("s", tz="UTC")),
            ("records", pa.int64()),  # vehicles on a trip, or trip updates; null if the file was unreadable
        ]
    ),
}


def _window(service_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(service_date, time(0), TZ)
    end = datetime.combine(service_date + timedelta(days=1), time(WINDOW_END_HOUR_NEXT_DAY), TZ)
    return start.astimezone(UTC), end.astimezone(UTC)


def _polled_at(key: str) -> datetime:
    return datetime.strptime(key.rsplit("/", 1)[1].removesuffix(".pb.gz"), "%Y%m%dT%H%M%SZ").replace(
        tzinfo=UTC
    )


def list_raw_keys(s3, bucket: str, feed: str, service_date: date) -> list[str]:
    start, end = _window(service_date)
    keys = []
    hour = start.replace(minute=0, second=0)
    paginator = s3.get_paginator("list_objects_v2")
    while hour < end:
        prefix = f"raw/feed={feed}/dt={hour:%Y-%m-%d}/hour={hour:%H}/"
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys += [o["Key"] for o in page.get("Contents", []) if start <= _polled_at(o["Key"]) < end]
        hour += timedelta(hours=1)
    return sorted(keys)


def _read(s3, bucket: str, keys: list[str], parser) -> Iterator[tuple[str, int | None, list]]:
    """Yield (key, feed header time, records) per object. An object that won't unzip or decode is
    logged and yields no records and no header time, so it counts as a missed poll instead of failing
    the day. A failed download still raises: the object may be fine."""
    skipped = 0
    for key in keys:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        try:
            blob = gzip.decompress(body)
            if not blob:
                raise EOFError  # an empty object unzips and decodes without an error
            ts, records = header_timestamp(blob), parser(blob)
        except (gzip.BadGzipFile, EOFError, zlib.error, DecodeError) as e:
            print(f"skipping unreadable object {key}: {type(e).__name__}")
            skipped += 1
            ts, records = None, []
        yield key, ts, records
    if skipped:
        print(f"skipped {skipped} of {len(keys)} objects")


def _date_of(start_date: str | None, ts: int) -> date:
    if start_date:
        return datetime.strptime(start_date, "%Y%m%d").date()
    return datetime.fromtimestamp(ts, TZ).date()


def _write(rows: list[dict], name: str, out_dir: Path) -> Path:
    path = out_dir / f"{name}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMAS[name]), path)
    return path


def _utc(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC)


def static_version_for(
    versions: list[str], service_date: date, covers_day: Callable[[str], bool]
) -> str | None:
    """The schedule in effect on the day, by the same rule as dbt's int_static_version: the newest
    version fetched on or before the day (versions start with their fetch date) whose calendar covers
    it. Falls back to the newest fetched on or before the day, then to the oldest version."""
    if not versions:
        return None
    fetched = sorted((v for v in versions if v[:8] <= f"{service_date:%Y%m%d}"), reverse=True)
    for version in fetched:
        if covers_day(version):
            return version
    fallback = fetched[0] if fetched else min(versions)
    print(f"no static schedule fetched by {service_date} covers it: using {fallback}")
    return fallback


# What reading a damaged zip raises. A failed download is not in this list: that one fails the day.
_UNREADABLE_ZIP = (zipfile.BadZipFile, KeyError, ValueError, EOFError, zlib.error)


def _label(record) -> Label:
    return record.trip_id, record.route_id, record.start_time


def _read_schedule(
    s3, bucket: str, service_date: date, labels: set[Label]
) -> tuple[dict[Label, str], dict[str, TripGeometry]]:
    """What the day's static schedule says about the trips seen in the feeds: today's trip_id for each
    label that uses an id from the schedule before it (see reissued_trips), and the geometry of each
    trip, by today's id."""

    @lru_cache(maxsize=2)  # the day's version and the one before it
    def download(version: str) -> bytes:
        return s3.get_object(Bucket=bucket, Key=f"static/version={version}/gtfs.zip")["Body"].read()

    unreadable: set[str] = set()

    def covers_day(version: str) -> bool:
        data = download(version)
        try:
            check_calendar(data)
            return covers(data, service_date)
        except _UNREADABLE_ZIP:
            print(f"static schedule {version} is unreadable: using an older one")
            unreadable.add(version)
            return False

    versions = _static_versions(s3, bucket) if labels else []

    def renamed_since_the_schedule_before(version: str) -> dict[Label, str]:
        """Compares with the newest older schedule that covers the day. The day still loads without
        this, so a damaged file only means the ids are left as they are."""
        ids = {trip_id for trip_id, _, _ in labels}
        try:
            for older in sorted((v for v in versions if v < version and v not in unreadable), reverse=True):
                if covers_day(older):
                    previous = scheduled_trips(download(older), service_date, ids)
                    today = scheduled_trips(download(version), service_date) if previous else {}
                    return reissued_trips(labels, previous, today)
        except (*_UNREADABLE_ZIP, TypeError, csv.Error) as e:  # the last two: a row or field cut short
            print(f"could not compare {version} with the schedule before it: {type(e).__name__}")
        return {}

    # An unreadable version was never loaded into BigQuery (daily skips it), so dbt measures the day
    # against an older schedule. Do the same here, so arrivals and dbt agree. If that older schedule
    # doesn't match the day's trips, dbt's trip match rates withhold the ghost and cancellation shares.
    while True:
        version = static_version_for([v for v in versions if v not in unreadable], service_date, covers_day)
        if version is None:
            print("no trips seen or no readable static schedule available: no arrivals can be inferred")
            return {}, {}
        if version in unreadable:  # found while choosing, and picked anyway as the last resort
            continue
        data = download(version)
        renamed = renamed_since_the_schedule_before(version)
        try:
            check_calendar(data)
            trip_ids = {renamed.get(label, label[0]) for label in labels}
            return renamed, load_trip_geometries(data, trip_ids)
        except _UNREADABLE_ZIP:
            print(f"static schedule {version} is unreadable: using an older one")
            unreadable.add(version)


def build_day(s3, bucket: str, service_date: date, out_dir: Path) -> dict[str, Path]:
    vp_keys = list_raw_keys(s3, bucket, VP_FEED, service_date)
    tu_keys = list_raw_keys(s3, bucket, TU_FEED, service_date)

    feed_ts: dict[str, int | None] = {}
    counts: dict[str, int | None] = {}
    pings = []
    for key, ts, records in _read(s3, bucket, vp_keys, parse_vehicle_positions):
        feed_ts[key] = ts
        counts[key] = len(records) if ts else None
        pings += records
    pings = [p for p in pings if _date_of(p.start_date, p.ts) == service_date]

    # The latest status of each trip, as the feed names it. Trips get today's ids further down.
    updates: dict[Label, dict] = {}
    for key, ts, records in _read(s3, bucket, tu_keys, parse_trip_updates):
        feed_ts[key] = ts
        counts[key] = len(records) if ts else None
        for s in records:
            if _date_of(s.start_date, s.ts) != service_date:
                continue
            row = updates.setdefault(
                _label(s),
                {
                    "service_date": service_date,
                    "trip_id": s.trip_id,
                    "route_id": s.route_id,
                    "ever_canceled": False,
                    "last_relationship": s.schedule_relationship,
                    "last_seen": _utc(s.ts),
                },
            )
            row["ever_canceled"] |= s.schedule_relationship == "CANCELED"
            if _utc(s.ts) >= row["last_seen"]:
                row["last_relationship"], row["last_seen"] = s.schedule_relationship, _utc(s.ts)

    labels = {_label(p) for p in pings} | set(updates)
    renamed, geometries = _read_schedule(s3, bucket, service_date, labels)
    if renamed:
        n = len(set(renamed.values()))
        print(f"{n} {'trip' if n == 1 else 'trips'} on {service_date} used an id from the previous schedule")
        pings = [replace(p, trip_id=renamed.get(_label(p), p.trip_id)) for p in pings]
    positions = [
        {**asdict(p), "service_date": service_date, "stop_sequence": p.stop_sequence, "ts": _utc(p.ts)}
        for p in {(p.vehicle_id, p.ts, p.trip_id): p for p in pings}.values()
    ]

    seen: dict[str, dict] = {}
    for p in sorted({(p.vehicle_id, p.ts, p.trip_id): p for p in pings}.values(), key=lambda p: p.ts):
        row = seen.setdefault(
            p.trip_id,
            {"service_date": service_date, "trip_id": p.trip_id, "route_id": p.route_id, "pings": 0,
             "first_ping": _utc(p.ts), "last_ping": _utc(p.ts)},
        )  # fmt: skip
        row["pings"] += 1
        row["last_ping"] = _utc(p.ts)
    # One arrival per trip and stop: a trip whose pings disagree on start_date is grouped twice.
    earliest: dict[tuple[str, int], dict] = {}
    for a in infer_arrivals(pings, geometries):
        if a.service_date != service_date:
            continue
        key = (a.trip_id, a.stop_sequence)
        if key not in earliest or a.arrived_at < earliest[key]["arrived_at"].timestamp():
            earliest[key] = {**asdict(a), "arrived_at": _utc(a.arrived_at)}
    arrivals = sorted(earliest.values(), key=lambda a: (a["trip_id"], a["stop_sequence"]))

    latest: dict[str, dict] = {}
    for label, row in updates.items():
        trip_id = renamed.get(label, row["trip_id"])
        kept = latest.setdefault(trip_id, row | {"trip_id": trip_id})
        kept["ever_canceled"] |= row["ever_canceled"]
        if row["last_seen"] >= kept["last_seen"]:
            kept["last_relationship"], kept["last_seen"] = row["last_relationship"], row["last_seen"]

    # Up to 06:00 the next day, like everything else here, so that an outage after midnight is known on
    # the first morning. All under this service date: missed_dates reads any row as "that day is loaded".
    # The next day has the same early polls again, so dbt goes by polled_at and counts each one once.
    polls = [
        {
            "service_date": service_date,
            "feed": feed,
            "polled_at": _polled_at(k),
            "feed_ts": _utc(feed_ts[k]) if feed_ts.get(k) else None,
            "records": counts[k],
        }
        for feed, keys in ((VP_FEED, vp_keys), (TU_FEED, tu_keys))
        for k in keys
    ]

    return {
        "positions": _write(positions, "positions", out_dir),
        "arrivals": _write(arrivals, "arrivals", out_dir),
        "trips_seen": _write(list(seen.values()), "trips_seen", out_dir),
        "trip_statuses": _write(list(latest.values()), "trip_statuses", out_dir),
        "polls": _write(polls, "polls", out_dir),  # last: its rows mark the day as loaded
    }


def _static_versions(s3, bucket: str) -> list[str]:
    # Paginated: one listing call stops at 1,000 versions, and the newest would silently go missing.
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix="static/version=", Delimiter="/"
    )
    return sorted(
        p["Prefix"].split("=", 1)[1].rstrip("/") for page in pages for p in page.get("CommonPrefixes", [])
    )


def load_new_static_versions(s3, bucket: str, client, dataset: str) -> tuple[list[str], list[str]]:
    """Load static schedule versions BigQuery doesn't have yet. Only those are downloaded.
    Returns (loaded, skipped). A version whose zip is unreadable is logged and skipped, and is not
    recorded as loaded, so every run retries it. Download and BigQuery errors still raise."""
    from transit import bq

    loaded = bq.loaded_versions(client, dataset)
    new = [v for v in _static_versions(s3, bucket) if v not in loaded]
    done, skipped = [], []
    for version in new:
        zip_bytes = s3.get_object(Bucket=bucket, Key=f"static/version={version}/gtfs.zip")["Body"].read()
        try:
            bq.load_static_version(client, dataset, zip_bytes, version)
        except bq.BadStaticVersion as e:
            print(f"skipping unreadable static schedule version {e}")
            skipped.append(version)
        else:
            done.append(version)
    return done, skipped


def _first_raw_date(s3, bucket: str) -> date | None:
    """The Ottawa date of the oldest raw object. Keys sort by time, so one key per feed is enough."""
    firsts = [
        _polled_at(o["Key"]).astimezone(TZ).date()
        for feed in (VP_FEED, TU_FEED)
        for o in s3.list_objects_v2(Bucket=bucket, Prefix=f"raw/feed={feed}/", MaxKeys=1).get("Contents", [])
    ]
    return min(firsts, default=None)


def missed_dates(s3, bucket: str, client, dataset: str, yesterday: date) -> list[date]:
    """The service dates before yesterday, within the lookback, that have raw data to load but no
    rows in raw.polls. Polls are the last table loaded, so a day that failed halfway is also missed."""
    from google.api_core.exceptions import NotFound

    first = _first_raw_date(s3, bucket)
    days = [yesterday - timedelta(days=n) for n in range(LOOKBACK_DAYS - 1, 0, -1)]
    days = [d for d in days if first and d >= first]
    if not days:
        return []
    try:
        rows = client.query(
            f"select distinct service_date from `{dataset}.polls` "
            f"where service_date between '{days[0]}' and '{days[-1]}'"
        ).result()
    except NotFound:  # nothing was ever loaded
        return days
    loaded = {r["service_date"] for r in rows}
    return [d for d in days if d not in loaded]


def load_day(s3, bucket: str, client, dataset: str, service_date: date) -> None:
    from transit import bq

    with tempfile.TemporaryDirectory() as tmp:
        for name, path in build_day(s3, bucket, service_date, Path(tmp)).items():
            bq.load_partition(
                client,
                f"{dataset}.{name}",
                path,
                service_date,
                expire_after_days=PARTITION_EXPIRY_DAYS.get(name),
            )
            print(f"loaded {name} for {service_date}: {pq.read_metadata(path).num_rows} rows")


def _exit_if_flagged(failed: list, skipped_versions: list[str], yesterday_failed: bool) -> None:
    """Exit nonzero if anything failed or was skipped. Code 3 means yesterday did load, so the
    workflow publishes before failing the run."""
    if skipped_versions:
        print(f"static schedule versions skipped: {', '.join(skipped_versions)}")
    if failed:
        print(f"failed: {', '.join(map(str, failed))}")
    if failed or skipped_versions:
        sys.exit(1 if yesterday_failed else EXIT_MISSED_DAY_FAILED)


def load_yesterday_and_missed(
    s3, bucket: str, client, dataset: str, skipped_versions: list[str] = ()
) -> None:
    """Try every day even if one fails, then exit with an error if any did, or a version was skipped."""
    yesterday = datetime.now(TZ).date() - timedelta(days=1)
    failed = []
    try:
        missed = missed_dates(s3, bucket, client, dataset, yesterday)
    except Exception:  # noqa: BLE001 - yesterday must still load; the run fails at the end
        traceback.print_exc()
        missed, failed = [], ["check for missed days"]
    for day in [yesterday, *missed]:
        try:
            load_day(s3, bucket, client, dataset, day)
        except Exception:  # noqa: BLE001 - the other days must still load
            traceback.print_exc()
            failed.append(day)
    _exit_if_flagged(failed, list(skipped_versions), yesterday in failed)


def main(argv: list[str] | None = None) -> None:
    from google.cloud import bigquery

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args(argv)

    bucket = os.environ["RAW_BUCKET"]
    dataset = f"{os.environ['BQ_PROJECT']}.{os.environ.get('BQ_RAW_DATASET', 'raw')}"
    s3, client = boto3.client("s3"), bigquery.Client(project=os.environ["BQ_PROJECT"])

    loaded, skipped = load_new_static_versions(s3, bucket, client, dataset)
    for version in loaded:
        print(f"loaded static version {version}")

    if args.date:
        load_day(s3, bucket, client, dataset, args.date)
        _exit_if_flagged([], skipped, False)
    else:
        load_yesterday_and_missed(s3, bucket, client, dataset, skipped)


if __name__ == "__main__":
    main()
