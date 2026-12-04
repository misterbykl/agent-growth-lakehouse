# ADR-0008: Lake Formation permission model

- Status: Accepted
- Date: 2026-12-04

## Context

The brief asks for access control with Lake Formation and two roles: one sees only the rows of selected organisations, the other cannot see the user name column. The same Athena query is run with both roles and the results are compared ([project brief](../project-brief.md), #12).

Where access comes from today:

- **Everything is governed by IAM.** No location is registered with Lake Formation. A principal reads a table if IAM allows the Glue catalog calls and the S3 objects.
- **The Glue job's role** reads `raw/`, reads and writes `warehouse/`, and may call `glue:GetDatabase`, `glue:GetTable` and `glue:UpdateTable` ([ADR-0006](0006-loading-job.md)). It writes the `events` table with `MERGE`, through Iceberg's Glue catalog and S3 file access with the role's own credentials.
- **Athena** is used by one person with broad IAM permissions, in one workgroup with one result location. Maintenance (`OPTIMIZE`, `VACUUM`), the `MERGE` into `source_coverage` and the two views are run by hand there ([ADR-0005](0005-iceberg-table-design.md), [ADR-0007](0007-source-coverage-table.md)).
- **The catalog holds** two Iceberg tables (`events`, `source_coverage`) under `warehouse/`, two external tables (`github_pr_counts`, `repos`) under `reference/`, and two Athena views (`months`, `star_share`).

What earlier decisions fixed:

- `actor_login` is the only column of `events` that names a user; `actor_key` and `is_bot` answer the contributor question without it (ADR-0005).
- `repo_owner` is a column of `events`. `vendor_owned`, `category` and `cohort` are not: they are in `repos` only (ADR-0005).
- Everything must be removable with `cdk destroy`.

What the AWS documentation says. Read on 2026-12-03; none of it is tested by us yet:

- **Filters work on Iceberg tables in Athena, for reading only.** Column, row and cell filters are supported; a filter can only be granted with `SELECT` ([Lake Formation and Athena](https://docs.aws.amazon.com/lake-formation/latest/dg/athena-lf.html), [data filtering](https://docs.aws.amazon.com/lake-formation/latest/dg/data-filtering.html)).
- **A row filter is an expression on the filtered table's own columns.** A column filter cannot hide a partition key ([notes on data filtering](https://docs.aws.amazon.com/lake-formation/latest/dg/data-filtering-notes.html)). `actor_login` is not one.
- **A filtered principal cannot read Iceberg metadata tables** such as `$files` and `$snapshots`, nor the `$path` column ([Athena, Iceberg](https://docs.aws.amazon.com/athena/latest/ug/querying-iceberg.html)).
- **Athena runs no DDL on an Iceberg table whose location is registered**, unless the user also has direct S3 access to the location. Lake Formation does not manage permissions for `MERGE`, `UPDATE`, `OPTIMIZE` and `VACUUM` ([Athena limitations](https://docs.aws.amazon.com/athena/latest/ug/lf-athena-limitations.html)).
- **Views are a gap.** A principal needs permissions on an Athena view and on the tables under it; a view has no column-level permissions, and "cell filters defined on a table do not apply to a view for that table" (same page). What a filtered principal gets through `star_share` is not documented.
- **Until a table is switched over, IAM decides.** Existing catalog resources carry a `Super` grant to the group `IAMAllowedPrincipals`. Lake Formation governs a table only after that grant is revoked and the location is registered ([upgrading to the Lake Formation model](https://docs.aws.amazon.com/lake-formation/latest/dg/upgrade-glue-lake-formation.html)).
- **Lake Formation does not block S3.** A principal that IAM allows to read the bucket still reads the files, whatever the filters say ([underlying data access](https://docs.aws.amazon.com/lake-formation/latest/dg/access-control-underlying-data.html)). The two roles must therefore have no S3 permission on the lake prefixes.
- **Result location and workgroup stay on IAM.** Lake Formation does not protect Athena's query results or history; AWS recommends workgroups that match the Lake Formation permissions ([Athena user permissions](https://docs.aws.amazon.com/athena/latest/ug/lf-athena-user-permissions.html)).
- **A Glue 5.0 job has two modes** that cannot be combined. Full table access allows `MERGE` on Iceberg; it needs the Lake Formation `ALL` permission on the table, Spark settings for Lake Formation and an account setting for external engines, and it fails on a table that has filters. Fine-grained mode reads through filters, needs at least four workers and writes with IAM permissions only ([full table access](https://docs.aws.amazon.com/glue/latest/dg/security-access-control-fta.html), [fine-grained access](https://docs.aws.amazon.com/glue/latest/dg/security-lf-enable-considerations.html)). Whether the job as it is today keeps working after a full switch is not documented.
- **CloudFormation** has resources for the registration, the grants and the filters. Deleting a grant resource "revokes all permissions (even manually granted ones) that the principal has on the resource". `AWS::LakeFormation::DataLakeSettings` manages the settings of the whole account, and what its deletion does to the list of administrators is not documented ([resource reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/AWS_LakeFormation.html)).
- **Cost:** creating and using permissions is free of charge according to the [pricing page](https://aws.amazon.com/lake-formation/pricing/).

## Options

### 1. How much Lake Formation governs

**A. Full switch for `warehouse/`.** Revoke `IAMAllowedPrincipals` on the database and the tables, register the location, and grant every reader and writer through Lake Formation.

- One model, the one a production lake would use.
- The Glue job and the manual Athena work have to be moved too. The job needs either the full-table-access configuration or a proof that it keeps working with its own S3 permissions; neither is tested. A table with filters and a job in full-table-access mode exclude each other according to the documentation.
- A mistake locks out the job or the maintenance statements, not only the two new roles.

**B. Hybrid access mode.** Register the location in hybrid mode, keep the `IAMAllowedPrincipals` grant, and opt in only the two new roles. For them Lake Formation and IAM both apply; everyone else stays on IAM ([hybrid access mode](https://docs.aws.amazon.com/lake-formation/latest/dg/hybrid-access-mode.html)).

- AWS recommends it for adopting Lake Formation on existing resources. The job and the manual Athena work are not touched.
- The opt-in has no CloudFormation resource type in the reference. It needs a custom resource or a manual step, and `cdk destroy` has to undo it.
- After registration, creating a table under the location needs the data location permission, also in hybrid mode: the role CloudFormation deploys with has to hold it.
- Two models side by side have to be explained in the README.

**C. A second, governed copy.** Leave `events` as it is and govern a separate table or database made for the two roles.

- No risk for what works.
- It demonstrates Lake Formation on a copy, not on the lakehouse table, and doubles the data.

### 2. The row filter key

- **`repo_owner`**, as a list of organisations in the filter expression, for example the seven owners whose repositories are `vendor_owned` in `repos.csv`. It is a column of `events` today. The list is a second copy of reference data and has to follow `repos.csv`.
- **`vendor_owned` as a new column of `events`.** The filter becomes `vendor_owned = true`. It needs a schema change and a rewrite of the table before registration; the raw files expire about 2026-12-06, and ADR-0005 kept this column out of the fact table on purpose.
- **A filter on `repos` only.** It hides rows of the dimension, not events: a query on `events` alone still returns every row. Not access control for the fact table.

### 3. The role that registers the location

- **The service-linked role.** The simplest. It is an account resource that the stack does not own, and a location registered with it cannot have its parameters edited in hybrid mode.
- **A role defined in the stack.** It trusts `lakeformation.amazonaws.com` and has S3 access to the registered prefix. `cdk destroy` removes it.

### 4. Workgroup and query results

- **One shared workgroup.** Nothing new. Both roles can read each other's results and history in the result location, which undoes the filter for anything the other role has queried.
- **A workgroup and result prefix per role.** Two more workgroups, each role limited to its own by IAM.

### 5. What the demonstration query reads

- **`events` directly**, with a query that returns `repo_owner`, `actor_login` and a count. The filters apply as documented.
- **The analysis queries of `sql/analysis.sql`.** They read `repos`, `source_coverage` and the two views, so both roles need grants on those, and the behaviour of a view over a filtered table is undocumented.

## Decision

**1. Hybrid access mode (B).** The location of `warehouse/` is registered in hybrid mode, the `IAMAllowedPrincipals` grant stays, and only the two new roles are opted in. The Glue job, the maintenance statements and the manual `MERGE` keep working through IAM, unchanged. The full switch (A) was rejected because the documentation says the job's full-table-access mode fails on a table that has filters, and `events` is both the table the job writes and the table the filters sit on; a mistake there locks out the load, not only the two roles. A governed copy (C) was rejected because it shows Lake Formation on a copy and not on the lakehouse table.

The opt-in is made by a custom resource in the stack that calls `CreateLakeFormationOptIn` when it is created and `DeleteLakeFormationOptIn` when it is deleted, so `cdk destroy` undoes it.

**2. Two roles, two kinds of filter, both on `events`.**

- The *organisation role* sees every column, but only rows whose `repo_owner` is one of `anthropics`, `google`, `google-gemini`, `huggingface`, `openai`, `strands-agents`, `vercel`: the seven owners whose repositories are `vendor_owned` in `repos.csv`. `repo_owner` is the only such key that is a column of `events` today. A new `vendor_owned` column was rejected: it needs a rewrite of the table from raw files that expire about 2026-12-06, and ADR-0005 kept it out of the fact table on purpose. A filter on `repos` was rejected because it does not restrict `events`.
- The *no-user-name role* sees every row and every column except `actor_login`.

The two restrictions are kept on separate roles, so each difference in the compared results has one cause.

**3. A role defined in the stack registers the location.** It trusts `lakeformation.amazonaws.com`, has S3 access to `warehouse/` only, and goes with `cdk destroy`. The service-linked role was rejected: the stack does not own it, and a location registered with it cannot have its parameters edited in hybrid mode.

**4. A workgroup and a result prefix per role.** Each role may use only its own workgroup and read only its own result prefix. With one shared workgroup, the no-user-name role could open the result files of the other role and read `actor_login` there; Lake Formation does not protect query results.

**5. The demonstration queries read `events` directly** (`sql/access_control.sql`): rows per `repo_owner`, once without and once with a count of distinct `actor_login`. The first shows the row filter, the second the column filter, and neither returns a user name. The analysis queries were rejected for the demonstration: they need grants on four more objects, and what a filtered principal gets through a view is not documented.

Neither role has any S3 permission on the lake prefixes: they reach the data only with the credentials Lake Formation vends.

Left open, to be settled by trying in #21 and #12:

- Whether the role CloudFormation deploys with must be a Lake Formation administrator to create the grants and filters, and whether the stack can avoid owning `AWS::LakeFormation::DataLakeSettings`.
- Whether the job and the manual Athena statements really keep working after the registration in hybrid mode.
- What each role gets from the view `star_share` and from `events$snapshots`: recorded as a finding, not part of the demonstration.

## Consequences

### What was measured

Deployed on 2026-12-04 in one `cdk deploy` of about a minute, with only additions to the stack. The statements of `sql/access_control.sql` were then run with both roles:

| Statement | Organisation role | No-user-name role |
| --- | --- | --- |
| Rows per `repo_owner` | 7 owners, 220,648 events | 30 owners, 1,070,491 events |
| The same with `count(DISTINCT actor_login)` | 7 owners, with counts | `COLUMN_NOT_FOUND: Column 'actor_login' cannot be resolved or requester is not authorized to access requested resources` |

- **The row filter works:** the organisation role gets exactly the seven owners of the filter. The no-user-name role gets all 30 owners, and its total is the row count of the table.
- **The column filter works**, and Athena does not say whether the column is missing or forbidden.
- **The deploy role as administrator was enough.** `AWS::LakeFormation::DataLakeSettings` with `MutationType: APPEND` made the CloudFormation execution role and the opt-in function's role administrators; filters, grants and opt-ins were created in the same deployment.
- **Access through IAM is unchanged.** After the registration, the unrestricted user ran `SELECT count(*)` and `OPTIMIZE ... REWRITE DATA USING BIN_PACK` on `events` in the original workgroup; both succeeded. The Glue job loaded the window 2026-10-29 to 2026-10-30 again and succeeded in 121 seconds, with its role and script unchanged: it still writes to the registered location through IAM.
- **Metadata tables:** `events$snapshots` fails for the organisation role with `TABLE_NOT_FOUND`, as documented.
- **The view:** `star_share` fails for the organisation role with `PERMISSION_DENIED` on `s3:ListBucket`. The query was planned and stopped at S3, which fits the external table `repos` under the view: its location is not registered, so IAM decides, and the role has no S3 permission there. It does not show what a view over `events` alone would return; that is still untested.

### Positive

- Interruption: the load and the maintenance are not moved to a new permission model. If the Lake Formation set-up is wrong, the two new roles fail and nothing else does.
- Permissions: the row filter and the column filter are shown on the real table, each on its own role, with the same query.
- Permissions: query results are separated by IAM, so the result location is not a way around the filters.
- Lifecycle: registration, registration role, filters, grants, opt-ins, roles and workgroups are all in the stack.
- Billing: Lake Formation permissions are free. Two more workgroups cost nothing; each demonstration query is at Athena's 10 MB minimum.

### Negative

- Permissions: two models exist side by side. Everyone who is not opted in, including the person with broad IAM permissions, still reads `events` with `actor_login` through IAM and S3. Lake Formation here restricts two roles; it does not protect the lake as a whole. The README has to say so.
- Dependencies: the organisation list in the filter is a second copy of reference data. A change of `vendor_owned` in `repos.csv` does not reach it; a unit test should compare the two.
- Lifecycle: the opt-in depends on a custom resource, which brings a Lambda function and its log group, and one more thing that can be left behind by `cdk destroy`.
- Lifecycle: after registration, creating a table under `warehouse/` needs the data location permission. A later deploy that adds an Iceberg table can fail on it.
- Correctness: only `events` is governed for the two roles. They get no access to `source_coverage`, `repos`, `github_pr_counts` or the views, so they cannot run the analysis.
- Observability: a filtered role cannot read the metadata tables or `$path`, so maintenance checks cannot be run with these roles.
- Correctness: of the documented behaviour above, only the row filter, the column filter and the metadata tables were tested. The Glue job's Lake Formation modes and the view over a filtered table were not.
- Permissions: the roles' IAM policy allows `glue:GetTable` on every table of the database, and tables outside `warehouse/` are not governed. The roles can read the definitions of those tables and of the views; only the missing S3 permission keeps them from the data.

### Follow-ups

- Done on 2026-12-04: registration, roles, filters, grants, opt-ins and the demonstration (see above).
- README: the two result tables of the demonstration, and the statement that Lake Formation restricts two roles and not the whole lake.
- Final teardown: confirm that `cdk destroy` removes the registration, the opt-ins and the custom resource's log group, and that no Lake Formation grant for a deleted role remains. Done on 2026-12-04:
  - The first `cdk destroy` failed. The two opt-ins were deleted at the same time and Lake Formation refused one with "Updating opt-in failed due to concurrent modifications". A second `cdk destroy` finished. The opt-ins now depend on each other and run one at a time; this change is not yet tested in a deployment.
  - Registered locations went from 1 to 0, administrators from 2 to 0. `APPEND` takes out on delete what it added.
  - The custom resource's log group is gone.
  - The opt-ins could not be listed: the working role is not a Lake Formation administrator. The evidence is indirect: the delete of the stack succeeds only if both `DeleteLakeFormationOptIn` calls do.
  - `ListPermissions` showed 2 entries to the working role before and 2 after. Both are on a database, and the only database left is `default`: one for `IAM_ALLOWED_PRINCIPALS`, one for the IAM user who works in the account. No grant for a deleted role was visible; an administrator might see more.
