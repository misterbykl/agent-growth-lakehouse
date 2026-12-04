"""Template tests for the Athena workgroup (issue #18)."""

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from infra.lakehouse_stack import RAW_PREFIX, LakehouseStack
from infra.query import BYTES_SCANNED_CUTOFF_PER_QUERY, RESULTS_PREFIX, RESULTS_RETENTION_DAYS

# 10 MB is the smallest limit Athena accepts; it is also the minimum charge per query.
ATHENA_MIN_CUTOFF = 10_000_000
# Scanning the whole raw layer once (about 245 GiB, ADR-0001) must not be possible.
RAW_LAYER_BYTES = 245 * 1024**3


def _template() -> Template:
    app = cdk.App()
    stack = LakehouseStack(app, "TestStack")
    cdk.Tags.of(app).add("project", "agent-growth-lakehouse")
    return Template.from_stack(stack)


def _workgroup(template: Template) -> dict:
    # The stack has more workgroups (ADR-0008); this file tests the unrestricted one.
    workgroups = [
        workgroup["Properties"]
        for workgroup in template.find_resources("AWS::Athena::WorkGroup").values()
        if workgroup["Properties"]["Name"] == "agent-growth-lakehouse"
    ]
    assert len(workgroups) == 1
    return workgroups[0]


def test_workgroup_enforces_its_configuration():
    # Otherwise a client could send results elsewhere or skip the scan limit.
    config = _workgroup(_template())["WorkGroupConfiguration"]
    assert config["EnforceWorkGroupConfiguration"] is True


def test_results_go_to_their_own_prefix_of_the_lake_bucket():
    template = _template()
    location = _workgroup(template)["WorkGroupConfiguration"]["ResultConfiguration"]["OutputLocation"]
    bucket_id = next(iter(template.find_resources("AWS::S3::Bucket")))
    assert location == {"Fn::Join": ["", ["s3://", {"Ref": bucket_id}, f"/{RESULTS_PREFIX}"]]}
    assert RESULTS_PREFIX != RAW_PREFIX


def test_results_expire():
    _template().has_resource_properties(
        "AWS::S3::Bucket",
        {
            "LifecycleConfiguration": {
                "Rules": Match.array_with(
                    [
                        Match.object_like(
                            {"Prefix": RESULTS_PREFIX, "ExpirationInDays": RESULTS_RETENTION_DAYS, "Status": "Enabled"}
                        )
                    ]
                )
            }
        },
    )


def test_scan_limit_is_set_and_below_one_raw_layer_scan():
    cutoff = _workgroup(_template())["WorkGroupConfiguration"]["BytesScannedCutoffPerQuery"]
    assert cutoff == BYTES_SCANNED_CUTOFF_PER_QUERY
    assert ATHENA_MIN_CUTOFF <= cutoff < RAW_LAYER_BYTES


def test_workgroup_is_removed_with_the_stack():
    # Without recursive delete, a workgroup that holds saved queries blocks `cdk destroy`.
    assert _workgroup(_template())["RecursiveDeleteOption"] is True


def test_workgroup_carries_budget_tag():
    tags = _workgroup(_template())["Tags"]
    assert {"Key": "project", "Value": "agent-growth-lakehouse"} in tags
