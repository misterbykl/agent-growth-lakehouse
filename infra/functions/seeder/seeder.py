"""Put one message per hour of a window on the download queue (issue #6, ADR-0004).

Invoked by hand, never by an event, so that deploying the stack does not start the backfill.
The payload names the first and the last hour, both included, in GH Archive's format:

    {"start": "2025-11-01-0", "end": "2025-11-01-23"}

Re-running a window is safe: the downloader skips hours that are already in S3.
"""

import logging
import os
from datetime import datetime, timedelta
from functools import cache

import boto3

HOUR_FORMAT = "%Y-%m-%d-%H"
BATCH_SIZE = 10  # SQS maximum per SendMessageBatch call.
MAX_HOURS = 8760  # The full window (ADR-0001); a larger range is a typo, not a backfill.

logger = logging.getLogger()
logger.setLevel(logging.INFO)


@cache
def _sqs():
    # Created on first use, so that importing this module in tests needs no AWS region.
    return boto3.client("sqs")


def parse_hour(value: str) -> datetime:
    # strptime accepts the hour with or without a leading zero.
    return datetime.strptime(value, HOUR_FORMAT)


def hours(start: datetime, end: datetime) -> list[str]:
    """Every hour from start to end, both included, as GH Archive names them (`2025-11-01-0`)."""
    list_of_hours = []
    moment = start
    while moment <= end:
        list_of_hours.append(f"{moment:%Y-%m-%d}-{moment.hour}")
        moment += timedelta(hours=1)

    return list_of_hours


def send_all(sqs, queue_url: str, bodies: list[str]) -> list[str]:
    """Send the bodies in batches of ten. Returns the bodies SQS did not accept."""
    failed = []
    for first in range(0, len(bodies), BATCH_SIZE):
        batch = bodies[first : first + BATCH_SIZE]
        entries = [{"Id": str(index), "MessageBody": body} for index, body in enumerate(batch)]
        response = sqs.send_message_batch(QueueUrl=queue_url, Entries=entries)
        # A batch call can succeed while single entries fail; they are listed under "Failed".
        failed += [batch[int(entry["Id"])] for entry in response.get("Failed", [])]
    return failed


def handler(event, context):
    start, end = parse_hour(event["start"]), parse_hour(event["end"])
    if end < start:
        raise ValueError(f"end {event['end']} is before start {event['start']}")
    bodies = hours(start, end)
    if len(bodies) > MAX_HOURS:
        raise ValueError(f"{len(bodies)} hours requested, at most {MAX_HOURS} allowed")

    failed = send_all(_sqs(), os.environ["QUEUE_URL"], bodies)
    logger.info("%s hours requested, %s not sent", len(bodies), len(failed))
    if failed:
        # Re-invoke with the same payload; hours already downloaded are skipped.
        raise RuntimeError(f"{len(failed)} messages not sent, first: {failed[:5]}")
    return {"sent": len(bodies), "first": bodies[0], "last": bodies[-1]}
