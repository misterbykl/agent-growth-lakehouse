"""Template tests for the downloader (issue #5, ADR-0004)."""

import json

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from infra.downloader import HANDLER, MAX_CONCURRENCY, MAX_RECEIVE_COUNT, SEEDER_HANDLER
from infra.lakehouse_stack import LakehouseStack


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    cdk.Tags.of(app).add("project", "agent-growth-lakehouse")
    return Template.from_stack(stack)


def _function_by_handler(template: Template, handler: str) -> tuple[str, dict]:
    # The bucket's auto-delete provider is also a Lambda function; select ours by handler.
    functions = template.find_resources("AWS::Lambda::Function", {"Properties": {"Handler": handler}})
    assert len(functions) == 1
    return next(iter(functions.items()))


def _downloader_function(template: Template) -> dict:
    return _function_by_handler(template, HANDLER)[1]


def _work_queue(template: Template) -> dict:
    # The work queue is the one with a redrive policy; the dead-letter queue has none.
    queues = template.find_resources("AWS::SQS::Queue", {"Properties": {"RedrivePolicy": Match.any_value()}})
    assert len(queues) == 1
    return next(iter(queues.values()))


def test_queue_with_dead_letter_queue():
    template = _template()
    template.resource_count_is("AWS::SQS::Queue", 2)
    redrive = _work_queue(template)["Properties"]["RedrivePolicy"]
    assert redrive["maxReceiveCount"] == MAX_RECEIVE_COUNT


def test_visibility_timeout_is_at_least_six_times_function_timeout():
    # Shorter, and a message reappears while its first download still runs (ADR-0004).
    template = _template()
    function_timeout = _downloader_function(template)["Properties"]["Timeout"]
    visibility_timeout = _work_queue(template)["Properties"]["VisibilityTimeout"]
    assert visibility_timeout >= 6 * function_timeout


def test_function_runs_outside_any_vpc():
    # Inside a VPC the download would need a NAT Gateway (ADR-0001).
    template = _template()
    assert "VpcConfig" not in _downloader_function(template)["Properties"]
    template.resource_count_is("AWS::EC2::VPC", 0)
    template.resource_count_is("AWS::EC2::NatGateway", 0)


def test_one_file_per_invocation_with_a_concurrency_cap():
    _template().has_resource_properties(
        "AWS::Lambda::EventSourceMapping",
        {
            "BatchSize": 1,
            "ScalingConfig": {"MaximumConcurrency": MAX_CONCURRENCY},
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
        },
    )


def test_log_group_is_removed_with_the_stack():
    # A log group created at runtime survives `cdk destroy` (teardown experiment, 2026-11-19).
    template = _template()
    log_group_ref = _downloader_function(template)["Properties"]["LoggingConfig"]["LogGroup"]
    log_groups = template.find_resources("AWS::Logs::LogGroup")
    log_group = log_groups[log_group_ref["Ref"]]
    assert log_group["DeletionPolicy"] == "Delete"


def _s3_statements(template: Template) -> list[dict]:
    statements = []
    # Only the downloader's policies; other roles in the stack (the Glue job) write elsewhere.
    for logical_id, policy in template.find_resources("AWS::IAM::Policy").items():
        if not logical_id.startswith("Downloader"):
            continue
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = statement["Action"]
            actions = actions if isinstance(actions, list) else [actions]
            if any(action.startswith("s3:") for action in actions):
                statements.append({**statement, "Action": actions})
    return statements


def test_function_writes_only_under_raw_prefix():
    for statement in _s3_statements(_template()):
        assert "s3:*" not in statement["Action"]
        if "s3:PutObject" in statement["Action"]:
            resources = statement["Resource"]
            resources = resources if isinstance(resources, list) else [resources]
            for resource in resources:
                assert json.dumps(resource).endswith('"/raw/*"]]}')


def test_function_can_check_whether_a_key_exists():
    # Without s3:ListBucket, S3 answers 403 instead of 404 for a missing key.
    actions = {action for statement in _s3_statements(_template()) for action in statement["Action"]}
    assert "s3:GetObject*" in actions
    assert "s3:List*" in actions


def test_downloader_resources_carry_budget_tag():
    template = _template()
    tag = Match.array_with([{"Key": "project", "Value": "agent-growth-lakehouse"}])
    for resource_type in ("AWS::SQS::Queue", "AWS::Logs::LogGroup"):
        template.all_resources_properties(resource_type, {"Tags": tag})
    # Only our function: the bucket's auto-delete provider is created untagged by CDK.
    tags = _downloader_function(template)["Properties"]["Tags"]
    assert {"Key": "project", "Value": "agent-growth-lakehouse"} in tags


def test_seeder_has_no_trigger():
    # Deploying must not start the backfill: the only event source mapping feeds the downloader.
    template = _template()
    downloader_id, _ = _function_by_handler(template, HANDLER)
    mappings = template.find_resources("AWS::Lambda::EventSourceMapping")
    assert len(mappings) == 1
    assert next(iter(mappings.values()))["Properties"]["FunctionName"] == {"Ref": downloader_id}


def test_seeder_can_only_send_to_the_work_queue():
    template = _template()
    _, seeder = _function_by_handler(template, SEEDER_HANDLER)
    role_ref = seeder["Properties"]["Role"]["Fn::GetAtt"][0]
    policies = [
        policy
        for policy in template.find_resources("AWS::IAM::Policy").values()
        if {"Ref": role_ref} in policy["Properties"]["Roles"]
    ]
    actions = {
        action
        for policy in policies
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
        for action in (statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]])
    }
    assert "sqs:SendMessage" in actions
    assert not any(action.startswith("s3:") for action in actions)


def test_seeder_runs_outside_any_vpc_and_its_logs_are_removed():
    template = _template()
    _, seeder = _function_by_handler(template, SEEDER_HANDLER)
    assert "VpcConfig" not in seeder["Properties"]
    log_group_ref = seeder["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
    assert template.find_resources("AWS::Logs::LogGroup")[log_group_ref]["DeletionPolicy"] == "Delete"
