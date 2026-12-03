"""Template tests for the repository dimension (issue #11)."""

import csv

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.catalog import DATABASE_NAME
from infra.coverage import PR_COUNTS_PREFIX
from infra.lakehouse_stack import RAW_PREFIX, LakehouseStack
from infra.loader import REPOS_CSV_PATH
from infra.reference import REPOS_COLUMNS, REPOS_PREFIX, REPOS_TABLE_NAME


def _repos(template: Template) -> dict:
    tables = template.find_resources("AWS::Glue::Table", {"Properties": {"TableInput": {"Name": REPOS_TABLE_NAME}}})
    assert len(tables) == 1
    return next(iter(tables.values()))


def _template() -> Template:
    return Template.from_stack(LakehouseStack(cdk.App(), "TestStack"))


def test_columns_follow_the_header_of_the_csv_file():
    # A CSV table is read by position: a reordered or added column in the file would shift every
    # value into the wrong column without an error.
    with REPOS_CSV_PATH.open(newline="") as file:
        header = next(csv.reader(file))
    assert [name for name, _ in REPOS_COLUMNS] == header


def test_the_file_has_no_quotes_or_extra_commas():
    # The plain delimited reader splits on every comma and does not understand quotes.
    lines = REPOS_CSV_PATH.read_text().splitlines()
    assert all('"' not in line for line in lines)
    assert all(line.count(",") == len(REPOS_COLUMNS) - 1 for line in lines)


def test_the_header_line_is_not_read_as_a_repository():
    table_input = _repos(_template())["Properties"]["TableInput"]
    assert table_input["Parameters"]["skip.header.line.count"] == "1"
    assert table_input["StorageDescriptor"]["SerdeInfo"]["Parameters"] == {"field.delim": ","}


def test_the_file_has_a_prefix_of_its_own_outside_raw():
    template = _template()
    location = _repos(template)["Properties"]["TableInput"]["StorageDescriptor"]["Location"]
    bucket_id = next(iter(template.find_resources("AWS::S3::Bucket")))
    assert location == {"Fn::Join": ["", ["s3://", {"Ref": bucket_id}, f"/{REPOS_PREFIX}"]]}
    assert not REPOS_PREFIX.startswith(RAW_PREFIX)
    # Athena reads every file under a location, also in subfolders.
    assert not REPOS_PREFIX.startswith(PR_COUNTS_PREFIX) and not PR_COUNTS_PREFIX.startswith(REPOS_PREFIX)


def test_the_table_is_in_the_database_and_waits_for_it():
    template = _template()
    table = _repos(template)
    database_id = next(iter(template.find_resources("AWS::Glue::Database")))
    assert table["Properties"]["DatabaseName"] == DATABASE_NAME
    assert database_id in table["DependsOn"]
