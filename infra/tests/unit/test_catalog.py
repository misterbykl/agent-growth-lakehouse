"""Template tests for the Glue database and the Iceberg events table (issue #9, ADR-0005)."""

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.catalog import (
    DATABASE_NAME,
    EVENTS_TABLE_NAME,
    PARTITION_FIELDS,
    SCHEMA_FIELDS,
    WAREHOUSE_PREFIX,
)
from infra.lakehouse_stack import RAW_PREFIX, LakehouseStack

# The ten columns decided in ADR-0005.
ADR_0005_COLUMNS = {
    "event_id",
    "event_type",
    "action",
    "repo_id",
    "repo_name",
    "repo_owner",
    "actor_key",
    "actor_login",
    "is_bot",
    "created_at",
}


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    return Template.from_stack(stack)


def _events_table(template: Template) -> dict:
    tables = template.find_resources("AWS::Glue::Table", {"Properties": {"Name": EVENTS_TABLE_NAME}})
    assert len(tables) == 1
    return next(iter(tables.values()))


def _iceberg_input(template: Template) -> dict:
    properties = _events_table(template)["Properties"]
    assert properties["DatabaseName"] == DATABASE_NAME
    return properties["OpenTableFormatInput"]["IcebergInput"]


def test_schema_has_exactly_the_adr_columns():
    assert {name for _, name, _, _ in SCHEMA_FIELDS} == ADR_0005_COLUMNS
    assert len(SCHEMA_FIELDS) == len(ADR_0005_COLUMNS)


def test_schema_field_ids_are_unique():
    ids = [field_id for field_id, _, _, _ in SCHEMA_FIELDS]
    assert len(ids) == len(set(ids))


def test_partition_spec_is_month_and_four_buckets_of_repo_id():
    ids_by_name = {name: field_id for field_id, name, _, _ in SCHEMA_FIELDS}
    spec = {(source_id, transform) for _, _, source_id, transform in PARTITION_FIELDS}
    assert spec == {(ids_by_name["created_at"], "month"), (ids_by_name["repo_id"], "bucket[4]")}


def test_partition_field_ids_do_not_collide_with_schema_ids():
    schema_ids = {field_id for field_id, _, _, _ in SCHEMA_FIELDS}
    partition_ids = [field_id for field_id, _, _, _ in PARTITION_FIELDS]
    assert len(partition_ids) == len(set(partition_ids))
    assert schema_ids.isdisjoint(partition_ids)


def test_partition_sources_are_required_columns():
    # A partition value computed from a missing column would put events in a null partition.
    required = {field_id for field_id, _, is_required, _ in SCHEMA_FIELDS if is_required}
    assert all(source_id in required for _, _, source_id, _ in PARTITION_FIELDS)


def test_action_is_optional():
    # PushEvent, CreateEvent, DeleteEvent and ForkEvent have no payload.action; a required column
    # would make the job fail on the first of them.
    assert ("action", False) in {(name, required) for _, name, required, _ in SCHEMA_FIELDS}


def test_actor_key_holds_a_full_hmac_digest():
    # HMAC-SHA256 is 256 bits (64 hex characters); a long would keep only 64 of them.
    assert ("actor_key", "string") in {(name, iceberg_type) for _, name, _, iceberg_type in SCHEMA_FIELDS}


def test_table_is_created_as_iceberg_v2():
    iceberg = _iceberg_input(_template())
    assert iceberg["MetadataOperation"] == "CREATE"
    assert iceberg["Version"] == "2"


def test_table_schema_and_spec_reach_the_template():
    table_input = _iceberg_input(_template())["IcebergTableInput"]
    assert len(table_input["Schema"]["Fields"]) == len(SCHEMA_FIELDS)
    assert len(table_input["PartitionSpec"]["Fields"]) == len(PARTITION_FIELDS)


def test_table_lives_outside_the_raw_prefix():
    # Objects under raw/ expire after 7 days; the table's files must not.
    template = _template()
    location = _iceberg_input(template)["IcebergTableInput"]["Location"]
    bucket_id = next(iter(template.find_resources("AWS::S3::Bucket")))
    assert location == {"Fn::Join": ["", ["s3://", {"Ref": bucket_id}, f"/{WAREHOUSE_PREFIX}{EVENTS_TABLE_NAME}"]]}
    assert not WAREHOUSE_PREFIX.startswith(RAW_PREFIX)


def test_table_depends_on_the_database():
    template = _template()
    database_id = next(iter(template.find_resources("AWS::Glue::Database")))
    assert database_id in _events_table(template)["DependsOn"]
