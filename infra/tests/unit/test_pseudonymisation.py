"""Template tests for the HMAC key secret (issue #9, ADR-0005)."""

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.lakehouse_stack import LakehouseStack

# 32 characters from letters and digits is about 190 bits, above the 128 bits usually asked of a key.
MIN_KEY_LENGTH = 32


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    cdk.Tags.of(app).add("project", "agent-growth-lakehouse")
    return Template.from_stack(stack)


def _secret(template: Template) -> dict:
    secrets = template.find_resources("AWS::SecretsManager::Secret")
    assert len(secrets) == 1
    return next(iter(secrets.values()))


def test_key_is_generated_by_secrets_manager():
    # A value in the template would be visible in cdk.out, in CloudFormation and in git.
    properties = _secret(_template())["Properties"]
    assert "SecretString" not in properties
    assert "GenerateSecretString" in properties


def test_key_is_long_enough():
    generator = _secret(_template())["Properties"]["GenerateSecretString"]
    assert generator.get("PasswordLength", 32) >= MIN_KEY_LENGTH


def test_key_is_removed_by_cdk_destroy():
    secret = _secret(_template())
    assert secret["DeletionPolicy"] == "Delete"
    assert secret["UpdateReplacePolicy"] == "Delete"


def test_key_has_no_fixed_name():
    # A generated name cannot clash with another secret in the account.
    assert "Name" not in _secret(_template())["Properties"]


def test_key_carries_budget_tag():
    tags = _secret(_template())["Properties"]["Tags"]
    assert {"Key": "project", "Value": "agent-growth-lakehouse"} in tags


def test_no_output_exposes_the_secret():
    # A secret ARN contains the account ID; the job gets it through the stack, not from an output.
    outputs = _template().to_json().get("Outputs", {})
    secret_id = next(iter(_template().find_resources("AWS::SecretsManager::Secret")))
    assert all(secret_id not in str(output) for output in outputs.values())
