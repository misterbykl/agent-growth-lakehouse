#!/usr/bin/env bash
# Runs one Athena statement with the credentials of the calling shell and prints the result as
# tab-separated rows, or the reason why the query failed.
#
#   scripts/athena_query.sh <workgroup> "<sql>"
#
# Used to run the same query as different roles (sql/access_control.sql, ADR-0008):
#
#   aws-vault exec <profile> -- scripts/athena_query.sh agent-growth-lakehouse-organisation "SELECT 1"
set -euo pipefail

workgroup="$1"
sql="$2"

id=$(aws athena start-query-execution --work-group "$workgroup" --query-string "$sql" \
  --query QueryExecutionId --output text)

while true; do
  state=$(aws athena get-query-execution --query-execution-id "$id" \
    --query QueryExecution.Status.State --output text)
  case "$state" in
    SUCCEEDED) break ;;
    FAILED | CANCELLED)
      aws athena get-query-execution --query-execution-id "$id" \
        --query QueryExecution.Status.StateChangeReason --output text
      exit 1
      ;;
    *) sleep 1 ;;
  esac
done

aws athena get-query-results --query-execution-id "$id" --output json | python3 -c '
import json, sys
for row in json.load(sys.stdin)["ResultSet"]["Rows"]:
    print("\t".join(cell.get("VarCharValue", "") for cell in row["Data"]))
'
