"""Collector Lambda: polls OC Transpo's GTFS-realtime feeds once a minute and saves the raw bytes to S3.

Raw responses are stored unchanged (gzipped) so any later parsing bug can be fixed by reprocessing.
A failed poll writes nothing and is reported as a CloudWatch metric; it never raises, so one bad
feed can't stop the others.
"""

import gzip
import logging
import os
from datetime import UTC, datetime

import boto3
import requests
from botocore.exceptions import BotoCoreError, ClientError
from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2 as rt

from transit.config import API_KEY_HEADER, API_KEY_PARAMETER, FeedConfig, load_feeds

log = logging.getLogger()
log.setLevel(logging.INFO)

TIMEOUT_SECONDS = 10
METRIC_NAMESPACE = "Transit/Collector"

_session = requests.Session()
_api_key_cache: dict[str, str] = {}


def raw_key(feed: str, polled_at: datetime) -> str:
    t = polled_at.astimezone(UTC)
    return f"raw/feed={feed}/dt={t:%Y-%m-%d}/hour={t:%H}/{t:%Y%m%dT%H%M%SZ}.pb.gz"


def poll_feed(feed: FeedConfig, api_key: str, s3, bucket: str, now: datetime, session) -> bool:
    try:
        resp = session.get(feed.url, headers={API_KEY_HEADER: api_key}, timeout=TIMEOUT_SECONDS)
    except OSError as e:  # requests errors subclass OSError: network errors, timeouts
        log.warning("poll failed feed=%s error=%s", feed.name, e)
        return False
    if resp.status_code != 200 or not resp.content:
        log.warning("poll failed feed=%s status=%s bytes=%d", feed.name, resp.status_code, len(resp.content))
        return False
    if not is_gtfs_realtime(resp.content):
        log.warning("poll failed feed=%s: body is not a GTFS-realtime feed", feed.name)
        return False
    try:
        s3.put_object(Bucket=bucket, Key=raw_key(feed.name, now), Body=gzip.compress(resp.content))
    except (BotoCoreError, ClientError) as e:  # the poll worked but nothing was saved: still a miss
        log.warning("poll failed feed=%s: S3 write failed: %s", feed.name, e)
        return False
    return True


def is_gtfs_realtime(body: bytes) -> bool:
    """A maintenance page or JSON error with status 200 must not be stored as a successful poll."""
    feed = rt.FeedMessage()
    try:
        feed.ParseFromString(body)
    except DecodeError:
        return False
    return bool(feed.header.gtfs_realtime_version)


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
    cloudwatch.put_metric_data(
        Namespace=METRIC_NAMESPACE,
        MetricData=[
            {
                "MetricName": "PollSucceeded" if ok else "PollFailed",
                "Dimensions": [{"Name": "Feed", "Value": name}],
                "Value": 1,
                "Unit": "Count",
            }
            for name, ok in results.items()
        ],
    )
    ok = sum(results.values())
    if not ok:
        _api_key_cache.clear()  # if the key was changed, the next run reads the new one
    return {"ok": ok, "failed": len(results) - ok}
