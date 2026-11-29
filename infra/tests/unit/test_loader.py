"""Template tests for the Glue job that loads the events table (issue #9)."""

import json

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME
from infra.lakehouse_stack import LakehouseStack
from infra.loader import LOG_GROUP_PREFIX

# Flex costs USD 0.29 per DPU-hour in eu-central-1 (2026-11)
FLEX_USD_PER_DPU_HOUR = 0.29
# A G.1X worker is 1 DPU, the timeout is in minutes. Today: 10 × 0.5 h × 0.29 = USD 1.45.
# The limit leaves room to raise the workers or the timeout by half, not both.
MAX_USD_PER_RUN = 2.175


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    cdk.Tags.of(app).add("project", "agent-growth-lakehouse")
    return Template.from_stack(stack)


def _job(template: Template) -> dict:
    jobs = template.find_resources("AWS::Glue::Job")
    assert len(jobs) == 1
    return next(iter(jobs.values()))["Properties"]


def _job_policy(template: Template) -> str:
    # The role's inline policy, as text: enough to check which resources it names.
    role_id = next(iter(template.find_resources("AWS::IAM::Role", {"Properties": {"AssumeRolePolicyDocument": {
        "Statement": [Match.object_like({"Principal": {"Service": "glue.amazonaws.com"}})]}}})))
    policies = template.find_resources("AWS::IAM::Policy", {"Properties": {"Roles": [{"Ref": role_id}]}})
    assert len(policies) == 1
    return json.dumps(next(iter(policies.values()))["Properties"]["PolicyDocument"])


def test_job_runs_spark_on_glue_5_with_iceberg():
    job = _job(_template())
    assert job["Command"]["Name"] == "glueetl"
    assert job["GlueVersion"] == "5.0"
    assert job["DefaultArguments"]["--datalake-formats"] == "iceberg"


def test_job_is_bounded():
    # Cost guard: the smallest worker type, Flex pricing and no automatic retry.
    job = _job(_template())
    assert job["WorkerType"] == "G.1X"
    assert job["ExecutionClass"] == "FLEX"
    assert job["MaxRetries"] == 0


def test_one_run_cannot_cost_more_than_the_limit():
    # The worst case is a run that hangs until the timeout with every worker billed.
    job = _job(_template())
    # A G.1X worker is 1 DPU, the timeout is in minutes. Today: 10 × 0.5 h × 0.29 = USD 1.45.
    # The limit leaves room to raise the workers or the timeout by half, not both.
    assert (job["NumberOfWorkers"] * (job["Timeout"] / 60) * FLEX_USD_PER_DPU_HOUR) <= MAX_USD_PER_RUN


def test_only_one_run_at_a_time():
    assert _job(_template())["ExecutionProperty"]["MaxConcurrentRuns"] == 1


def test_window_is_not_a_default_argument():
    # Every run names its window; a default would load it again by accident.
    arguments = _job(_template())["DefaultArguments"]
    assert "--start" not in arguments
    assert "--end" not in arguments
    assert arguments["--job-bookmark-option"] == "job-bookmark-disable"


def test_job_targets_the_events_table():
    arguments = _job(_template())["DefaultArguments"]
    assert arguments["--database"] == DATABASE_NAME
    assert arguments["--table"] == EVENTS_TABLE_NAME


def test_secret_is_passed_by_name_not_arn():
    # The ARN contains the account ID, and `aws glue get-job` prints the arguments.
    # CDK derives the name by splitting the ARN; a plain Ref to the secret would be the ARN itself.
    secret_id = _job(_template())["DefaultArguments"]["--secret_id"]
    assert "Ref" not in secret_id
    assert "Fn::Split" in json.dumps(secret_id)


def test_log_groups_are_in_the_stack():
    # Defined in the stack, so `cdk destroy` removes them; Glue would otherwise create them at runtime.
    template = _template()
    assert _job(template)["DefaultArguments"]["--custom-logGroup-prefix"] == LOG_GROUP_PREFIX
    for stream in ("output", "error"):
        template.has_resource(
            "AWS::Logs::LogGroup",
            {"Properties": {"LogGroupName": f"{LOG_GROUP_PREFIX}/{stream}"}, "DeletionPolicy": "Delete"},
        )


def test_role_can_read_the_secret():
    assert "secretsmanager:GetSecretValue" in _job_policy(_template())


def test_role_writes_only_under_the_warehouse_prefix():
    policy = json.loads(_job_policy(_template()))
    for statement in policy["Statement"]:
        actions = statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        if any(action.startswith("s3:Put") or action.startswith("s3:Delete") for action in actions):
            assert "warehouse/*" in json.dumps(statement["Resource"])


def test_role_has_no_wildcard_glue_access():
    policy = json.loads(_job_policy(_template()))
    glue_statements = [s for s in policy["Statement"] if any(a.startswith("glue:") for a in s["Action"])]
    assert glue_statements
    for statement in glue_statements:
        assert "glue:*" not in statement["Action"]
        assert f"table/{DATABASE_NAME}/{EVENTS_TABLE_NAME}" in json.dumps(statement["Resource"])
