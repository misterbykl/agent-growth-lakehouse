"""Glue job that loads raw GH Archive hours into the Iceberg events table (issue #9, ADR-0005).

The job reads the hours of one window from `raw/`, keeps the events of the tracked repositories,
computes the ADR-0005 columns and merges them into the table on `event_id` and `created_at`, so a
window can be loaded again without duplicating rows.
"""

from pathlib import Path

from aws_cdk import (
    CfnOutput,
    RemovalPolicy,
    Stack,
    aws_glue as glue,
    aws_iam as iam,
    aws_logs as logs,
    aws_s3 as s3,
    aws_s3_assets as s3_assets,
    aws_secretsmanager as secretsmanager,
)
from constructs import Construct

from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME, WAREHOUSE_PREFIX

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "glue" / "load_events.py"
REPOS_CSV_PATH = Path(__file__).resolve().parents[2] / "reference" / "repos.csv"

# Glue 5.0: Spark 3.5 with Iceberg 1.7.1 built in (`--datalake-formats iceberg`).
GLUE_VERSION = "5.0"
# G.1X is the smallest Spark worker (1 DPU: 4 vCPU, 16 GB). Ten workers are one driver and nine
# executors. The backfill loads two to four months per run, 1,500 to 2,900 files; with two workers
# that does not fit inside the timeout (ADR-0006). Reading the files costs about the same DPU-hours
# with more workers, but the fixed time of a run is billed for every worker.
WORKER_TYPE = "G.1X"
NUMBER_OF_WORKERS = 10
# FLEX runs on spare capacity: it may start later, and costs about a third less per DPU-hour.
# Nothing waits for this job, so the delay does not matter.
EXECUTION_CLASS = "FLEX"
# Stops a run that hangs, so it cannot keep charging. With the worker count it caps what one run
# can cost: 10 DPU for half an hour is 5 DPU-hours. December 2025 (744 files) took 230 seconds.
TIMEOUT_MINUTES = 30
# Two runs at once would both commit to the table; Iceberg would reject one of them, so the
# second run is refused at the start instead.
MAX_CONCURRENT_RUNS = 1

# Glue 5.0 writes to `{prefix}/output` (the script's stdout) and `{prefix}/error` (Spark and
# Glue logs). Both are defined in the stack, so `cdk destroy` removes them.
LOG_GROUP_PREFIX = "/aws-glue/agent-growth-lakehouse"


class Loader(Construct):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        bucket: s3.IBucket,
        raw_prefix: str,
        hmac_key: secretsmanager.ISecret,
    ) -> None:
        super().__init__(scope, construct_id)

        stack = Stack.of(self)

        # The script and the repository list are uploaded to the CDK asset bucket on deploy.
        # A changed file gets a new object key, so the job always runs the deployed version.
        script = s3_assets.Asset(self, "Script", path=str(SCRIPT_PATH))
        repos = s3_assets.Asset(self, "Repos", path=str(REPOS_CSV_PATH))

        self.log_groups = [
            logs.LogGroup(
                self,
                f"{stream.capitalize()}Logs",
                log_group_name=f"{LOG_GROUP_PREFIX}/{stream}",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            )
            for stream in ("output", "error")
        ]

        self.role = iam.Role(
            self,
            "Role",
            assumed_by=iam.ServicePrincipal("glue.amazonaws.com"),
            description="Glue job that loads the raw layer into the Iceberg events table.",
        )
        script.grant_read(self.role)
        repos.grant_read(self.role)
        # Read the raw layer; read and write the table's data and metadata files. Delete is
        # needed later, when old snapshots and their files are expired.
        bucket.grant_read(self.role, f"{raw_prefix}*")
        bucket.grant_read_write(self.role, f"{WAREHOUSE_PREFIX}*")
        # The only principal that can read the HMAC key (ADR-0005).
        hmac_key.grant_read(self.role)
        # Iceberg's Glue catalog reads the table to find its current metadata file and updates
        # the table to point at the new one on every commit.
        self.role.add_to_policy(
            iam.PolicyStatement(
                actions=["glue:GetDatabase", "glue:GetTable", "glue:UpdateTable"],
                resources=[
                    stack.format_arn(service="glue", resource="catalog"),
                    stack.format_arn(service="glue", resource="database", resource_name=DATABASE_NAME),
                    stack.format_arn(
                        service="glue", resource="table", resource_name=f"{DATABASE_NAME}/{EVENTS_TABLE_NAME}"
                    ),
                ],
            )
        )
        for log_group in self.log_groups:
            log_group.grant_write(self.role)

        self.job = glue.CfnJob(
            self,
            "Job",
            description="Loads GH Archive hours from raw/ into the Iceberg events table (issue #9).",
            role=self.role.role_arn,
            command=glue.CfnJob.JobCommandProperty(
                name="glueetl",
                python_version="3",
                script_location=script.s3_object_url,
            ),
            glue_version=GLUE_VERSION,
            worker_type=WORKER_TYPE,
            number_of_workers=NUMBER_OF_WORKERS,
            execution_class=EXECUTION_CLASS,
            timeout=TIMEOUT_MINUTES,
            # A failed run is inspected and started again by hand, not retried blindly.
            max_retries=0,
            execution_property=glue.CfnJob.ExecutionPropertyProperty(max_concurrent_runs=MAX_CONCURRENT_RUNS),
            default_arguments={
                "--datalake-formats": "iceberg",
                "--custom-logGroup-prefix": LOG_GROUP_PREFIX,
                # The window is passed on every run (`--start`, `--end`), so bookmarks are off.
                "--job-bookmark-option": "job-bookmark-disable",
                "--bucket": bucket.bucket_name,
                "--raw_prefix": raw_prefix,
                "--repos_path": repos.s3_object_url,
                # The name, not the ARN: the ARN contains the account ID and `get-job` prints it.
                "--secret_id": hmac_key.secret_name,
                "--warehouse": f"s3://{bucket.bucket_name}/{WAREHOUSE_PREFIX}",
                "--database": DATABASE_NAME,
                "--table": EVENTS_TABLE_NAME,
            },
        )
        # The log groups must exist before the first run writes to them.
        for log_group in self.log_groups:
            self.job.node.add_dependency(log_group)

        # The name to pass to `aws glue start-job-run`.
        CfnOutput(self, "JobName", value=self.job.ref)
