#!/usr/bin/env python3
import aws_cdk as cdk

from infra.lakehouse_stack import LakehouseStack

app = cdk.App()

# Environment-agnostic on purpose: the same template deploys to any account
# and region the CLI is configured for (see docs/project-brief.md, Constraints).
LakehouseStack(app, "AgentGrowthLakehouse")

# Every taggable resource gets this tag. The project budget filters costs by it,
# so the tag key and value must match the budget's cost filter exactly.
cdk.Tags.of(app).add("project", "agent-growth-lakehouse")

app.synth()
