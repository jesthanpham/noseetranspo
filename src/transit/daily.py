"""Daily batch: turn one service day's raw feed objects in S3 into Parquet tables and load them
into BigQuery.

Run: python -m transit.daily [--date YYYY-MM-DD]   (default: yesterday, Ottawa time)
"""

import argparse
import gzip
import os
import tempfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from google.protobuf.message import DecodeError

from transit.arrivals import infer_arrivals
from transit.config import TZ
from transit.parse import header_timestamp, parse_trip_updates, parse_vehicle_positions
from transit.static import covers, load_trip_geometries

VP_FEED, TU_FEED = "vehicle_positions", "trip_updates"
WINDOW_END_HOUR_NEXT_DAY = 6  # trips that started on the service date can run past midnight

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


def _geometries(s3, bucket: str, service_date: date, trip_ids: set[str]):
    @lru_cache(maxsize=1)  # the version that covers the day is the last one downloaded
    def download(version: str) -> bytes:
        return s3.get_object(Bucket=bucket, Key=f"static/version={version}/gtfs.zip")["Body"].read()

    versions = _static_versions(s3, bucket) if trip_ids else []
    version = static_version_for(versions, service_date, lambda v: covers(download(v), service_date))
    if version is None:
        print("no trips seen or no static schedule available: no arrivals can be inferred")
        return {}
    return load_trip_geometries(download(version), trip_ids)


def build_day(s3, bucket: str, service_date: date, out_dir: Path) -> dict[str, Path]:
    vp_keys = list_raw_keys(s3, bucket, VP_FEED, service_date)
    tu_keys = list_raw_keys(s3, bucket, TU_FEED, service_date)

    feed_ts: dict[str, int | None] = {}
    pings = []
    for key, ts, records in _read(s3, bucket, vp_keys, parse_vehicle_positions):
        feed_ts[key] = ts
        pings += records
    pings = [p for p in pings if _date_of(p.start_date, p.ts) == service_date]
    positions = [
        {**asdict(p), "service_date": service_date, "stop_sequence": p.stop_sequence, "ts": _utc(p.ts)}
        for p in {(p.vehicle_id, p.ts, p.trip_id): p for p in pings}.values()
    ]
    geometries = _geometries(s3, bucket, service_date, {p.trip_id for p in pings})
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
    for key, ts, records in _read(s3, bucket, tu_keys, parse_trip_updates):
        feed_ts[key] = ts
        for s in records:
            if _date_of(s.start_date, s.ts) != service_date:
                continue
            row = latest.setdefault(
                s.trip_id,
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

    polls = [
        {
            "service_date": service_date,
            "feed": feed,
            "polled_at": _polled_at(k),
            "feed_ts": _utc(feed_ts[k]) if feed_ts.get(k) else None,
        }
        for feed, keys in ((VP_FEED, vp_keys), (TU_FEED, tu_keys))
        for k in keys
        if _polled_at(k).astimezone(TZ).date() == service_date
    ]

    return {
        "positions": _write(positions, "positions", out_dir),
        "arrivals": _write(arrivals, "arrivals", out_dir),
        "trips_seen": _write(list(seen.values()), "trips_seen", out_dir),
        "trip_statuses": _write(list(latest.values()), "trip_statuses", out_dir),
        "polls": _write(polls, "polls", out_dir),
    }


def _static_versions(s3, bucket: str) -> list[str]:
    # Paginated: one listing call stops at 1,000 versions, and the newest would silently go missing.
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix="static/version=", Delimiter="/"
    )
    return sorted(
        p["Prefix"].split("=", 1)[1].rstrip("/") for page in pages for p in page.get("CommonPrefixes", [])
    )


def load_new_static_versions(s3, bucket: str, client, dataset: str) -> list[str]:
    """Load static schedule versions BigQuery doesn't have yet. Only those are downloaded."""
    from transit import bq

    loaded = bq.loaded_versions(client, dataset)
    new = [v for v in _static_versions(s3, bucket) if v not in loaded]
    for version in new:
        zip_bytes = s3.get_object(Bucket=bucket, Key=f"static/version={version}/gtfs.zip")["Body"].read()
        bq.load_static_version(client, dataset, zip_bytes, version)
    return new


def main(argv: list[str] | None = None) -> None:
    from google.cloud import bigquery

    from transit import bq

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date", type=date.fromisoformat, default=datetime.now(TZ).date() - timedelta(days=1)
    )
    args = parser.parse_args(argv)

    bucket = os.environ["RAW_BUCKET"]
    dataset = f"{os.environ['BQ_PROJECT']}.{os.environ.get('BQ_RAW_DATASET', 'raw')}"
    s3, client = boto3.client("s3"), bigquery.Client(project=os.environ["BQ_PROJECT"])

    for version in load_new_static_versions(s3, bucket, client, dataset):
        print(f"loaded static version {version}")

    with tempfile.TemporaryDirectory() as tmp:
        for name, path in build_day(s3, bucket, args.date, Path(tmp)).items():
            bq.load_partition(
                client,
                f"{dataset}.{name}",
                path,
                args.date,
                expire_after_days=PARTITION_EXPIRY_DAYS.get(name),
            )
            print(f"loaded {name} for {args.date}: {pq.read_metadata(path).num_rows} rows")


if __name__ == "__main__":
    main()
