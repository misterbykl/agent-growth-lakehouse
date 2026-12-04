"""Template tests for the Lake Formation set-up and the two restricted roles (ADR-0008)."""

import csv
import json
from pathlib import Path

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME, PARTITION_FIELDS, SCHEMA_FIELDS, WAREHOUSE_PREFIX
from infra.governance import (
    NO_USER_NAME_ROLE,
    ORGANISATION_ROLE,
    USER_NAME_COLUMNS,
    VENDOR_OWNERS,
    organisation_row_filter,
)
from infra.lakehouse_stack import LakehouseStack
from infra.query import RESULTS_PREFIX

REPOS_CSV = Path(__file__).parents[3] / "reference" / "repos.csv"
ROLES = (ORGANISATION_ROLE, NO_USER_NAME_ROLE)


def _template() -> Template:
    return Template.from_stack(LakehouseStack(cdk.App(), "TestStack"))


def _filters(template: Template) -> dict[str, dict]:
    filters = template.find_resources("AWS::LakeFormation::DataCellsFilter").values()
    return {f["Properties"]["Name"]: f["Properties"] for f in filters}


def _role_statements(template: Template, role: str) -> list[dict]:
    """The IAM statements of one restricted role, found by the role's logical ID."""
    marker = "Governance" + "".join(part.capitalize() for part in role.split("-")) + "Role"
    policies = [
        policy["Properties"]["PolicyDocument"]["Statement"]
        for policy in template.find_resources("AWS::IAM::Policy").values()
        if any(marker in json.dumps(ref) for ref in policy["Properties"]["Roles"])
    ]
    assert len(policies) == 1
    return policies[0]


def _actions(statement: dict) -> list[str]:
    actions = statement["Action"]
    return [actions] if isinstance(actions, str) else actions


# --- The filter list and expression ---------------------------------------------------------


def test_vendor_owners_follow_the_repository_list():
    # The filter cannot read repos.csv, so the list is a copy. It must not drift.
    with REPOS_CSV.open() as file:
        owners = {row["full_name"].split("/")[0] for row in csv.DictReader(file) if row["vendor_owned"] == "true"}
    assert set(VENDOR_OWNERS) == owners


def test_row_filter_names_the_column_and_every_owner():
    expression = organisation_row_filter(["anthropics", "openai"])
    assert "repo_owner" in expression
    assert "'anthropics'" in expression
    assert "'openai'" in expression


def test_row_filter_names_no_owner_that_was_not_given():
    assert "'openai'" not in organisation_row_filter(["anthropics"])


def test_row_filter_is_sql_and_not_a_python_list():
    # SQL writes a list of values in round brackets.
    expression = organisation_row_filter(["anthropics", "openai"])
    assert "[" not in expression and "]" not in expression
    assert "(" in expression and ")" in expression


def test_row_filter_refuses_an_empty_list():
    # `repo_owner IN ()` is not valid, and a filter that matches nothing hides a mistake.
    try:
        organisation_row_filter([])
    except ValueError:
        return
    raise AssertionError("an empty owner list must raise ValueError")


def test_user_name_column_can_be_hidden():
    # A column filter cannot hide a partition key, and the column must exist.
    names = {name: field_id for field_id, name, _, _ in SCHEMA_FIELDS}
    partition_sources = {source_id for _, _, source_id, _ in PARTITION_FIELDS}
    for column in USER_NAME_COLUMNS:
        assert column in names
        assert names[column] not in partition_sources


# --- Registration and settings --------------------------------------------------------------


def test_warehouse_is_registered_in_hybrid_mode_with_the_stacks_role():
    template = _template()
    resources = list(template.find_resources("AWS::LakeFormation::Resource").values())
    assert len(resources) == 1
    properties = resources[0]["Properties"]
    assert properties["HybridAccessEnabled"] is True
    assert properties["UseServiceLinkedRole"] is False
    assert "RegistrationRole" in json.dumps(properties["RoleArn"])
    assert json.dumps(properties["ResourceArn"]).rstrip('"]}').endswith("/" + WAREHOUSE_PREFIX.rstrip("/"))


def test_settings_add_administrators_and_replace_none():
    # The settings are account-wide: REPLACE would remove administrators the stack does not know.
    settings = list(_template().find_resources("AWS::LakeFormation::DataLakeSettings").values())
    assert len(settings) == 1
    assert settings[0]["Properties"]["MutationType"] == "APPEND"


# --- Filters and grants ---------------------------------------------------------------------


def test_organisation_filter_restricts_rows_and_no_column():
    properties = _filters(_template())["vendor_owned_organisations"]
    assert properties["RowFilter"] == {"FilterExpression": organisation_row_filter(VENDOR_OWNERS)}
    assert properties["ColumnWildcard"] == {}


def test_no_user_name_filter_restricts_the_column_and_no_row():
    properties = _filters(_template())["without_user_name"]
    assert properties["RowFilter"] == {"AllRowsWildcard": {}}
    assert properties["ColumnWildcard"] == {"ExcludedColumnNames": USER_NAME_COLUMNS}


def test_both_filters_are_on_the_events_table():
    for properties in _filters(_template()).values():
        assert properties["DatabaseName"] == DATABASE_NAME
        assert properties["TableName"] == EVENTS_TABLE_NAME


def test_each_role_is_granted_select_on_one_filter_only():
    grants = list(_template().find_resources("AWS::LakeFormation::PrincipalPermissions").values())
    assert len(grants) == len(ROLES)
    granted = set()
    for grant in grants:
        properties = grant["Properties"]
        assert properties["Permissions"] == ["SELECT"]
        assert properties["PermissionsWithGrantOption"] == []
        # A grant on a filter, never on the table or the database.
        assert list(properties["Resource"]) == ["DataCellsFilter"]
        granted.add(properties["Resource"]["DataCellsFilter"]["Name"])
    assert granted == {"vendor_owned_organisations", "without_user_name"}


# --- The roles' IAM permissions -------------------------------------------------------------


def test_roles_reach_s3_objects_in_their_own_result_prefix_only():
    template = _template()
    for role in ROLES:
        own_prefix = f"/{RESULTS_PREFIX}{role}/*"
        for statement in _role_statements(template, role):
            if not any(action.startswith("s3:") and "Object" in action for action in _actions(statement)):
                continue
            assert json.dumps(statement["Resource"]).rstrip('"]}').endswith(own_prefix)


def test_roles_list_the_bucket_under_their_own_result_prefix_only():
    template = _template()
    for role in ROLES:
        listing = [s for s in _role_statements(template, role) if "s3:ListBucket" in _actions(s)]
        assert len(listing) == 1
        assert listing[0]["Condition"] == {"StringLike": {"s3:prefix": [f"{RESULTS_PREFIX}{role}/*"]}}


def test_roles_have_no_wildcard_s3_action():
    template = _template()
    for role in ROLES:
        for statement in _role_statements(template, role):
            assert not any(action.startswith("s3:") and "*" in action for action in _actions(statement))


def test_roles_use_athena_in_their_own_workgroup_only():
    template = _template()
    for role in ROLES:
        athena = [s for s in _role_statements(template, role) if any(a.startswith("athena:") for a in _actions(s))]
        assert len(athena) == 1
        assert json.dumps(athena[0]["Resource"]).rstrip('"]}').endswith(f":workgroup/agent-growth-lakehouse-{role}")


def test_roles_may_ask_lake_formation_for_credentials():
    template = _template()
    for role in ROLES:
        actions = [action for statement in _role_statements(template, role) for action in _actions(statement)]
        assert "lakeformation:GetDataAccess" in actions


def test_roles_cannot_write_to_the_catalog():
    template = _template()
    for role in ROLES:
        for statement in _role_statements(template, role):
            for action in _actions(statement):
                if action.startswith("glue:"):
                    assert action.startswith("glue:Get")


# --- Workgroups and opt-ins -----------------------------------------------------------------


def test_each_role_has_a_workgroup_with_its_own_result_prefix():
    workgroups = _template().find_resources("AWS::Athena::WorkGroup").values()
    locations = {
        w["Properties"]["Name"]: json.dumps(
            w["Properties"]["WorkGroupConfiguration"]["ResultConfiguration"]["OutputLocation"]
        )
        for w in workgroups
    }
    for role in ROLES:
        assert f"/{RESULTS_PREFIX}{role}/" in locations[f"agent-growth-lakehouse-{role}"]
    assert len(set(locations.values())) == len(locations)


def test_restricted_workgroups_enforce_their_configuration_and_go_with_the_stack():
    for workgroup in _template().find_resources("AWS::Athena::WorkGroup").values():
        properties = workgroup["Properties"]
        assert properties["WorkGroupConfiguration"]["EnforceWorkGroupConfiguration"] is True
        assert properties["RecursiveDeleteOption"] is True


def test_every_opt_in_is_undone_on_delete():
    opt_ins = list(_template().find_resources("Custom::AWS").values())
    assert len(opt_ins) == len(ROLES)
    for opt_in in opt_ins:
        properties = opt_in["Properties"]
        assert "createLakeFormationOptIn" in json.dumps(properties["Create"])
        assert "deleteLakeFormationOptIn" in json.dumps(properties["Delete"])
        assert EVENTS_TABLE_NAME in json.dumps(properties["Create"])


def test_opt_ins_are_created_and_deleted_one_at_a_time():
    # Lake Formation refuses concurrent changes to the opt-ins of one table (cdk destroy, 2026-12-04).
    opt_ins = _template().find_resources("Custom::AWS")
    chained = [o for o in opt_ins.values() if set(o.get("DependsOn", [])) & set(opt_ins)]
    assert len(chained) == len(opt_ins) - 1


def test_opt_in_log_group_is_removed_with_the_stack():
    log_groups = _template().find_resources("AWS::Logs::LogGroup")
    opt_in_logs = [group for logical_id, group in log_groups.items() if "OptInLogs" in logical_id]
    assert len(opt_in_logs) == 1
    assert opt_in_logs[0]["DeletionPolicy"] == "Delete"
