"""Athena workgroup with its own results location and a per-query scan limit (issue #18)."""

from aws_cdk import CfnOutput, Duration, aws_athena as athena, aws_s3 as s3
from constructs import Construct

# Query results are disposable: every result can be produced again by re-running its query.
RESULTS_PREFIX = "athena-results/"
RESULTS_RETENTION_DAYS = 7  # Long enough to look back at a result during development.

# Athena charges per byte scanned (USD 5 per TB, minimum 10 MB per query). A query on the full
# raw layer scans about 245 GiB, about USD 1.25 (ADR-0001). A query that would pass the limit is
# cancelled, and only the bytes scanned until then are charged.
# 10 GB, at most about USD 0.05 per query: blocks a full raw scan, allows a one-day raw check and full table queries.
BYTES_SCANNED_CUTOFF_PER_QUERY = 10_000_000_000


class QueryEngine(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, bucket: s3.Bucket) -> None:
        super().__init__(scope, construct_id)

        bucket.add_lifecycle_rule(prefix=RESULTS_PREFIX, expiration=Duration.days(RESULTS_RETENTION_DAYS))

        self.workgroup = athena.CfnWorkGroup(
            self,
            "WorkGroup",
            name="agent-growth-lakehouse",
            description="Queries for the agent growth lakehouse; results expire after a week.",
            # Deletes the workgroup even when it still holds saved queries, so `cdk destroy` succeeds.
            recursive_delete_option=True,
            work_group_configuration=athena.CfnWorkGroup.WorkGroupConfigurationProperty(
                # Client-side settings are ignored: every query writes to the location below
                # and is subject to the scan limit.
                enforce_work_group_configuration=True,
                bytes_scanned_cutoff_per_query=BYTES_SCANNED_CUTOFF_PER_QUERY,
                publish_cloud_watch_metrics_enabled=True,
                engine_version=athena.CfnWorkGroup.EngineVersionProperty(
                    selected_engine_version="Athena engine version 3"
                ),
                result_configuration=athena.CfnWorkGroup.ResultConfigurationProperty(
                    output_location=f"s3://{bucket.bucket_name}/{RESULTS_PREFIX}",
                    encryption_configuration=athena.CfnWorkGroup.EncryptionConfigurationProperty(
                        encryption_option="SSE_S3"
                    ),
                ),
            ),
        )

        # The name to select in the Athena console or to pass as --work-group.
        CfnOutput(self, "WorkGroupName", value=self.workgroup.ref)
