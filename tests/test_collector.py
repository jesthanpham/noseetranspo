import gzip
import json
import time
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from tests.feedgen import vehicle_feed
from transit import collector
from transit.config import API_KEY_HEADER, API_KEY_PARAMETER, FeedConfig

BUCKET = "raw-bucket"
NOW = datetime(2026, 12, 4, 3, 7, 9, tzinfo=UTC)
FEED = FeedConfig("vehicle_positions", "https://feeds.example/vp")
NOW_TS = int(NOW.timestamp())
BUS = {"vehicle_id": "v1", "trip_id": "t1"}
VALID = vehicle_feed([BUS], header_ts=NOW_TS)


class FakeResponse:
    def __init__(self, status_code, content):
        self.status_code = status_code
        self.content = content


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, headers, timeout):
        self.calls.append((url, headers, timeout))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ca-central-1"})
        yield s3


def live_feed():
    """For handler tests, which poll at the real current time."""
    return vehicle_feed([BUS], header_ts=int(time.time()))


def objects(s3):
    return [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]


def test_raw_key_is_partitioned_by_utc_date_and_hour():
    assert (
        collector.raw_key("vehicle_positions", NOW)
        == "raw/feed=vehicle_positions/dt=2026-12-04/hour=03/20261204T030709Z.pb.gz"
    )


def test_successful_poll_writes_gzipped_body(aws):
    session = FakeSession({FEED.url: FakeResponse(200, VALID)})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is collector.Outcome.STORED
    (key,) = objects(aws)
    body = aws.get_object(Bucket=BUCKET, Key=key)["Body"].read()
    assert gzip.decompress(body) == VALID
    assert session.calls == [(FEED.url, {API_KEY_HEADER: "k"}, 10)]


@pytest.mark.parametrize(
    "response", [FakeResponse(500, b"oops"), FakeResponse(200, b""), ConnectionError("down")]
)
def test_failed_poll_writes_nothing(aws, response):
    session = FakeSession({FEED.url: response})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is collector.Outcome.FAILED
    assert objects(aws) == []


def test_handler_counts_and_survives_one_failed_feed(aws, monkeypatch):
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="secret", Type="SecureString")
    feeds = {"vehicle_positions": "https://f/vp", "trip_updates": "https://f/tu"}
    monkeypatch.setenv("FEEDS", json.dumps(feeds))
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    session = FakeSession(
        {"https://f/vp": FakeResponse(200, live_feed()), "https://f/tu": FakeResponse(503, b"")}
    )
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()

    assert collector.handler({}, None) == {"ok": 1, "failed": 1}
    assert session.calls[0][1] == {API_KEY_HEADER: "secret"}
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    names = {(m["MetricName"], m["Dimensions"][0]["Value"]) for m in metrics}
    assert names == {("PollSucceeded", "vehicle_positions"), ("PollFailed", "trip_updates")}


def test_non_protobuf_body_counts_as_failed_poll(aws):
    session = FakeSession({FEED.url: FakeResponse(200, b"<html>Down for maintenance</html>")})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is collector.Outcome.FAILED
    assert objects(aws) == []


def test_new_key_is_picked_up_after_every_feed_fails(aws, monkeypatch):
    # A warm Lambda caches the key. After a key change, polls fail until the cache is dropped.
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name=API_KEY_PARAMETER, Value="old", Type="SecureString")
    monkeypatch.setenv("FEEDS", json.dumps({"vehicle_positions": "https://f/vp"}))
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    collector._api_key_cache.clear()
    monkeypatch.setattr(collector, "_session", FakeSession({"https://f/vp": FakeResponse(401, b"denied")}))
    assert collector.handler({}, None) == {"ok": 0, "failed": 1}

    ssm.put_parameter(Name=API_KEY_PARAMETER, Value="new", Type="SecureString", Overwrite=True)
    session = FakeSession({"https://f/vp": FakeResponse(200, live_feed())})
    monkeypatch.setattr(collector, "_session", session)
    assert collector.handler({}, None) == {"ok": 1, "failed": 0}
    assert session.calls[0][1] == {API_KEY_HEADER: "new"}


def test_s3_write_failure_is_a_failed_poll_not_a_crash(aws, monkeypatch):
    # If saving to S3 fails (here: the bucket is gone), every feed is still polled and every
    # result still reported as a metric, instead of the run crashing before metrics are sent.
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="k", Type="SecureString")
    feeds = {"vehicle_positions": "https://f/vp", "trip_updates": "https://f/tu"}
    monkeypatch.setenv("FEEDS", json.dumps(feeds))
    monkeypatch.setenv("RAW_BUCKET", "missing-bucket")
    session = FakeSession({url: FakeResponse(200, live_feed()) for url in feeds.values()})
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()

    assert collector.handler({}, None) == {"ok": 0, "failed": 2}
    assert len(session.calls) == 2
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    assert {(m["MetricName"], m["Dimensions"][0]["Value"]) for m in metrics} == {
        ("PollFailed", "vehicle_positions"),
        ("PollFailed", "trip_updates"),
    }


def poll_with_header(aws, header_ts):
    session = FakeSession({FEED.url: FakeResponse(200, vehicle_feed([BUS], header_ts=header_ts))})
    return collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session)


@pytest.mark.parametrize("age", [0, 60, 180])
def test_a_feed_updated_within_three_minutes_is_a_success(aws, age):
    assert poll_with_header(aws, NOW_TS - age) is collector.Outcome.STORED
    assert len(objects(aws)) == 1


@pytest.mark.parametrize("header_ts", [NOW_TS - 181, NOW_TS - 6 * 3600, 0])
def test_a_stale_or_untimed_feed_is_stored_but_not_a_success(aws, header_ts, caplog):
    # Same rule as dbt's stg_polls.is_fresh, where a missing time is also not fresh.
    with caplog.at_level("WARNING"):
        assert poll_with_header(aws, header_ts) is collector.Outcome.STALE
    (key,) = objects(aws)
    assert gzip.decompress(aws.get_object(Bucket=BUCKET, Key=key)["Body"].read())
    assert "stale feed=vehicle_positions" in caplog.text


@pytest.mark.parametrize("ahead, outcome", [(5, "STORED"), (180, "STORED"), (181, "STALE"), (86400, "STALE")])
def test_clock_skew_into_the_future_is_tolerated_up_to_three_minutes(aws, ahead, outcome):
    assert poll_with_header(aws, NOW_TS + ahead) is getattr(collector.Outcome, outcome)


def test_a_failed_s3_write_of_a_stale_feed_is_a_failed_poll(aws):
    session = FakeSession({FEED.url: FakeResponse(200, vehicle_feed([], header_ts=NOW_TS - 7200))})
    assert collector.poll_feed(FEED, "k", aws, "missing-bucket", NOW, session) is collector.Outcome.FAILED


def test_a_stale_feed_is_not_a_poll_success_metric_and_does_not_reread_the_key(aws, monkeypatch):
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name=API_KEY_PARAMETER, Value="k", Type="SecureString")
    feeds = {"vehicle_positions": "https://f/vp", "trip_updates": "https://f/tu"}
    monkeypatch.setenv("FEEDS", json.dumps(feeds))
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    stale = vehicle_feed([], header_ts=NOW_TS - 7200)
    session = FakeSession({url: FakeResponse(200, stale) for url in feeds.values()})
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()

    assert collector.handler({}, None) == {"ok": 0, "failed": 2}
    assert len(session.calls) == 2  # one request per feed: no retry
    assert len(objects(aws)) == 2  # both stored
    assert collector._api_key_cache == {"key": "k"}  # the key is fine, so it stays cached
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    assert {m["MetricName"] for m in metrics} == {"PollFailed"}


NO_TRIP = {"vehicle_id": "v1"}


@pytest.mark.parametrize("vehicles", [[], [NO_TRIP]], ids=["no vehicles", "no vehicle on a trip"])
def test_a_feed_with_no_buses_is_stored_but_not_a_success(aws, caplog, vehicles):
    body = vehicle_feed(vehicles, header_ts=NOW_TS)
    session = FakeSession({FEED.url: FakeResponse(200, body)})
    with caplog.at_level("WARNING"):
        assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is collector.Outcome.EMPTY
    (key,) = objects(aws)
    assert gzip.decompress(aws.get_object(Bucket=BUCKET, Key=key)["Body"].read()) == body
    assert "empty feed=vehicle_positions" in caplog.text


def test_an_empty_feed_is_reported_as_a_failed_poll(aws, monkeypatch):
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="k", Type="SecureString")
    feeds = {"vehicle_positions": "https://f/vp", "trip_updates": "https://f/tu"}
    monkeypatch.setenv("FEEDS", json.dumps(feeds))
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    empty = vehicle_feed([], header_ts=int(time.time()))
    session = FakeSession({url: FakeResponse(200, empty) for url in feeds.values()})
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()
    assert collector.handler({}, None) == {"ok": 0, "failed": 2}
    assert collector._api_key_cache == {"key": "k"}  # the feed answered, so the key is fine
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    assert {m["MetricName"] for m in metrics} == {"PollFailed"}
