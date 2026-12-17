import gzip
import json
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
VALID = vehicle_feed([])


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


def objects(s3):
    return [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]


def test_raw_key_is_partitioned_by_utc_date_and_hour():
    assert (
        collector.raw_key("vehicle_positions", NOW)
        == "raw/feed=vehicle_positions/dt=2026-12-04/hour=03/20261204T030709Z.pb.gz"
    )


def test_successful_poll_writes_gzipped_body(aws):
    session = FakeSession({FEED.url: FakeResponse(200, VALID)})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is True
    (key,) = objects(aws)
    body = aws.get_object(Bucket=BUCKET, Key=key)["Body"].read()
    assert gzip.decompress(body) == VALID
    assert session.calls == [(FEED.url, {API_KEY_HEADER: "k"}, 10)]


@pytest.mark.parametrize(
    "response", [FakeResponse(500, b"oops"), FakeResponse(200, b""), ConnectionError("down")]
)
def test_failed_poll_writes_nothing(aws, response):
    session = FakeSession({FEED.url: response})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is False
    assert objects(aws) == []


def test_handler_counts_and_survives_one_failed_feed(aws, monkeypatch):
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="secret", Type="SecureString")
    feeds = {"vehicle_positions": "https://f/vp", "trip_updates": "https://f/tu"}
    monkeypatch.setenv("FEEDS", json.dumps(feeds))
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    session = FakeSession({"https://f/vp": FakeResponse(200, VALID), "https://f/tu": FakeResponse(503, b"")})
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()

    assert collector.handler({}, None) == {"ok": 1, "failed": 1}
    assert session.calls[0][1] == {API_KEY_HEADER: "secret"}
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    names = {(m["MetricName"], m["Dimensions"][0]["Value"]) for m in metrics}
    assert names == {("PollSucceeded", "vehicle_positions"), ("PollFailed", "trip_updates")}


def test_non_protobuf_body_counts_as_failed_poll(aws):
    session = FakeSession({FEED.url: FakeResponse(200, b"<html>Down for maintenance</html>")})
    assert collector.poll_feed(FEED, "k", aws, BUCKET, NOW, session) is False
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
    session = FakeSession({"https://f/vp": FakeResponse(200, VALID)})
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
    session = FakeSession({url: FakeResponse(200, VALID) for url in feeds.values()})
    monkeypatch.setattr(collector, "_session", session)
    collector._api_key_cache.clear()

    assert collector.handler({}, None) == {"ok": 0, "failed": 2}
    assert len(session.calls) == 2
    metrics = boto3.client("cloudwatch").list_metrics(Namespace="Transit/Collector")["Metrics"]
    assert {(m["MetricName"], m["Dimensions"][0]["Value"]) for m in metrics} == {
        ("PollFailed", "vehicle_positions"),
        ("PollFailed", "trip_updates"),
    }
