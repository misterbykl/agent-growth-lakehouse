"""Template tests for the coverage tables (issue #10, ADR-0002)."""

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.catalog import DATABASE_NAME, WAREHOUSE_PREFIX
from infra.coverage import (
    PR_COUNTS_COLUMNS,
    PR_COUNTS_PREFIX,
    PR_COUNTS_TABLE_NAME,
    SOURCE_COVERAGE_FIELDS,
    SOURCE_COVERAGE_TABLE_NAME,
)
from infra.lakehouse_stack import RAW_PREFIX, LakehouseStack


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    return Template.from_stack(stack)


def _pr_counts(template: Template) -> dict:
    tables = template.find_resources(
        "AWS::Glue::Table", {"Properties": {"TableInput": {"Name": PR_COUNTS_TABLE_NAME}}}
    )
    assert len(tables) == 1
    return next(iter(tables.values()))


def _source_coverage(template: Template) -> dict:
    tables = template.find_resources("AWS::Glue::Table", {"Properties": {"Name": SOURCE_COVERAGE_TABLE_NAME}})
    assert len(tables) == 1
    return next(iter(tables.values()))


def test_api_counts_are_kept_outside_the_raw_prefix():
    # Objects under raw/ expire after 7 days; the API responses cannot be fetched again.
    template = _template()
    location = _pr_counts(template)["Properties"]["TableInput"]["StorageDescriptor"]["Location"]
    bucket_id = next(iter(template.find_resources("AWS::S3::Bucket")))
    assert location == {"Fn::Join": ["", ["s3://", {"Ref": bucket_id}, f"/{PR_COUNTS_PREFIX}"]]}
    assert not PR_COUNTS_PREFIX.startswith(RAW_PREFIX)


def test_api_counts_table_reads_json_with_the_columns_the_script_writes():
    descriptor = _pr_counts(_template())["Properties"]["TableInput"]["StorageDescriptor"]
    assert descriptor["SerdeInfo"]["SerializationLibrary"] == "org.openx.data.jsonserde.JsonSerDe"
    assert [column["Name"] for column in descriptor["Columns"]] == [name for name, _ in PR_COUNTS_COLUMNS]
    # The record written by scripts/fetch_pr_counts.py.
    assert {name for name, _ in PR_COUNTS_COLUMNS} == {"repo_id", "full_name", "month", "pull_requests", "fetched_at"}


def test_source_coverage_is_an_iceberg_table_in_the_warehouse():
    template = _template()
    iceberg = _source_coverage(template)["Properties"]["OpenTableFormatInput"]["IcebergInput"]
    bucket_id = next(iter(template.find_resources("AWS::S3::Bucket")))
    assert iceberg["MetadataOperation"] == "CREATE"
    assert iceberg["Version"] == "2"
    assert iceberg["IcebergTableInput"]["Location"] == {
        "Fn::Join": ["", ["s3://", {"Ref": bucket_id}, f"/{WAREHOUSE_PREFIX}{SOURCE_COVERAGE_TABLE_NAME}"]]
    }


def test_source_coverage_is_identified_by_repository_and_month():
    fields = {name: (required, iceberg_type) for _, name, required, iceberg_type in SOURCE_COVERAGE_FIELDS}
    assert fields["repo_id"] == (True, "long")
    assert fields["month"] == (True, "date")
    assert len({field_id for field_id, *_ in SOURCE_COVERAGE_FIELDS}) == len(SOURCE_COVERAGE_FIELDS)


def test_coverage_is_optional_because_a_month_can_have_no_pull_request():
    fields = {name: required for _, name, required, _ in SOURCE_COVERAGE_FIELDS}
    assert fields["coverage"] is False
    assert fields["archive_pull_requests"] is True
    assert fields["api_pull_requests"] is True


def test_both_tables_are_in_the_database_and_wait_for_it():
    template = _template()
    database_id = next(iter(template.find_resources("AWS::Glue::Database")))
    for table in (_pr_counts(template), _source_coverage(template)):
        assert table["Properties"]["DatabaseName"] == DATABASE_NAME
        assert database_id in table["DependsOn"]
