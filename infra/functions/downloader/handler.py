"""Download one hourly GH Archive file into the raw layer (ADR-0004).

Each SQS message body is one hour in GH Archive's own format, for example
`2025-12-02-15` or `2025-12-02-0` (the hour has no leading zero). The file is
streamed from GH Archive into `<RAW_PREFIX><hour>.json.gz` without touching
local disk. This key layout is the contract with the Glue job.
"""

import logging
import os
import urllib.error
import urllib.request
from functools import cache

import boto3
from botocore.exceptions import ClientError

SOURCE_URL = "https://data.gharchive.org/{hour}.json.gz"
# Seconds to wait for the connection and for each read; a stalled download fails instead of
# using up the whole function timeout.
READ_TIMEOUT = 60
# GH Archive's CDN answers 403 to Python's default User-Agent (measured 2026-11-25).
USER_AGENT = "agent-growth-lakehouse-backfill"

logger = logging.getLogger()
logger.setLevel(logging.INFO)


@cache
def _s3():
    # Created on first use, so that importing this module in tests needs no AWS region.
    return boto3.client("s3")


def object_key(hour: str, prefix: str) -> str:
    return f"{prefix}{hour}.json.gz"


def key_exists(s3, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as error:
        # 404 means missing. 403 would mean the role lacks s3:ListBucket (see the stack tests).
        if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def copy_hour(hour: str, *, s3, bucket: str, prefix: str, opener=urllib.request.urlopen) -> str:
    """Copy one hour to S3. Returns "skipped" or "copied"; raises on any failure."""
    key = object_key(hour, prefix)
    if key_exists(s3, bucket, key):
        return "skipped"
    request = urllib.request.Request(SOURCE_URL.format(hour=hour), headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=READ_TIMEOUT) as response:
        # Multipart upload straight from the HTTP stream. If the stream breaks, boto3 aborts
        # the upload, so no partial object is left under the key.
        s3.upload_fileobj(response, bucket, key)
    return "copied"


def handler(event, context):
    bucket = os.environ["BUCKET_NAME"]
    prefix = os.environ["RAW_PREFIX"]
    failures = []
    for record in event["Records"]:
        hour = record["body"]
        try:
            result = copy_hour(hour, s3=_s3(), bucket=bucket, prefix=prefix)
            logger.info("%s %s", hour, result)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                logger.warning("%s %s", hour, "GH Archive has no file for this hour")
            else:
                logger.exception("%s failed", hour)
                failures.append({"itemIdentifier": record["messageId"]})
        except Exception:
            logger.exception("%s failed", hour)
            failures.append({"itemIdentifier": record["messageId"]})

    return {"batchItemFailures": failures}
