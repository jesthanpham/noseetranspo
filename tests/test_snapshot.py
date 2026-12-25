import json

import boto3
import pytest
from moto import mock_aws

from transit import snapshot
from transit.config import API_KEY_PARAMETER

BUCKET = "raw-bucket"


class FakeSession:
    def __init__(self, body):
        self.body = body

    def get(self, url, headers, timeout):
        class R:
            status_code = 200
            content = self.body

            def raise_for_status(self):
                pass

        return R()


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    monkeypatch.setenv("RAW_BUCKET", BUCKET)
    monkeypatch.setenv("STATIC_GTFS_URL", "https://f/gtfs.zip")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ca-central-1"})
        boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="k", Type="SecureString")
        yield s3


def zips(s3):
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]
    return sorted(k for k in keys if k.endswith("gtfs.zip"))


def run(monkeypatch, body):
    monkeypatch.setattr(snapshot, "_session", FakeSession(body))
    return snapshot.snapshot_handler({}, None)


def test_first_run_stores_version(env, monkeypatch):
    result = run(monkeypatch, gtfs_zip())
    assert result["changed"] is True
    assert zips(env) == [f"static/version={result['version']}/gtfs.zip"]
    latest = json.loads(env.get_object(Bucket=BUCKET, Key="static/latest.json")["Body"].read())
    assert latest["version"] == result["version"]


def test_unchanged_zip_is_not_stored_again(env, monkeypatch):
    body = gtfs_zip()  # built once: a zip stores the time it was made, so two builds can differ
    first = run(monkeypatch, body)
    second = run(monkeypatch, body)
    assert second == {"changed": False, "version": first["version"]}
    assert len(zips(env)) == 1


def test_new_zip_creates_new_version(env, monkeypatch):
    first = run(monkeypatch, gtfs_zip())
    second = run(monkeypatch, gtfs_zip(files=(*GTFS_FILES, "calendar_dates.txt")))
    assert second["changed"] is True and second["version"] != first["version"]
    assert len(zips(env)) == 2


GTFS_FILES = ("routes.txt", "trips.txt", "stops.txt", "stop_times.txt", "shapes.txt", "calendar.txt")


def gtfs_zip(files=GTFS_FILES):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in files:
            z.writestr(f, "x\n")
    return buf.getvalue()


@pytest.mark.parametrize(
    "body",
    [
        b"<html>error</html>",
        gtfs_zip(files=("readme.txt",)),
        gtfs_zip(files=[f for f in GTFS_FILES if f != "shapes.txt"]),  # no shapes: no arrivals
        gtfs_zip(files=[f for f in GTFS_FILES if f != "calendar.txt"]),  # no service calendar
    ],
)
def test_invalid_static_zip_is_rejected(env, monkeypatch, body):
    with pytest.raises(ValueError):
        run(monkeypatch, body)
    assert zips(env) == []
