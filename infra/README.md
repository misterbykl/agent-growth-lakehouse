# Infrastructure (AWS CDK, Python)

The whole lakehouse is defined here. Python and dependencies are managed with [uv](https://docs.astral.sh/uv/); the Python version is pinned in `.python-version` and exact dependency versions in `uv.lock`.

## Commands

Run from this directory:

```bash
uv sync                 # create .venv and install locked dependencies
uv run pytest           # unit tests against the synthesized template
cdk synth               # emit the CloudFormation template
cdk diff                # compare with the deployed stack
cdk deploy              # deploy to the account and region of the current AWS credentials
cdk destroy             # remove the stack
```

`cdk.json` runs the app with `uv run app.py`, so the CDK CLI always uses the project's pinned environment.

Every resource is tagged `project=agent-growth-lakehouse`; the project's cost budget filters on this tag.

## Raw layer contract

The downloader writes each GH Archive hour unchanged to `raw/YYYY-MM-DD-H.json.gz` in the lake bucket, for example `raw/2025-12-02-0.json.gz`. The hour has no leading zero, as in GH Archive's own file names. The Glue job reads this layout; changing it means changing the job ([ADR-0004](../docs/adr/0004-downloader.md)). Objects under `raw/` expire after 7 days ([ADR-0001](../docs/adr/0001-ingestion.md)).

## Processed layer

The Glue database `agent_growth_lakehouse` holds the Iceberg table `events`, stored under `warehouse/events/` in the lake bucket, outside the `raw/` lifecycle rule. CloudFormation creates the table with its schema and partition spec (`month(created_at)`, `bucket(4, repo_id)`), defined in `infra/catalog.py` ([ADR-0005](../docs/adr/0005-iceberg-table-design.md)). `SHOW CREATE TABLE` in Athena prints `created_at` as `timestamp` and leaves out which columns are required; the Iceberg metadata file under `warehouse/events/metadata/` holds the actual types (`created_at` is `timestamptz`).

### Loading

The Glue job `glue/load_events.py` loads a window of hours, both included, from `raw/` into the table ([ADR-0006](../docs/adr/0006-loading-job.md)). Its name is the stack output `LoaderJobName`:

```bash
aws glue start-job-run --job-name <LoaderJobName> --arguments '{"--start":"2025-12-02-0","--end":"2025-12-02-23"}'
```

A window can be loaded again: the job merges on `event_id` and only inserts events that are not in the table yet. A run fails if one of the window's files is missing. The script's own output is in the log group `/aws-glue/agent-growth-lakehouse/output`; Spark and Glue logs are in `/aws-glue/agent-growth-lakehouse/error`, also for successful runs.

## Local Spark

The Glue job's code can be tried on this machine with the same Spark minor version (3.5) and Iceberg version (1.7.1) as Glue 5.0. A file-based Iceberg catalog in `data/warehouse/` stands in for the Glue Data Catalog; IAM, S3 and Glue settings are only tested by a run on Glue. Java 11 or 17 is required.

```bash
uv sync --group spark            # PySpark and JupyterLab, kept out of the default install
uv run --group spark pytest      # also runs the transform tests, which are skipped without PySpark
uv run --group spark jupyter lab # notebooks go in infra/notebooks/, which git ignores
```

`dev/local_spark.py` creates the session and the local events table from the same schema as `infra/catalog.py`. Sample hours go to `data/raw/`, which git ignores.

## Full cleanup

`cdk destroy` removes every resource defined in the stack, including the lake bucket and its objects. It cannot remove what was created outside CloudFormation. Measured on 2026-11-19 and again at the final teardown on 2026-12-04, after the backfill, the Glue runs, the Athena queries and the Lake Formation set-up:

| Left behind | Why | Cost |
| --- | --- | --- |
| Log group `/aws/lambda/AgentGrowthLakehouse-CustomS3AutoDeleteObjectsCust-*` | The Lambda that empties the bucket creates its log group when it runs, during `cdk destroy` itself, so CloudFormation never knows about it. | Near zero (a few bytes) |
| Stack `CDKToolkit` | Created by `cdk bootstrap`, which is separate from this app. It carries the project tag, so its four parts (the stack, the asset bucket, the container repository and the version parameter) are what the tag search still returns. | Near zero |

Not left behind, measured on 2026-12-04 with [`scripts/teardown_check.sh`](../scripts/teardown_check.sh):

| Gone with the stack | Note |
| --- | --- |
| The lake bucket and every object | Raw files, the Iceberg tables, the reference files and the Athena results. |
| The Glue database, its tables and the two views | The views were created with SQL, not by CloudFormation; they went with the database. |
| The Glue job's log groups and the opt-in function's log group | They are defined in the stack. Log groups that a service creates by itself are not. |
| The three Athena workgroups, with their query history | `RecursiveDeleteOption` is set. |
| Every IAM role of the stack | |
| The Lake Formation registration of `warehouse/` | 1 registered location before, 0 after. |
| The two Lake Formation administrators the stack added | 2 before, 0 after: a `DataLakeSettings` resource with `MutationType: APPEND` takes out what it added. |
| The HMAC key | 0 secrets, including those waiting for deletion. |

Two things about Lake Formation could not be read directly. The working role is not a Lake Formation administrator, so `ListLakeFormationOptIns` is refused; the evidence for the opt-ins is that the stack's delete succeeded, and it fails when an opt-in cannot be deleted (see below). `ListPermissions` showed 2 entries to this role before and 2 after. Both are on a database, and the only database left is `default`: one for `IAM_ALLOWED_PRINCIPALS` and one for the IAM user who works in the account. Neither names a role of the stack, so no grant for a deleted role was visible. An administrator might see more.

**The first `cdk destroy` failed.** CloudFormation deleted the two opt-ins at the same time, and Lake Formation refused one: "Updating opt-in failed due to concurrent modifications". The stack stopped in `DELETE_FAILED` with everything else still in place. A second `cdk destroy` deleted the remaining opt-in and then the rest. The opt-ins now depend on each other, so they are created and deleted one at a time; that change has not been through a deploy and a destroy yet. If it happens again, run `cdk destroy` again.

Not left behind: the HMAC key in Secrets Manager. Secrets Manager normally keeps a deleted secret for a recovery window of 7 to 30 days, but CloudFormation deletes it without one. Measured on 2026-11-27 by removing the secret from the stack: `list-secrets --include-planned-deletion` no longer listed it right after the deploy. A new deploy creates a new key, so `actor_key` values change and the table has to be loaded again ([ADR-0005](../docs/adr/0005-iceberg-table-design.md)).

After `cdk destroy`, delete the log group (done on 2026-12-04; the check after it listed no log group of the project):

```bash
aws logs describe-log-groups --log-group-name-prefix /aws/lambda/AgentGrowthLakehouse- --query "logGroups[].logGroupName" --output text | tr "\t" "\n" | while IFS= read -r g; do [ -n "$g" ] && aws logs delete-log-group --log-group-name "$g" && echo "deleted $g"; done
```

Then list what is left. The script only reads; run it before `cdk destroy` too, to have something to compare with:

```bash
scripts/teardown_check.sh
```

Its tag search is this call (log groups created at runtime are not tagged, which is why the step above is separate):

```bash
aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=agent-growth-lakehouse --query "ResourceTagMappingList[].ResourceARN"
```

**The bootstrap stack.** Only remove `CDKToolkit` if no other CDK app uses this account and region; it is shared by all of them. Its asset bucket is versioned and retained when the stack is deleted, so it has to be emptied (all versions) and deleted separately. This step has not been tested in this project yet.
