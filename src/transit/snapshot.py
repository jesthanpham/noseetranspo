"""Static schedule snapshot Lambda: runs daily and keeps every version of OC Transpo's GTFS static zip.

Each observation must be compared with the schedule in effect on its service day, so a new
version is stored whenever the zip's bytes change, and `static/latest.json` points at the newest.
"""

import hashlib
import io
import json
import os
import zipfile
from datetime import UTC, datetime

import boto3
import requests

from transit.collector import _api_key
from transit.config import API_KEY_HEADER

LATEST_KEY = "static/latest.json"
TIMEOUT_SECONDS = 60

_session = requests.Session()


def _latest(s3, bucket: str) -> dict | None:
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=LATEST_KEY)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def snapshot_handler(event, context) -> dict:
    bucket = os.environ["RAW_BUCKET"]
    s3 = boto3.client("s3")
    resp = _session.get(
        os.environ["STATIC_GTFS_URL"],
        headers={API_KEY_HEADER: _api_key(boto3.client("ssm"))},
        timeout=TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    if not zipfile.is_zipfile(io.BytesIO(resp.content)):
        raise ValueError("static GTFS download is not a zip file")
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        if "stop_times.txt" not in z.namelist():
            raise ValueError("static GTFS zip has no stop_times.txt")
    sha = hashlib.sha256(resp.content).hexdigest()

    latest = _latest(s3, bucket)
    if latest and latest["sha256"] == sha:
        return {"changed": False, "version": latest["version"]}

    now = datetime.now(UTC)
    version = f"{now:%Y%m%d}-{sha[:8]}"
    s3.put_object(Bucket=bucket, Key=f"static/version={version}/gtfs.zip", Body=resp.content)
    s3.put_object(
        Bucket=bucket,
        Key=LATEST_KEY,
        Body=json.dumps({"version": version, "sha256": sha, "fetched_at": now.isoformat()}),
    )
    return {"changed": True, "version": version}
