"""Glue database and the Iceberg events table, defined in the stack (issue #9, ADR-0005).

The table is created by CloudFormation, not by Athena DDL or by the Glue job, so the schema is
complete before Lake Formation registration (Athena runs no DDL on registered tables) and the
table is removed by `cdk destroy`.
"""

from aws_cdk import CfnOutput, Stack, aws_glue as glue, aws_s3 as s3
from constructs import Construct

# Glue and Athena names: lowercase, underscores only (a hyphen needs quoting in every query).
DATABASE_NAME = "agent_growth_lakehouse"
EVENTS_TABLE_NAME = "events"
# Processed data lives outside `raw/`, so the raw lifecycle rule never expires it.
WAREHOUSE_PREFIX = "warehouse/"

# Iceberg schema of the events table: (field id, name, required, Iceberg type).
# Field IDs are permanent: Iceberg tracks columns by ID, so a renamed column keeps its data.
# Types are Iceberg type names, for example "string", "long", "boolean", "timestamp", "timestamptz".
#
# Partition spec: (partition field id, partition name, source field id, transform).
# Transforms follow the Iceberg spec, for example "month" or "bucket[4]". Partition field IDs
# start at 1000 by Iceberg convention, so they never collide with schema field IDs.
#
# The ten columns of ADR-0005 and its partition spec month(created_at), bucket(4, repo_id).
# A required column rejects null on write: `action` is optional because most event types have none.
SCHEMA_FIELDS: list[tuple[int, str, bool, str]] = [
    (1, "event_id", True, "long"),
    (2, "event_type", True, "string"),
    (3, "action", False, "string"),
    (4, "repo_id", True, "long"),
    (5, "repo_name", True, "string"),
    (6, "repo_owner", True, "string"),
    (7, "actor_key", True, "string"),
    (8, "actor_login", True, "string"),
    (9, "is_bot", True, "boolean"),
    (10, "created_at", True, "timestamptz"),
]
PARTITION_FIELDS: list[tuple[int, str, int, str]] = [
    (1000, "created_at_month", 10, "month"),
    (1001, "repo_id_bucket", 4, "bucket[4]"),
]


class Catalog(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, bucket: s3.Bucket) -> None:
        super().__init__(scope, construct_id)

        account = Stack.of(self).account

        self.database = glue.CfnDatabase(
            self,
            "Database",
            catalog_id=account,
            database_input=glue.CfnDatabase.DatabaseInputProperty(
                name=DATABASE_NAME,
                description="Agent growth lakehouse: GitHub events of the selected repositories.",
            ),
        )

        self.events_location = f"s3://{bucket.bucket_name}/{WAREHOUSE_PREFIX}{EVENTS_TABLE_NAME}"

        self.events_table = glue.CfnTable(
            self,
            "EventsTable",
            catalog_id=account,
            database_name=DATABASE_NAME,
            name=EVENTS_TABLE_NAME,
            open_table_format_input=glue.CfnTable.OpenTableFormatInputProperty(
                iceberg_input=glue.CfnTable.IcebergInputProperty(
                    # CREATE is the only value CloudFormation accepts: it writes the first metadata
                    # file. Later schema changes are made with Spark, not by editing this list.
                    metadata_operation="CREATE",
                    version="2",
                    iceberg_table_input=glue.CfnTable.IcebergTableInputProperty(
                        location=self.events_location,
                        schema=glue.CfnTable.IcebergSchemaProperty(
                            schema_id=0,
                            type="struct",
                            fields=[
                                glue.CfnTable.IcebergStructFieldProperty(
                                    id=field_id, name=name, required=required, type=iceberg_type
                                )
                                for field_id, name, required, iceberg_type in SCHEMA_FIELDS
                            ],
                        ),
                        partition_spec=glue.CfnTable.IcebergPartitionSpecProperty(
                            spec_id=0,
                            fields=[
                                glue.CfnTable.IcebergPartitionFieldProperty(
                                    field_id=field_id, name=name, source_id=source_id, transform=transform
                                )
                                for field_id, name, source_id, transform in PARTITION_FIELDS
                            ],
                        ),
                    ),
                )
            ),
        )
        # The table can only be created once the database exists.
        self.events_table.add_resource_dependency(self.database)

        CfnOutput(self, "DatabaseName", value=DATABASE_NAME)
