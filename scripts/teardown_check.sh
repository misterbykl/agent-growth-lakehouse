#!/usr/bin/env bash
# Lists what is left of the project in the account and region of the calling shell. Read-only.
# Run it before and after `cdk destroy` and compare (infra/README.md, "Full cleanup"):
#
#   aws-vault exec <profile> -- scripts/teardown_check.sh
#
# It prints names and counts only. ARNs are cut down to the part after the account ID, and any
# 12-digit number in a name is masked.
set -uo pipefail

section() { printf '\n== %s\n' "$1"; }
lines() { tr '\t' '\n' | sed '/^$/d;/^None$/d'; }

section "Region"
echo "${AWS_REGION:-${AWS_DEFAULT_REGION:-not set}}"

section "Stacks whose name starts with AgentGrowthLakehouse"
aws cloudformation list-stacks \
  --query "StackSummaries[?starts_with(StackName,'AgentGrowthLakehouse') && StackStatus!='DELETE_COMPLETE'].[StackName,StackStatus]" \
  --output text

section "Resources tagged project=agent-growth-lakehouse (type and name)"
aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=agent-growth-lakehouse \
  --query "ResourceTagMappingList[].ResourceARN" --output text | lines | cut -d: -f3,6- |
  sed -E 's/[0-9]{12}/<account>/g'

section "Buckets"
aws s3api list-buckets --query "Buckets[?starts_with(Name,'agentgrowthlakehouse')] | length(@)"

section "Log groups"
aws logs describe-log-groups --query "logGroups[].logGroupName" --output text | lines |
  grep -i -E 'agentgrowthlakehouse|agent-growth-lakehouse|aws-glue' || true

section "IAM roles whose name starts with AgentGrowthLakehouse"
aws iam list-roles --query "Roles[?starts_with(RoleName,'AgentGrowthLakehouse')].RoleName" --output text | lines

section "Glue databases"
aws glue get-databases --query "DatabaseList[].Name" --output text | lines

section "Athena workgroups"
aws athena list-work-groups --query "WorkGroups[].Name" --output text | lines

section "Secrets, including those waiting for deletion"
aws secretsmanager list-secrets --include-planned-deletion --query "length(SecretList)"

section "Lake Formation: registered locations"
aws lakeformation list-resources --query "length(ResourceInfoList)"

section "Lake Formation: administrators"
aws lakeformation get-data-lake-settings --query "length(DataLakeSettings.DataLakeAdmins)"

section "Lake Formation: permissions visible to this caller"
aws lakeformation list-permissions --query "length(PrincipalResourcePermissions)"
# Who holds what: principal, kind of resource, permissions.
aws lakeformation list-permissions --output text \
  --query "PrincipalResourcePermissions[].[Principal.DataLakePrincipalIdentifier, keys(Resource)[0], join(',', Permissions)]" |
  sed -E 's/[0-9]{12}/<account>/g'

section "Lake Formation: opt-ins (needs a Lake Formation administrator)"
aws lakeformation list-lake-formation-opt-ins --query "length(LakeFormationOptInsInfoList)" 2>&1 |
  sed -E 's/[0-9]{12}/<account>/g' | tail -1
