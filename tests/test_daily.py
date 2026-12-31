import gzip
import io
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import boto3
import pyarrow.parquet as pq
import pytest
from google.api_core.exceptions import NotFound
from google.cloud import bigquery
from moto import mock_aws

from tests.feedgen import trip_update_feed, vehicle_feed
from tests.test_arrivals import at
from tests.test_static import zip_of
from transit import bq, daily
from transit.collector import raw_key
from transit.config import TZ

BUCKET = "raw-bucket"
DAY = date(2026, 12, 3)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def put(s3, feed, polled_at, blob):
    s3.put_object(Bucket=BUCKET, Key=raw_key(feed, polled_at), Body=gzip.compress(blob))


def vp(ts, north_m, start="20261203", trip="t1"):
    lat, lon = at(north_m)
    return vehicle_feed(
        [
            {
                "vehicle_id": "v1",
                "trip_id": trip,
                "route_id": "95",
                "start_date": start,
                "lat": lat,
                "lon": lon,
                "ts": int(ts.timestamp()),
            }
        ]
    )


def geo_zip(extra=None):
    """One 3 km straight route with stops at 0, 500 and 1500 m, used by trips t1 and t9."""
    pts = "".join(f"s1,{at(m)[0]},{at(m)[1]},{i}\n" for i, m in enumerate((0, 3000)))
    stops = "".join(f"{sid},{at(m)[0]},{at(m)[1]}\n" for sid, m in (("a", 0), ("b", 500), ("c", 1500)))
    return zip_of(
        {
            "trips.txt": "route_id,service_id,trip_id,shape_id\n95,wk,t1,s1\n95,wk,t9,s1\n",
            "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n" + pts,
            "stops.txt": "stop_id,stop_lat,stop_lon\n" + stops,
            "stop_times.txt": "trip_id,stop_id,stop_sequence\nt1,a,1\nt1,b,2\nt1,c,3\nt9,a,1\nt9,b,2\n",
            **(extra or {}),
        }
    )


def put_static(s3, version="20261201-aaaaaaaa", body=None):
    s3.put_object(Bucket=BUCKET, Key=f"static/version={version}/gtfs.zip", Body=body or geo_zip())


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
    put_static(s3)
    put(s3, "vehicle_positions", t, vp(t, 400))
    t1b = utc(2026, 12, 4, 0, 1)
    put(s3, "vehicle_positions", t1b, vp(t1b, 600))
    t2 = utc(2026, 12, 4, 6, 0)  # 01:00 Dec 4 Ottawa, still the Dec 3 trip
    put(s3, "vehicle_positions", t2, vp(t2, 1400))
    t2b = utc(2026, 12, 4, 6, 1)
    put(s3, "vehicle_positions", t2b, vp(t2b, 1600))
    t3 = utc(2026, 12, 4, 10, 0)  # 05:00 Dec 4, a Dec 4 trip: excluded
    put(s3, "vehicle_positions", t3, vp(t3, 400, start="20261204", trip="t9"))
    t3b = utc(2026, 12, 4, 10, 1)
    put(s3, "vehicle_positions", t3b, vp(t3b, 600, start="20261204", trip="t9"))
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
    assert [(a["trip_id"], a["stop_id"], a["service_date"], a["method"]) for a in arrivals] == [
        ("t1", "b", DAY, "interpolated"),
        ("t1", "c", DAY, "interpolated"),
    ]
    assert [a["arrived_at"] for a in arrivals] == [t + timedelta(seconds=30), t2 + timedelta(seconds=30)]
    positions = pq.read_table(paths["positions"]).to_pylist()
    assert {p["trip_id"] for p in positions} == {"t1"}
    statuses = pq.read_table(paths["trip_statuses"]).to_pylist()
    assert [(s["trip_id"], s["ever_canceled"]) for s in statuses] == [("t5", True)]
    polls = pq.read_table(paths["polls"]).to_pylist()
    assert {p["service_date"] for p in polls} == {DAY}
    assert sorted((p["feed"], p["polled_at"]) for p in polls) == [
        ("trip_updates", t),
        *(("vehicle_positions", at) for at in (t, t1b, t2, t2b, t3, t3b)),
    ]  # up to 06:00 the next day, so an outage after midnight shows on the first morning


def test_polls_count_what_each_feed_had(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    bus = {"vehicle_id": "v1", "trip_id": "t1", "start_date": "20261203", "ts": int(t.timestamp())}
    parked = {"vehicle_id": "v3", "ts": int(t.timestamp())}  # on no trip, so it says nothing about one
    feeds = [[bus, bus | {"vehicle_id": "v2"}, parked], [], [bus | {"start_date": "20261204"}]]
    for minute, vehicles in enumerate(feeds):
        put(s3, "vehicle_positions", t + timedelta(minutes=minute), vehicle_feed(vehicles))
    put(s3, "vehicle_positions", t + timedelta(minutes=3), b"\xff\xff not protobuf")
    put(s3, "trip_updates", t + timedelta(minutes=4), trip_update_feed([{"trip_id": "t1"}]))
    put(s3, "trip_updates", t + timedelta(minutes=5), trip_update_feed([]))
    polls = pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["polls"]).to_pylist()
    polls.sort(key=lambda p: p["polled_at"])
    # Counted per poll, whatever day the trips belong to. Not known for the unreadable file.
    assert [p["records"] for p in polls] == [2, 0, 1, None, 1, 0]


def test_a_missed_day_is_still_found_after_the_day_before_it_was_loaded(s3, run):
    # Dec 3's polls run to 06:00 on Dec 4. They must not make Dec 4 look loaded.
    for day in (3, 4, 5):
        for hour in (7, 17):  # 02:00 and 12:00 Ottawa
            t = utc(2026, 12, day, hour)
            put(s3, "vehicle_positions", t, vehicle_feed([], header_ts=int(t.timestamp())))
    warehouse = Warehouse()
    run(warehouse, "--date", "2026-12-03")
    assert warehouse.polls == set(dec(3))
    run(warehouse)
    assert warehouse.loaded == dec(3, 5, 4)


def test_build_day_with_no_data_writes_empty_tables(s3, tmp_path):
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert all(pq.read_table(p).num_rows == 0 for p in paths.values())


class FakeJob:
    def result(self):
        return self


class FakeClient:
    project = "proj"
    partitioned = True  # raw.static_stop_times and static_trips, as get_table finds them

    def __init__(self, loaded=()):
        self.loads = []
        self.partitions = {}  # table: the column a load partitions it by
        self.loaded = set(loaded)

    def load_table_from_file(self, f, destination, job_config):
        body = f.read()
        self.loads.append((destination, job_config.write_disposition, body[:4]))
        if job_config.time_partitioning:
            self.partitions[destination] = job_config.time_partitioning.field
        if destination.endswith(".static_stop_times"):
            self.stop_times = pq.read_table(io.BytesIO(body)).to_pylist()
        return FakeJob()

    def get_table(self, table_id):
        if self.partitioned is None:
            raise NotFound(table_id)
        field = "fetched_date" if self.partitioned else None
        return type("T", (), {"time_partitioning": field and bigquery.TimePartitioning(field=field)})()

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


@pytest.mark.parametrize("partitioned", [True, None], ids=["partitioned", "not created yet"])
def test_big_static_tables_are_partitioned_by_fetch_date(partitioned):
    client = RecordingClient()
    client.partitioned = partitioned
    bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234")
    big = {"proj.raw.static_stop_times", "proj.raw.static_trips"}
    assert client.partitions == dict.fromkeys(big, "fetched_date")
    assert [r["fetched_date"] for r in client.stop_times] == [DAY]
    # The clean-up before a load must not read every version. Null: rows an older loader left behind.
    pruned = {
        q.split("`")[1] for q in client.sql if "(fetched_date = '2026-12-03' or fetched_date is null)" in q
    }
    assert pruned == big


def test_a_table_that_is_not_partitioned_yet_is_loaded_as_before():
    # Adding the column there would leave it null on every older version.
    client = RecordingClient()
    client.partitioned = False
    bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234")
    assert client.partitions == {}
    assert "fetched_date" not in client.stop_times[0]
    assert not [q for q in client.sql if "fetched_date" in q]


def test_load_static_version_skips_loaded_version():
    client = FakeClient(loaded={"20261203-abcd1234"})
    assert bq.load_static_version(client, "proj.raw", gtfs_zip(), "20261203-abcd1234") is False
    assert client.loads == []


def test_load_partition_accepts_a_new_column(tmp_path):
    # raw.polls got its records column after it had data. BigQuery refuses a new column by default.
    path = tmp_path / "a.parquet"
    path.write_bytes(b"PAR1data")
    seen = {}

    class Client(FakeClient):
        def load_table_from_file(self, f, destination, job_config):
            seen["options"] = job_config.schema_update_options
            return FakeJob()

    bq.load_partition(Client(), "proj.raw.polls", path, DAY)
    assert seen["options"] == ["ALLOW_FIELD_ADDITION"]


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
    put_static(s3)
    t2 = utc(2026, 12, 4, 0, 1)
    put(s3, "vehicle_positions", t2, vp(t2, 400))
    t3 = utc(2026, 12, 4, 0, 2)
    put(s3, "vehicle_positions", t3, vp(t3, 600))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    polls = sorted(pq.read_table(paths["polls"]).to_pylist(), key=lambda p: p["polled_at"])
    assert [p["feed_ts"] is None for p in polls] == [True, False, False]
    assert pq.read_table(paths["arrivals"]).num_rows == 1


def test_corrupt_gzip_objects_are_skipped_logged_and_counted_as_missed_polls(s3, tmp_path, capsys):
    good, t = gzip.compress(vp(utc(2026, 12, 4, 0, 3), 400)), utc(2026, 12, 4, 0, 0)
    damaged = bytearray(good)
    damaged[10] = 0xFF  # an invalid deflate block behind a valid gzip header
    bodies = [b"not gzip", good[:-12], bytes(damaged), b"", good]
    keys = [raw_key("vehicle_positions", t + timedelta(minutes=i)) for i in range(len(bodies))]
    for key, body in zip(keys, bodies):
        s3.put_object(Bucket=BUCKET, Key=key, Body=body)
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    polls = sorted(pq.read_table(paths["polls"]).to_pylist(), key=lambda p: p["polled_at"])
    assert [p["feed_ts"] is None for p in polls] == [True, True, True, True, False]
    assert pq.read_table(paths["positions"]).num_rows == 1
    out = capsys.readouterr().out
    assert [k in out for k in keys] == [True, True, True, True, False]
    assert "skipped 4 of 5 objects" in out


def test_malformed_start_date_falls_back_to_the_ping_date(s3, tmp_path):
    put_static(s3)
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north, start="2026-12-03"))
    t = utc(2026, 12, 4, 0, 0)
    put(
        s3,
        "trip_updates",
        t,
        trip_update_feed([{"trip_id": "t5", "start_date": "junk", "ts": int(t.timestamp())}]),
    )
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    rows = {name: pq.read_table(path).num_rows for name, path in paths.items()}
    assert (rows["positions"], rows["arrivals"], rows["trip_statuses"]) == (2, 1, 1)


def test_polls_record_the_feed_header_time(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, vehicle_feed([], header_ts=int(t.timestamp()) - 600))
    (poll,) = pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["polls"]).to_pylist()
    assert poll["feed_ts"] == utc(2026, 12, 3, 23, 50)


def test_arrivals_are_unique_per_trip_and_stop(s3, tmp_path):
    put_static(s3)
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north))
        put(s3, "vehicle_positions", t + timedelta(seconds=5), vp(t, north))  # same ping saved twice
    arrivals = pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["arrivals"]).to_pylist()
    assert [(a["trip_id"], a["stop_sequence"]) for a in arrivals] == [("t1", 2)]


def test_uses_the_newest_static_version_that_covers_the_day(capsys):
    versions = ["20261101-aaaaaaaa", "20261202-bbbbbbbb", "20261203-cccccccc", "20261210-dddddddd"]
    # cccccccc was published early (it starts later), dddddddd was fetched after the day.
    covering = {"20261101-aaaaaaaa", "20261202-bbbbbbbb", "20261210-dddddddd"}
    assert daily.static_version_for(versions, DAY, covering.__contains__) == "20261202-bbbbbbbb"
    assert capsys.readouterr().out == ""


def test_static_version_falls_back_like_dbt_when_none_covers_the_day(capsys):
    versions = ["20261101-aaaaaaaa", "20261203-bbbbbbbb", "20261210-cccccccc"]
    # Newest fetched on or before the day, then the oldest.
    assert daily.static_version_for(versions, DAY, lambda v: False) == "20261203-bbbbbbbb"
    assert daily.static_version_for(versions, date(2026, 10, 1), lambda v: True) == "20261101-aaaaaaaa"
    assert capsys.readouterr().out.count("no static schedule") == 2
    assert daily.static_version_for([], DAY, lambda v: True) is None


def test_a_schedule_published_early_is_not_measured_against(s3, tmp_path):
    calendar = "service_id,start_date,end_date\nwk,{},{}\n"
    put_static(s3, "20261101-aaaaaaaa", geo_zip({"calendar.txt": calendar.format(20261101, 20261220)}))
    # The January schedule, already fetched on Dec 2, no longer has trip t1.
    future = {"calendar.txt": calendar.format(20261221, 20270401), "trips.txt": "trip_id,shape_id\nt100,s1\n"}
    put_static(s3, "20261202-bbbbbbbb", geo_zip(future))
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north))
    assert pq.read_table(daily.build_day(s3, BUCKET, DAY, tmp_path)["arrivals"]).num_rows == 1


def test_trips_seen_lists_every_trip_with_pings_even_without_arrivals(s3, tmp_path):
    put_static(s3)
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, vp(t, 400))  # one ping only: no stop can be interpolated
    t2 = utc(2026, 12, 4, 10, 0)  # a Dec 4 trip: not part of this service date
    put(s3, "vehicle_positions", t2, vp(t2, 400, start="20261204", trip="t9"))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert pq.read_table(paths["arrivals"]).num_rows == 0
    (row,) = pq.read_table(paths["trips_seen"]).to_pylist()
    assert (row["service_date"], row["trip_id"], row["route_id"], row["pings"]) == (DAY, "t1", "95", 1)


def test_without_a_static_schedule_there_are_no_arrivals(s3, tmp_path):
    t = utc(2026, 12, 4, 0, 0)
    put(s3, "vehicle_positions", t, vp(t, 400))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert pq.read_table(paths["arrivals"]).num_rows == 0
    assert pq.read_table(paths["positions"]).num_rows == 1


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
    assert daily.load_new_static_versions(s3, BUCKET, client, "proj.raw") == (["20261203-bbbbbbbb"], [])


def test_static_versions_are_listed_past_one_page(s3):
    # S3 returns at most 1,000 prefixes per call; the newest versions sort last and must not be cut.
    versions = [f"2026{i:04d}-aaaaaaaa" for i in range(1001)]
    for v in versions:
        s3.put_object(Bucket=BUCKET, Key=f"static/version={v}/gtfs.zip", Body=b"")
    assert daily._static_versions(s3, BUCKET) == versions


class Warehouse:
    """Remembers which dates raw.polls has rows for, as BigQuery would between runs."""

    def __init__(self, polls=(), polls_exists=True):
        self.polls = set(polls)
        self.polls_exists = polls_exists
        self.loaded = []  # dates, in the order their polls (the last table) were loaded
        self.fail_on = set()
        self.query_fails = False
        self.destinations = []  # every table loaded, partition suffix removed

    def load_table_from_file(self, f, destination, job_config):
        table, _, day = destination.partition("$")
        self.destinations.append(table)
        if day and datetime.strptime(day, "%Y%m%d").date() in self.fail_on:
            raise RuntimeError(f"load of {day} failed")
        if table.endswith(".polls"):
            assert job_config.write_disposition == "WRITE_TRUNCATE"
            rows = pq.read_table(f).to_pylist()
            self.loaded.append(datetime.strptime(day, "%Y%m%d").date())
            self.polls_exists = True
            self.polls |= {r["service_date"] for r in rows}
        return FakeJob()

    get_table = FakeClient.get_table
    partitioned = True

    def query(self, sql, job_config=None):
        if ".polls`" not in sql:
            return FakeClient().query(sql)
        if self.query_fails:
            raise RuntimeError("query failed")
        if not self.polls_exists:
            raise NotFound("raw.polls")
        rows = [{"service_date": d} for d in sorted(self.polls)]
        return type("Q", (), {"result": lambda _: rows})()


@pytest.fixture
def run(s3, monkeypatch):
    """Run the daily command at 07:00 Ottawa on Dec 6, so yesterday is Dec 5."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 6, 7, tzinfo=TZ)

    monkeypatch.setattr(daily, "datetime", Clock)
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    monkeypatch.setenv("BQ_PROJECT", "proj")

    def run(warehouse, *argv):
        monkeypatch.setattr("google.cloud.bigquery.Client", lambda project: warehouse)
        daily.main(list(argv))

    return run


def dec(*days):
    return [date(2026, 12, d) for d in days]


def put_polls(s3, *days):
    for day in days:
        t = utc(2026, 12, day, 17)
        put(s3, "vehicle_positions", t, vehicle_feed([], header_ts=int(t.timestamp())))


def test_a_run_also_loads_missed_days_within_the_dbt_lookback(s3, run):
    put_polls(s3, 1, 2, 3, 4, 5)
    warehouse = Warehouse(polls=dec(1))
    run(warehouse)
    assert warehouse.loaded == dec(5, 3, 4)  # Dec 2 is past the lookback: dbt would not pick it up
    run(warehouse)
    assert warehouse.loaded == dec(5, 3, 4, 5)  # nothing left to recover; yesterday is replaced


def test_dbt_lookback_matches_the_backfill():
    project = (Path(__file__).parent.parent / "dbt/dbt_project.yml").read_text()
    assert f"lookback_days: {daily.LOOKBACK_DAYS}\n" in project


def test_an_explicit_date_loads_only_that_date(s3, run):
    put_polls(s3, 2, 3, 4, 5)
    warehouse = Warehouse()
    run(warehouse, "--date", "2026-12-02")
    assert warehouse.loaded == dec(2)


def test_first_run_stops_at_the_first_raw_data(s3, run):
    t = utc(2026, 12, 5, 2)  # 21:00 Dec 4 Ottawa, although S3 files it under dt=2026-12-05
    put(s3, "vehicle_positions", t, vehicle_feed([], header_ts=int(t.timestamp())))
    warehouse = Warehouse(polls_exists=False)
    run(warehouse)
    assert warehouse.loaded == dec(5, 4)


def test_without_any_raw_data_only_yesterday_is_loaded(run):
    warehouse = Warehouse(polls_exists=False)
    run(warehouse)
    assert warehouse.loaded == dec(5)


def test_a_failed_missed_day_does_not_stop_the_others_but_fails_the_run(s3, run, capsys):
    put_polls(s3, 3, 4, 5)
    warehouse = Warehouse()
    warehouse.fail_on = set(dec(3))
    with pytest.raises(SystemExit) as exit:
        run(warehouse)
    assert exit.value.code == daily.EXIT_MISSED_DAY_FAILED
    assert warehouse.loaded == dec(5, 4)
    assert "load of 20261203 failed" in capsys.readouterr().err


def test_a_failed_missed_day_check_still_loads_yesterday(s3, run):
    put_polls(s3, 4, 5)
    warehouse = Warehouse()
    warehouse.query_fails = True
    with pytest.raises(SystemExit) as exit:
        run(warehouse)
    assert exit.value.code == daily.EXIT_MISSED_DAY_FAILED
    assert warehouse.loaded == dec(5)


def test_a_failed_yesterday_is_an_ordinary_failure(s3, run):
    put_polls(s3, 4, 5)
    warehouse = Warehouse()
    warehouse.fail_on = set(dec(5))
    with pytest.raises(SystemExit) as exit:
        run(warehouse)
    assert exit.value.code == 1
    assert warehouse.loaded == dec(4)


def corrupt_deflate_zip():
    """Opens fine, but reading a member raises zlib.error rather than BadZipFile."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "routes.txt", "route_id,route_short_name\n" + "\n".join(f"{i},{i * 7919}" for i in range(2000))
        )
    data = bytearray(buf.getvalue())
    for i in range(40, 70):
        data[i] ^= 0xFF
    return bytes(data)


BAD_ZIPS = {
    "not a zip": b"not a zip",
    "empty": b"",
    "truncated": gtfs_zip()[:-40],
    "corrupt deflate stream": corrupt_deflate_zip(),
    "undecodable csv": zip_of({"routes.txt": b"route_id\n\xff\xfe\n"}),
    "malformed calendar date": zip_of(
        {"calendar.txt": "service_id,start_date,end_date\nwk,2026-12-01,20261231\n"}
    ),
    "malformed exception date": zip_of({"calendar_dates.txt": "service_id,date,exception_type\nwk,1225,1\n"}),
}


@pytest.mark.parametrize("body", BAD_ZIPS.values(), ids=BAD_ZIPS.keys())
def test_an_unreadable_static_zip_is_rejected_before_anything_is_written(body):
    client = RecordingClient()
    with pytest.raises(bq.BadStaticVersion):
        bq.load_static_version(client, "proj.raw", body, "20261203-abcd1234")
    assert client.loads == [] and not [q for q in client.sql if q.startswith("delete")]


def test_an_unreadable_version_is_skipped_and_the_others_still_load(s3, capsys):
    s3.put_object(Bucket=BUCKET, Key="static/version=20261201-aaaaaaaa/gtfs.zip", Body=b"not a zip")
    s3.put_object(Bucket=BUCKET, Key="static/version=20261203-bbbbbbbb/gtfs.zip", Body=gtfs_zip())
    client = RecordingClient()
    loaded, skipped = daily.load_new_static_versions(s3, BUCKET, client, "proj.raw")
    assert (loaded, skipped) == (["20261203-bbbbbbbb"], ["20261201-aaaaaaaa"])
    assert "20261201-aaaaaaaa" in capsys.readouterr().out
    versions_table = [d for d, *_ in client.loads if d.endswith("static_versions")]
    assert len(versions_table) == 1  # only the good version is recorded as loaded


def test_a_warehouse_outage_while_loading_a_version_still_fails_the_run(s3):
    s3.put_object(Bucket=BUCKET, Key="static/version=20261203-bbbbbbbb/gtfs.zip", Body=gtfs_zip())

    class Down(FakeClient):
        def load_table_from_file(self, f, destination, job_config):
            raise ConnectionError("BigQuery unreachable")

    with pytest.raises(ConnectionError):
        daily.load_new_static_versions(s3, BUCKET, Down(), "proj.raw")


def test_a_bad_static_version_does_not_stop_yesterday_but_flags_the_run(s3, run, capsys):
    put_polls(s3, 4, 5)
    s3.put_object(Bucket=BUCKET, Key="static/version=20261201-aaaaaaaa/gtfs.zip", Body=gtfs_zip())
    s3.put_object(Bucket=BUCKET, Key="static/version=20261202-bbbbbbbb/gtfs.zip", Body=b"not a zip")
    warehouse = Warehouse()
    with pytest.raises(SystemExit) as exit:
        run(warehouse)
    assert exit.value.code == daily.EXIT_MISSED_DAY_FAILED  # published, then the run is marked failed
    assert warehouse.loaded == dec(5, 4)
    assert "static schedule versions skipped: 20261202-bbbbbbbb" in capsys.readouterr().out


def test_a_bad_static_version_does_not_stop_an_explicit_date(s3, run):
    put_polls(s3, 4)
    s3.put_object(Bucket=BUCKET, Key="static/version=20261202-bbbbbbbb/gtfs.zip", Body=b"not a zip")
    warehouse = Warehouse()
    with pytest.raises(SystemExit) as exit:
        run(warehouse, "--date", "2026-12-04")
    assert exit.value.code == daily.EXIT_MISSED_DAY_FAILED
    assert warehouse.loaded == dec(4)


def test_a_failed_yesterday_stays_an_ordinary_failure_when_a_version_was_skipped(s3, run):
    put_polls(s3, 5)
    s3.put_object(Bucket=BUCKET, Key="static/version=20261202-bbbbbbbb/gtfs.zip", Body=b"not a zip")
    warehouse = Warehouse()
    warehouse.fail_on = set(dec(5))
    with pytest.raises(SystemExit) as exit:
        run(warehouse)
    assert exit.value.code == 1


def test_a_clean_run_with_static_versions_does_not_fail(s3, run):
    put_polls(s3, 5)
    s3.put_object(Bucket=BUCKET, Key="static/version=20261201-aaaaaaaa/gtfs.zip", Body=gtfs_zip())
    warehouse = Warehouse()
    run(warehouse)
    assert warehouse.loaded == dec(5)
    assert "proj.raw.static_versions" in warehouse.destinations


def test_a_day_uses_the_older_schedule_when_the_newer_one_is_unreadable(s3, tmp_path, capsys):
    # The same schedule dbt will use: the unreadable version is not in BigQuery, so it falls back too.
    put_static(s3, "20261101-aaaaaaaa")
    put_static(s3, "20261202-bbbbbbbb", body=b"not a zip")
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert pq.read_table(paths["arrivals"]).num_rows == 1
    assert "20261202-bbbbbbbb" in capsys.readouterr().out


@pytest.mark.parametrize("fetched", ["20261202", "20261210"], ids=["before the day", "after the day"])
def test_a_schedule_with_a_malformed_date_is_skipped_like_the_loader_skips_it(s3, tmp_path, capsys, fetched):
    # Every other row and file is fine, and the calendar covers the day. BigQuery never gets this version,
    # so arrivals must not be measured against it either. Fetched after the day, it is only a last resort.
    calendar = "service_id,start_date,end_date\nwk,20261101,20261231\nother,2026-12-01,20261231\n"
    bad = geo_zip({"calendar.txt": calendar})
    put_static(s3, f"{fetched}-bbbbbbbb", bad)
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north))
    with pytest.raises(bq.BadStaticVersion):
        bq.load_static_version(FakeClient(), "proj.raw", bad, f"{fetched}-bbbbbbbb")
    (tmp_path / "alone").mkdir()
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path / "alone")
    assert pq.read_table(paths["arrivals"]).num_rows == 0

    put_static(s3, "20261211-cccccccc" if fetched > "20261203" else "20261101-aaaaaaaa")  # a good one
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert pq.read_table(paths["arrivals"]).num_rows == 1
    assert f"static schedule {fetched}-bbbbbbbb is unreadable" in capsys.readouterr().out


def test_a_day_whose_only_schedule_is_unreadable_has_no_arrivals(s3, tmp_path):
    put_static(s3, "20261202-bbbbbbbb", body=BAD_ZIPS["truncated"])
    for minute, north in ((0, 400), (1, 600)):
        t = utc(2026, 12, 4, 0, minute)
        put(s3, "vehicle_positions", t, vp(t, north))
    paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
    assert pq.read_table(paths["arrivals"]).num_rows == 0
    assert pq.read_table(paths["trips_seen"]).num_rows == 1  # the day still loads


class TestScheduleReplacedDuringService:
    """A new schedule file renumbers the trips, but buses already out keep the old ids."""

    NOON = utc(2026, 12, 3, 17, 0)
    OLD, NEW = "20261201-aaaaaaaa", "20261203-bbbbbbbb"

    def schedule(self, **starts):
        """Trips {id: first departure hour}, each running stops a, b and c in ten minutes."""
        return geo_zip(
            {
                "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
                "start_date,end_date\nwk,1,1,1,1,1,1,1,20261201,20261231\n",
                "trips.txt": "route_id,service_id,trip_id,shape_id,block_id\n"
                + "".join(f"95,wk,{trip},s1,A\n" for trip in starts),
                "stop_times.txt": "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
                + "".join(
                    f"{trip},{stop},{n + 1},{hour}:0{n * 5}:00,{hour}:0{n * 5}:00\n"
                    for trip, hour in starts.items()
                    for n, stop in enumerate("abc")
                ),
            }
        )

    def drive(self, s3, bus, trip, start_time, at_ts):
        """Two positions either side of stop b, a minute apart."""
        for minute, north in enumerate((400, 600)):
            t = at_ts + timedelta(minutes=minute)
            lat, lon = at(north)
            ping = {"vehicle_id": bus, "trip_id": trip, "route_id": "95", "start_date": "20261203"}
            ping |= {"start_time": start_time, "lat": lat, "lon": lon, "ts": int(t.timestamp())}
            put(s3, "vehicle_positions", t, vehicle_feed([ping]))

    def build(self, s3, tmp_path):
        paths = daily.build_day(s3, BUCKET, DAY, tmp_path)
        return {name: pq.read_table(path).to_pylist() for name, path in paths.items()}

    def test_positions_arrivals_and_trips_seen_get_todays_id(self, s3, tmp_path, capsys):
        put_static(s3, self.OLD, self.schedule(old=12))
        put_static(s3, self.NEW, self.schedule(new=12))
        self.drive(s3, "v1", "old", "12:00:00", self.NOON)
        got = self.build(s3, tmp_path)
        assert {p["trip_id"] for p in got["positions"]} == {"new"}
        assert [(t["trip_id"], t["pings"]) for t in got["trips_seen"]] == [("new", 2)]
        assert [(a["trip_id"], a["stop_id"]) for a in got["arrivals"]] == [("new", "b")]
        assert "1 trip" in capsys.readouterr().out

    def test_a_reused_id_is_split_between_the_two_trips_it_named(self, s3, tmp_path):
        put_static(s3, self.OLD, self.schedule(x=12))
        put_static(s3, self.NEW, self.schedule(new=12, x=14))
        self.drive(s3, "v1", "x", "12:00:00", self.NOON)
        self.drive(s3, "v2", "x", "14:00:00", self.NOON + timedelta(hours=2))
        got = self.build(s3, tmp_path)
        assert {(p["vehicle_id"], p["trip_id"]) for p in got["positions"]} == {("v1", "new"), ("v2", "x")}
        assert {t["trip_id"]: t["pings"] for t in got["trips_seen"]} == {"new": 2, "x": 2}
        arrived = {a["trip_id"]: a["arrived_at"] for a in got["arrivals"]}
        assert arrived["x"] - arrived["new"] == timedelta(hours=2)

    def test_a_cancellation_under_the_old_id_is_for_todays_trip(self, s3, tmp_path):
        put_static(s3, self.OLD, self.schedule(x=12))
        put_static(s3, self.NEW, self.schedule(new=12, x=14))
        trip = {"route_id": "95", "start_date": "20261203"}
        for minute, (start, status) in enumerate(
            [("12:00:00", "CANCELED"), ("12:00:00", "SCHEDULED"), ("14:00:00", "SCHEDULED")]
        ):
            t = self.NOON + timedelta(minutes=minute)
            update = trip | {"trip_id": "x", "start_time": start, "relationship": status}
            put(s3, "trip_updates", t, trip_update_feed([update], header_ts=int(t.timestamp())))
        t = self.NOON + timedelta(minutes=5)
        update = trip | {"trip_id": "new", "start_time": "12:00:00", "relationship": "SCHEDULED"}
        put(s3, "trip_updates", t, trip_update_feed([update], header_ts=int(t.timestamp())))
        got = {s["trip_id"]: s for s in self.build(s3, tmp_path)["trip_statuses"]}
        assert {k: s["ever_canceled"] for k, s in got.items()} == {"new": True, "x": False}
        assert (got["new"]["last_relationship"], got["new"]["last_seen"]) == ("SCHEDULED", t)

    def test_a_cancellation_under_the_old_id_counts_after_todays_id_was_seen(self, s3, tmp_path):
        put_static(s3, self.OLD, self.schedule(old=12))
        put_static(s3, self.NEW, self.schedule(new=12))
        for minute, (trip, status) in enumerate([("new", "SCHEDULED"), ("old", "CANCELED")]):
            t = self.NOON + timedelta(minutes=minute)
            update = {"trip_id": trip, "route_id": "95", "start_date": "20261203", "start_time": "12:00:00"}
            feed = trip_update_feed([update | {"relationship": status}], header_ts=int(t.timestamp()))
            put(s3, "trip_updates", t, feed)
        (got,) = self.build(s3, tmp_path)["trip_statuses"]
        assert (got["trip_id"], got["ever_canceled"], got["last_relationship"]) == ("new", True, "CANCELED")

    def test_old_ids_are_read_from_the_newest_older_schedule_that_covers_the_day(self, s3, tmp_path):
        put_static(s3, "20261130-aaaaaaaa", self.schedule(old=9))
        put_static(s3, self.OLD, self.schedule(old=12))
        ended = "calendar.txt", "service_id,start_date,end_date\nwk,20261101,20261202\n"
        put_static(s3, "20261202-cccccccc", geo_zip(dict([ended])))
        put_static(s3, self.NEW, self.schedule(new=12, early=9))
        put_static(s3, "20261204-dddddddd", self.schedule(old=9))  # published after the day
        self.drive(s3, "v1", "old", "12:00:00", self.NOON)
        assert [t["trip_id"] for t in self.build(s3, tmp_path)["trips_seen"]] == ["new"]

    @pytest.mark.parametrize(
        "bad",
        [
            b"not a zip",
            {"stop_times.txt": "trip_id,stop_id,stop_sequence\nold,a\n"},
            {"stop_times.txt": "trip_id,stop_id,stop_sequence\nold,a," + "9" * 200_000 + "\n"},
            {"calendar.txt": "service_id,start_date,end_date\nwk\n"},
            {"trips.txt": "route_id\n95\n"},
        ],
        ids=["not a zip", "short stop_times row", "huge field", "short calendar row", "no trip ids"],
    )
    def test_an_unreadable_old_schedule_leaves_the_ids_alone(self, s3, tmp_path, bad):
        if isinstance(bad, dict):
            calendar = (
                "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date"
            )
            calendar += "\nwk,1,1,1,1,1,1,1,20261201,20261231\n"
            bad = geo_zip(
                {"calendar.txt": calendar, "trips.txt": "route_id,service_id,trip_id\n95,wk,old\n"} | bad
            )
        put_static(s3, self.OLD, bad)
        put_static(s3, self.NEW, self.schedule(new=12))
        self.drive(s3, "v1", "old", "12:00:00", self.NOON)
        assert [t["trip_id"] for t in self.build(s3, tmp_path)["trips_seen"]] == ["old"]
