"""Tables for the source coverage ratio (issue #10, ADR-0002).

`github_pr_counts` reads the files written by `scripts/fetch_pr_counts.py`: the number of pull
requests opened per repository and month according to the GitHub API. `source_coverage` holds
the ratio of GH Archive's count to that number. Both are created by CloudFormation, like the
events table, so their schema is in the code and `cdk destroy` removes them.
"""

from aws_cdk import Stack, aws_glue as glue, aws_s3 as s3
from constructs import Construct

from infra.catalog import DATABASE_NAME, WAREHOUSE_PREFIX

PR_COUNTS_TABLE_NAME = "github_pr_counts"
SOURCE_COVERAGE_TABLE_NAME = "source_coverage"
# Outside `raw/`, so the seven-day lifecycle rule never expires the API responses: they are
# collected once and cannot be downloaded again for a past date (ADR-0002).
PR_COUNTS_PREFIX = "reference/github-api/"

# Columns of the JSON files, as Hive types: (name, type). One JSON object per file.
PR_COUNTS_COLUMNS: list[tuple[str, str]] = [
    ("repo_id", "bigint"),
    ("full_name", "string"),
    ("month", "string"),
    ("pull_requests", "bigint"),
    ("fetched_at", "string"),
]

# Iceberg schema of source_coverage: (field id, name, required, Iceberg type).
# `month` is the first day of the month. `coverage` is optional: it has no value for a month in
# which the API counts no pull request.
SOURCE_COVERAGE_FIELDS: list[tuple[int, str, bool, str]] = [
    (1, "repo_id", True, "long"),
    (2, "month", True, "date"),
    (3, "archive_pull_requests", True, "long"),
    (4, "api_pull_requests", True, "long"),
    (5, "coverage", False, "double"),
]


class Coverage(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, bucket: s3.IBucket, database: glue.CfnDatabase) -> None:
        super().__init__(scope, construct_id)

        account = Stack.of(self).account

        # A table over files that already exist: Athena reads every JSON file under the prefix,
        # also in the per-repository folders, each time it is queried.
        self.pr_counts_table = glue.CfnTable(
            self,
            "PrCountsTable",
            catalog_id=account,
            database_name=DATABASE_NAME,
            table_input=glue.CfnTable.TableInputProperty(
                name=PR_COUNTS_TABLE_NAME,
                description="Pull requests opened per repository and month, from the GitHub search API.",
                table_type="EXTERNAL_TABLE",
                parameters={"classification": "json"},
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{bucket.bucket_name}/{PR_COUNTS_PREFIX}",
                    input_format="org.apache.hadoop.mapred.TextInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
                    serde_info=glue.CfnTable.SerdeInfoProperty(
                        serialization_library="org.openx.data.jsonserde.JsonSerDe"
                    ),
                    columns=[glue.CfnTable.ColumnProperty(name=name, type=hive_type) for name, hive_type in PR_COUNTS_COLUMNS],
                ),
            ),
        )

        # No partitions: 32 repositories and 12 months are 384 rows.
        self.source_coverage_table = glue.CfnTable(
            self,
            "SourceCoverageTable",
            catalog_id=account,
            database_name=DATABASE_NAME,
            name=SOURCE_COVERAGE_TABLE_NAME,
            open_table_format_input=glue.CfnTable.OpenTableFormatInputProperty(
                iceberg_input=glue.CfnTable.IcebergInputProperty(
                    metadata_operation="CREATE",
                    version="2",
                    iceberg_table_input=glue.CfnTable.IcebergTableInputProperty(
                        location=f"s3://{bucket.bucket_name}/{WAREHOUSE_PREFIX}{SOURCE_COVERAGE_TABLE_NAME}",
                        schema=glue.CfnTable.IcebergSchemaProperty(
                            schema_id=0,
                            type="struct",
                            fields=[
                                glue.CfnTable.IcebergStructFieldProperty(
                                    id=field_id, name=name, required=required, type=iceberg_type
                                )
                                for field_id, name, required, iceberg_type in SOURCE_COVERAGE_FIELDS
                            ],
                        ),
                    ),
                )
            ),
        )

        # A table can only be created once the database exists.
        for table in (self.pr_counts_table, self.source_coverage_table):
            table.add_resource_dependency(database)
