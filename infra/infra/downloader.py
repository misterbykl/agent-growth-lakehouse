"""Backfill downloader: an SQS queue feeding one Lambda invocation per hourly file (ADR-0004)."""

from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    aws_lambda as lambda_,
    aws_lambda_event_sources as event_sources,
    aws_logs as logs,
    aws_s3 as s3,
    aws_sqs as sqs,
)
from constructs import Construct

HANDLER = "handler.handler"
CODE_DIR = Path(__file__).resolve().parent.parent / "functions" / "downloader"
SEEDER_HANDLER = "seeder.handler"
SEEDER_DIR = Path(__file__).resolve().parent.parent / "functions" / "seeder"

# Timing and retry settings (ADR-0004).
FUNCTION_TIMEOUT = Duration.minutes(15)  # Lambda maximum; leaves room for the largest file (43.6 MB) on a slow connection.
VISIBILITY_TIMEOUT = Duration.minutes(90)  # Six times the function timeout (AWS guidance), so a running download is not delivered twice.
MAX_RECEIVE_COUNT = 3  # Absorbs transient server errors; an hour that keeps failing goes to the dead-letter queue for inspection.
MAX_CONCURRENCY = 8  # GH Archive publishes no limit; the account allows 10 concurrent executions, so 2 stay free for other functions.


class Downloader(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, bucket: s3.IBucket, raw_prefix: str) -> None:
        super().__init__(scope, construct_id)

        # Hours that still fail after MAX_RECEIVE_COUNT attempts are kept here for inspection.
        self.dead_letter_queue = sqs.Queue(
            self,
            "DeadLetterQueue",
            retention_period=Duration.days(14),
            enforce_ssl=True,
        )

        # One message per hour of the window; filled by the seed step (issue #6).
        self.queue = sqs.Queue(
            self,
            "Queue",
            visibility_timeout=VISIBILITY_TIMEOUT,
            retention_period=Duration.days(4),  # SQS default, stated explicitly; the backfill takes a few hours and expired hours can be re-seeded.
            dead_letter_queue=sqs.DeadLetterQueue(queue=self.dead_letter_queue, max_receive_count=MAX_RECEIVE_COUNT),
            enforce_ssl=True,
        )

        # Defined here rather than created by Lambda at runtime, so `cdk destroy` removes it.
        log_group = logs.LogGroup(
            self,
            "FunctionLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # No `vpc` argument: the function runs outside any VPC, so no NAT Gateway (ADR-0001).
        self.function = lambda_.Function(
            self,
            "Function",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler=HANDLER,
            code=lambda_.Code.from_asset(str(CODE_DIR)),
            timeout=FUNCTION_TIMEOUT,
            memory_size=512,
            log_group=log_group,
            environment={"BUCKET_NAME": bucket.bucket_name, "RAW_PREFIX": raw_prefix},
        )

        # One file per invocation, and at most MAX_CONCURRENCY downloads at a time.
        self.function.add_event_source(
            event_sources.SqsEventSource(
                self.queue,
                batch_size=1,
                max_concurrency=MAX_CONCURRENCY,
                report_batch_item_failures=True,
            )
        )

        # Write only under the raw prefix; read and list it to skip keys that already exist.
        bucket.grant_put(self.function, f"{raw_prefix}*")
        bucket.grant_read(self.function, f"{raw_prefix}*")

        # The seeder fills the queue. It has no event source: it runs only when invoked by hand,
        # so deploying the stack never starts the backfill (issue #6).
        seeder_log_group = logs.LogGroup(
            self,
            "SeederLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )
        self.seeder = lambda_.Function(
            self,
            "Seeder",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler=SEEDER_HANDLER,
            code=lambda_.Code.from_asset(str(SEEDER_DIR)),
            # 8,760 hours are 876 batch calls; a few seconds in practice.
            timeout=Duration.minutes(5),
            memory_size=256,
            log_group=seeder_log_group,
            environment={"QUEUE_URL": self.queue.queue_url},
        )
        self.queue.grant_send_messages(self.seeder)

        # The name to pass to `aws lambda invoke` when starting a backfill.
        CfnOutput(self, "SeederFunctionName", value=self.seeder.function_name)
