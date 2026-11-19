import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from infra.lakehouse_stack import RAW_PREFIX, RAW_RETENTION_DAYS, LakehouseStack


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    cdk.Tags.of(app).add("project", "agent-growth-lakehouse")
    return Template.from_stack(stack)


def test_single_lake_bucket():
    _template().resource_count_is("AWS::S3::Bucket", 1)


def test_raw_prefix_uses_forward_slash():
    # S3 keys use "/"; a "raw\" prefix would silently match nothing.
    assert RAW_PREFIX == "raw/"


def test_lifecycle_expires_only_raw_layer():
    # ADR-0001: raw data expires after 7 days; other prefixes are untouched.
    _template().has_resource_properties(
        "AWS::S3::Bucket",
        {
            "LifecycleConfiguration": {
                "Rules": Match.array_with(
                    [
                        Match.object_like(
                            {
                                "Prefix": RAW_PREFIX,
                                "ExpirationInDays": RAW_RETENTION_DAYS,
                                "Status": "Enabled",
                            }
                        )
                    ]
                )
            }
        },
    )


def test_bucket_is_not_public():
    _template().has_resource_properties(
        "AWS::S3::Bucket",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            }
        },
    )


def test_bucket_is_deleted_with_the_stack():
    # Teardown experiment, round 1: with the default Retain policy, `cdk destroy`
    # reported success but left the bucket and its objects in the account.
    _template().has_resource(
        "AWS::S3::Bucket",
        {"DeletionPolicy": "Delete", "UpdateReplacePolicy": "Delete"},
    )


def test_bucket_is_emptied_before_deletion():
    # CloudFormation cannot delete a non-empty bucket; this custom resource empties it.
    _template().resource_count_is("Custom::S3AutoDeleteObjects", 1)


def test_bucket_carries_budget_tag():
    _template().has_resource_properties(
        "AWS::S3::Bucket",
        {"Tags": Match.array_with([{"Key": "project", "Value": "agent-growth-lakehouse"}])},
    )
