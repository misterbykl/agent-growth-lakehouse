"""The repository dimension (issue #11).

`repos` reads `reference/repos.csv` in place: one row per tracked repository, with the columns
the analysis groups by (`category`, `vendor_owned`, `cohort`). The file is copied to the bucket
by hand; the table is created by CloudFormation, so its schema is in the code and `cdk destroy`
removes it.
"""

from aws_cdk import Stack, aws_glue as glue, aws_s3 as s3
from constructs import Construct

from infra.catalog import DATABASE_NAME

REPOS_TABLE_NAME = "repos"
# A prefix of its own: Athena reads every file under a table's location, so the CSV must not
# share a folder with the API counts.
REPOS_PREFIX = "reference/repos/"

# Columns of `reference/repos.csv`, in the order of its header, as Hive types: (name, type).
# A CSV table is read by position, not by name.
REPOS_COLUMNS: list[tuple[str, str]] = [
    ("repo_id", "bigint"),
    ("full_name", "string"),
    ("category", "string"),
    ("vendor_owned", "boolean"),
    ("cohort", "string"),
    ("created_at", "date"),
]


class Reference(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, bucket: s3.IBucket, database: glue.CfnDatabase) -> None:
        super().__init__(scope, construct_id)

        self.repos_table = glue.CfnTable(
            self,
            "ReposTable",
            catalog_id=Stack.of(self).account,
            database_name=DATABASE_NAME,
            table_input=glue.CfnTable.TableInputProperty(
                name=REPOS_TABLE_NAME,
                description="The tracked repositories and their analysis dimensions, from reference/repos.csv.",
                table_type="EXTERNAL_TABLE",
                # Without this the header line would be read as a thirty-third repository.
                parameters={"classification": "csv", "skip.header.line.count": "1"},
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{bucket.bucket_name}/{REPOS_PREFIX}",
                    input_format="org.apache.hadoop.mapred.TextInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
                    # The file has no quoted fields, so the plain delimited reader is enough and
                    # keeps the column types; the CSV SerDe would read every column as a string.
                    serde_info=glue.CfnTable.SerdeInfoProperty(
                        serialization_library="org.apache.hadoop.hive.serde2.lazy.LazySimpleSerDe",
                        parameters={"field.delim": ","},
                    ),
                    columns=[glue.CfnTable.ColumnProperty(name=name, type=hive_type) for name, hive_type in REPOS_COLUMNS],
                ),
            ),
        )

        # A table can only be created once the database exists.
        self.repos_table.add_resource_dependency(database)
