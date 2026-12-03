import gzip
import io
import zipfile
from datetime import UTC, date, datetime

import boto3
import pyarrow.parquet as pq
import pytest
from moto import mock_aws

from tests.feedgen import trip_update_feed, vehicle_feed
from transit import bq, daily
from transit.collector import raw_key

BUCKET = "raw-bucket"
DAY = date(2026, 12, 3)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def put(s3, feed, polled_at, blob):
    s3.put_object(Bucket=BUCKET, Key=raw_key(feed, polled_at), Body=gzip.compress(blob))


def vp(ts, seq, stop, status, start="20261203", trip="t1"):
    return vehicle_feed(
        [
            {
                "vehicle_id": "v1",
                "trip_id": trip,
                "route_id": "95",
                "start_date": start,
                "stop_id": stop,
                "seq": seq,
                "status": status,
                "ts": int(ts.timestamp()),
            }
        ]
    )


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    with mock_aws():
        client = boto3.client("s3")
        client.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ca-central-1"})
        yield client


def test_window_runs_from_midnight_to_six_next_day_ottawa(s3):
    inside = [utc(2026, 12, 3, 5, 0), utc(2026, 12, 4, 10, 59)]  # 00:00 Dec 3 and 05:59 Dec 4 Ottawa
    outside = [utc(2026, 12, 3, 4, 59), utc(2026, 12, 4, 11, 0)]
    for t in inside + outside:
        put(s3, "vehicle_positions", t, b"x")
    keys = daily.list_raw_keys(s3, BUCKET, "vehicle_positions", DAY)
    assert keys == [raw_key("vehicle_positions", t) for t in inside]


def test_build_day_writes_tables_for_the_service_date_only(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)  # 19:00 Dec 3 Ottawa
    put(s3, "vehicle_positions", t, vp(t, 1, "a", "STOPPED_AT"))
    t2 = utc(2026, 12, 4, 6, 0)  # 01:00 Dec 4 Ottawa, still the Dec 3 trip
    put(s3, "vehicle_positions", t2, vp(t2, 2, "b", "STOPPED_AT"))
    t3 = utc(2026, 12, 4, 10, 0)  # 05:00 Dec 4, a Dec 4 trip: excluded
    put(s3, "vehicle_positions", t3, vp(t3, 1, "a", "STOPPED_AT", start="20261204", trip="t9"))
    put(
        s3,
        "trip_updates",
        t,
        trip_update_feed(
            [{"trip_id": "t5", "route_id": "6", "start_date": "20261203", "relationship": "CANCELED"}],
            header_ts=int(t.timestamp()),
        ),
    )

    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)

    arrivals = pq.read_table(paths["arrivals"]).to_pylist()
    assert [(a["trip_id"], a["stop_id"], a["service_date"]) for a in arrivals] == [
        ("t1", "a", DAY),
        ("t1", "b", DAY),
    ]
    positions = pq.read_table(paths["positions"]).to_pylist()
    assert {p["trip_id"] for p in positions} == {"t1"}
    statuses = pq.read_table(paths["trip_statuses"]).to_pylist()
    assert [(s["trip_id"], s["ever_canceled"]) for s in statuses] == [("t5", True)]
    polls = pq.read_table(paths["polls"]).to_pylist()
    assert sorted((p["feed"], p["service_date"]) for p in polls) == [
        ("trip_updates", DAY),
        ("vehicle_positions", DAY),
    ]  # polls belong to the Ottawa calendar date: the 01:00 Dec 4 poll counts toward Dec 4


def test_build_day_with_no_data_writes_empty_tables(s3, tmp_path):
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert all(pq.read_table(p).num_rows == 0 for p in paths.values())


class FakeJob:
    def result(self):
        return self


class FakeClient:
    project = "proj"

    def __init__(self, loaded=()):
        self.loads = []
        self.loaded = set(loaded)

    def load_table_from_file(self, f, destination, job_config):
        self.loads.append((destination, job_config.write_disposition, f.read()[:4]))
        return FakeJob()

    def query(self, sql, job_config=None):
        class Q:
            def result(_):
                return [{"feed_version": v} for v in self.loaded]

        return Q()


def test_load_partition_truncates_one_day(tmp_path):
    path = tmp_path / "a.parquet"
    path.write_bytes(b"PAR1data")
    client = FakeClient()
    bq.load_partition(client, "proj.raw.arrivals", path, DAY)
    assert client.loads == [("proj.raw.arrivals$20261203", "WRITE_TRUNCATE", b"PAR1")]


def gtfs_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("routes.txt", "route_id,route_short_name\n95,95\n")
        z.writestr("trips.txt", "route_id,service_id,trip_id\n95,wk,t1\n")
        z.writestr(
            "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt1,25:10:00,25:10:00,a,1\n",
        )
        z.writestr(
            "calendar.txt",
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nwk,1,1,1,1,1,0,0,20261101,20270101\n",
        )
    return buf.getvalue()


def test_load_static_version_appends_each_file_with_version():
    client = FakeClient()
    assert bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234") is True
    tables = sorted(d for d, *_ in client.loads)
    assert tables == [
        "proj.raw.static_calendar",
        "proj.raw.static_routes",
        "proj.raw.static_stop_times",
        "proj.raw.static_trips",
        "proj.raw.static_versions",
    ]
    assert {w for _, w, _ in client.loads} == {"WRITE_APPEND"}


def test_load_static_version_skips_loaded_version():
    client = FakeClient(loaded={"20261203-abcd1234"})
    assert bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234") is False
    assert client.loads == []


def test_load_partition_can_expire_old_partitions(tmp_path):
    path = tmp_path / "p.parquet"
    path.write_bytes(b"PAR1data")
    seen = {}

    class Client(FakeClient):
        def load_table_from_file(self, f, destination, job_config):
            seen["expiration_ms"] = job_config.time_partitioning.expiration_ms
            return FakeJob()

    bq.load_partition(Client(), "proj.raw.positions", path, DAY, expire_after_days=60)
    assert seen["expiration_ms"] == 60 * 24 * 3600 * 1000


def test_positions_partitions_expire_but_arrivals_are_kept():
    assert daily.PARTITION_EXPIRY_DAYS == {"positions": 60}


def test_undecodable_object_is_skipped_and_its_poll_is_not_fresh(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, b"\xff\xff not protobuf")
    t2 = utc(2026, 12, 4, 0, 1)
    put(s3, "vehicle_positions", t2, vp(t2, 1, "a", "STOPPED_AT"))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    polls = sorted(pq.read_table(paths["polls"]).to_pylist(), key=lambda p: p["polled_at"])
    assert [p["feed_ts"] is None for p in polls] == [True, False]
    assert pq.read_table(paths["arrivals"]).num_rows == 1


def test_polls_record_the_feed_header_time(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, vehicle_feed([], header_ts=int(t.timestamp()) - 600))
    (poll,) = pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["polls"]).to_pylist()
    assert poll["feed_ts"] == utc(2026, 12, 3, 23, 50)


def test_arrivals_are_unique_per_trip_and_stop(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, vp(t, 1, "a", "STOPPED_AT", start="20261203"))
    t2 = utc(2026, 12, 4, 0, 1)  # same trip, feed dropped start_date on this ping
    put(s3, "vehicle_positions", t2, vp(t2, 1, "a", "STOPPED_AT", start=None))
    arrivals = pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["arrivals"]).to_pylist()
    assert [(a["trip_id"], a["stop_sequence"], a["arrived_at"]) for a in arrivals] == [("t1", 1, t)]


class RecordingClient(FakeClient):
    def __init__(self, loaded=()):
        super().__init__(loaded)
        self.sql = []

    def query(self, sql, job_config=None):
        self.sql.append(sql)
        return super().query(sql, job_config)


def test_static_reload_deletes_partial_rows_first():
    client = RecordingClient()
    bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234")
    deletes = [s for s in client.sql if s.startswith("delete")]
    assert len(deletes) == len(bq.STATIC_FILES)
    assert all("20261203-abcd1234" in s for s in deletes)


def test_only_unloaded_static_versions_are_downloaded(s3):
    for v in ("20261201-aaaaaaaa", "20261203-bbbbbbbb"):
        s3.put_object(Bucket=BUCKET, Key=f"static/version={v}/gtfs.zip", Body=gtfs_zip())
    client = RecordingClient(loaded={"20261201-aaaaaaaa"})
    assert daily.load_new_static_versions(s3, BUCKET, client, "proj.raw") == ["20261203-bbbbbbbb"]
