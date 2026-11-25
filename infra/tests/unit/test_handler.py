"""Tests for the downloader function (issue #6). No network and no AWS: S3 and HTTP are fakes."""

import io
import sys
import urllib.error
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "functions" / "downloader"))

import handler  # noqa: E402


class FakeS3:
    def __init__(self, existing=(), head_error="404"):
        self.objects = {key: b"" for key in existing}
        self.head_error = head_error

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": self.head_error}}, "HeadObject")
        return {}

    def upload_fileobj(self, fileobj, bucket, key):
        self.objects[key] = fileobj.read()


def fake_opener(body=b"events", calls=None):
    def opener(request, timeout):
        if calls is not None:
            calls.append(request)
        return io.BytesIO(body)

    return opener


def test_key_uses_gharchive_hour_format():
    # The Glue job reads this layout; the hour has no leading zero, as in GH Archive.
    assert handler.object_key("2025-12-02-0", "raw/") == "raw/2025-12-02-0.json.gz"


def test_missing_hour_is_copied():
    s3, calls = FakeS3(), []
    result = handler.copy_hour("2025-12-02-15", s3=s3, bucket="b", prefix="raw/", opener=fake_opener(calls=calls))
    assert result == "copied"
    assert [request.full_url for request in calls] == ["https://data.gharchive.org/2025-12-02-15.json.gz"]
    # Without its own User-Agent the request is refused with 403 by GH Archive's CDN.
    assert calls[0].get_header("User-agent") == handler.USER_AGENT
    assert s3.objects["raw/2025-12-02-15.json.gz"] == b"events"


def test_existing_hour_is_skipped_without_download():
    # Covers re-runs, duplicate SQS delivery and re-seeding after message expiry.
    s3, calls = FakeS3(existing=["raw/2025-12-02-15.json.gz"]), []
    result = handler.copy_hour("2025-12-02-15", s3=s3, bucket="b", prefix="raw/", opener=fake_opener(calls=calls))
    assert result == "skipped"
    assert calls == []


def test_access_denied_on_existence_check_is_not_treated_as_missing():
    # A 403 must fail loudly; treating it as "missing" would hide a broken IAM policy.
    with pytest.raises(ClientError):
        handler.copy_hour("2025-12-02-15", s3=FakeS3(head_error="403"), bucket="b", prefix="raw/", opener=fake_opener())


def _run(monkeypatch, outcome):
    """Run the handler on one message while copy_hour returns or raises `outcome`."""

    def fake_copy_hour(hour, **kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setenv("BUCKET_NAME", "b")
    monkeypatch.setenv("RAW_PREFIX", "raw/")
    monkeypatch.setattr(handler, "copy_hour", fake_copy_hour)
    monkeypatch.setattr(handler, "_s3", lambda: None)
    event = {"Records": [{"messageId": "m1", "body": "2025-12-02-15"}]}
    return handler.handler(event, None)["batchItemFailures"]


def _http_error(code):
    return urllib.error.HTTPError("https://data.gharchive.org/x", code, "error", {}, None)


def test_copied_and_skipped_hours_are_not_failures(monkeypatch):
    assert _run(monkeypatch, "copied") == []
    assert _run(monkeypatch, "skipped") == []


def test_hour_missing_at_source_is_not_retried(monkeypatch):
    # A 404 is a gap at the source; retrying cannot fix it.
    assert _run(monkeypatch, _http_error(404)) == []


@pytest.mark.parametrize("error", [_http_error(503), urllib.error.URLError("timed out"), ConnectionResetError()])
def test_other_errors_are_reported_for_retry(monkeypatch, error):
    assert _run(monkeypatch, error) == [{"itemIdentifier": "m1"}]
