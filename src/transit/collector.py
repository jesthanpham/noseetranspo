"""Collector Lambda: polls OC Transpo's GTFS-realtime feeds once a minute and saves the raw bytes to S3.

Raw responses are stored unchanged (gzipped) so any later parsing bug can be fixed by reprocessing.
A failed poll writes nothing and is reported as a CloudWatch metric; it never raises, so one bad
feed can't stop the others. A stale feed (one whose own timestamp is old) or an empty one is still
stored, but it is reported as a failed poll, so the "polls low" alarms cover a feed that answers but
says nothing.
"""

import gzip
import logging
import os
from datetime import UTC, datetime
from enum import Enum

import boto3
import requests
from botocore.exceptions import BotoCoreError, ClientError
from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2 as rt

from transit.config import API_KEY_HEADER, API_KEY_PARAMETER, FeedConfig, load_feeds
from transit.parse import header_timestamp

log = logging.getLogger()
log.setLevel(logging.INFO)

TIMEOUT_SECONDS = 10
METRIC_NAMESPACE = "Transit/Collector"

# A feed is fresh if its header time is within 3 minutes of our request: the same rule as dbt's
# stg_polls.is_fresh (180 seconds), so the alarm and the data's gap accounting agree. dbt also calls a
# missing header time not fresh. Unlike dbt, a time more than 3 minutes in the future is not fresh
# either: that is a broken clock, not a live feed. A little skew ahead is fine.
FRESH_SECONDS = 180


class Outcome(Enum):
    STORED = "stored"  # fresh feed, saved: the only outcome counted as PollSucceeded
    STALE = "stale"  # saved, but the feed's own timestamp is old, missing or in the future
    EMPTY = "empty"  # saved, but no trip in it: even at 3 a.m. the real feeds have at least 10
    FAILED = "failed"  # nothing saved


_session = requests.Session()
_api_key_cache: dict[str, str] = {}


def raw_key(feed: str, polled_at: datetime) -> str:
    t = polled_at.astimezone(UTC)
    return f"raw/feed={feed}/dt={t:%Y-%m-%d}/hour={t:%H}/{t:%Y%m%dT%H%M%SZ}.pb.gz"


def poll_feed(feed: FeedConfig, api_key: str, s3, bucket: str, now: datetime, session) -> Outcome:
    try:
        resp = session.get(feed.url, headers={API_KEY_HEADER: api_key}, timeout=TIMEOUT_SECONDS)
    except OSError as e:  # requests errors subclass OSError: network errors, timeouts
        log.warning("poll failed feed=%s error=%s", feed.name, e)
        return Outcome.FAILED
    if resp.status_code != 200 or not resp.content:
        log.warning("poll failed feed=%s status=%s bytes=%d", feed.name, resp.status_code, len(resp.content))
        return Outcome.FAILED
    if not is_gtfs_realtime(resp.content):
        log.warning("poll failed feed=%s: body is not a GTFS-realtime feed", feed.name)
        return Outcome.FAILED
    try:
        s3.put_object(Bucket=bucket, Key=raw_key(feed.name, now), Body=gzip.compress(resp.content))
    except (BotoCoreError, ClientError) as e:  # the poll worked but nothing was saved: still a miss
        log.warning("poll failed feed=%s: S3 write failed: %s", feed.name, e)
        return Outcome.FAILED
    ts = header_timestamp(resp.content)
    if ts is None or abs(now.timestamp() - ts) > FRESH_SECONDS:
        # Stored anyway (the raw bytes are cheap and the daily batch records the feed time), but not
        # a success: no retry, no extra request, just a missing PollSucceeded.
        age = "missing" if ts is None else f"{now.timestamp() - ts:.0f}s"
        log.warning("poll stale feed=%s: header timestamp age=%s", feed.name, age)
        return Outcome.STALE
    if not has_trips(resp.content):
        log.warning("poll empty feed=%s", feed.name)
        return Outcome.EMPTY
    return Outcome.STORED


def is_gtfs_realtime(body: bytes) -> bool:
    """A maintenance page or JSON error with status 200 must not be stored as a successful poll."""
    feed = rt.FeedMessage()
    try:
        feed.ParseFromString(body)
    except DecodeError:
        return False
    return bool(feed.header.gtfs_realtime_version)


def has_trips(body: bytes) -> bool:
    """Whether the feed names any trip: a vehicle on one, or an update to one."""
    feed = rt.FeedMessage()
    feed.ParseFromString(body)
    return any(e.vehicle.trip.trip_id or e.trip_update.trip.trip_id for e in feed.entity)


def _api_key(ssm) -> str:
    if "key" not in _api_key_cache:
        param = ssm.get_parameter(Name=API_KEY_PARAMETER, WithDecryption=True)
        _api_key_cache["key"] = param["Parameter"]["Value"]
    return _api_key_cache["key"]


def handler(event, context) -> dict:
    feeds = load_feeds(os.environ)
    bucket = os.environ["RAW_BUCKET"]
    s3, cloudwatch = boto3.client("s3"), boto3.client("cloudwatch")
    api_key = _api_key(boto3.client("ssm"))
    now = datetime.now(UTC)

    results = {f.name: poll_feed(f, api_key, s3, bucket, now, _session) for f in feeds}
    stored = {name: outcome is Outcome.STORED for name, outcome in results.items()}
    cloudwatch.put_metric_data(
        Namespace=METRIC_NAMESPACE,
        MetricData=[
            {
                "MetricName": "PollSucceeded" if ok else "PollFailed",
                "Dimensions": [{"Name": "Feed", "Value": name}],
                "Value": 1,
                "Unit": "Count",
            }
            for name, ok in stored.items()
        ],
    )
    ok = sum(stored.values())
    if not ok and Outcome.FAILED in results.values():  # a stale or empty feed doesn't mean the key is wrong
        _api_key_cache.clear()  # if the key was changed, the next run reads the new one
    return {"ok": ok, "failed": len(results) - ok}
