# ADR-0005: Iceberg table design

- Status: Accepted
- Date: 2026-11-26, revised 2026-12-03 (dimensions)

## Context

The Glue job (#9) reads the raw hourly files, keeps the events of the repositories in `reference/repos.csv` (matched on `repo.id`, [ADR-0003](0003-repository-identity.md)) and writes them to an Iceberg table. The table is the fact table of the model: one fact (events) and two dimensions (repository, date). Before the job is written we have to decide which events and columns the table keeps and how it is partitioned. Raw files expire after 7 days ([ADR-0001](0001-ingestion.md)), so anything the table does not keep can only be recovered by downloading the 245 GiB again.

What we measured ourselves (2026-11-26, Athena, one sample day: 2025-12-02, all 24 hours, 876.2 MiB compressed at the source). An external table over the raw JSON was filtered on the 32 repository IDs, and the result was written to Parquet (Snappy) with `CREATE TABLE AS`:

| Metric | Value |
| --- | --- |
| Events in the source | 3,598,504 |
| Events of the 32 repositories | 3,005 (0.08%) |
| Of which `WatchEvent` (stars) | 435 |
| Of which `PullRequestEvent` with `action = opened` | 80 (of 274 `PullRequestEvent`) |
| Distinct actors | 872 |
| Parquet output | 5 files, 94,011 bytes in total (about 31 bytes per event) |

Events of the 32 repositories by type, on the same day:

| Type | Events | Type | Events |
| --- | --- | --- | --- |
| `PushEvent` | 553 | `PullRequestReviewCommentEvent` | 276 |
| `IssueCommentEvent` | 466 | `PullRequestEvent` | 274 |
| `WatchEvent` | 435 | `CreateEvent` | 124 |
| `IssuesEvent` | 387 | `DeleteEvent` | 122 |
| `PullRequestReviewEvent` | 291 | `ForkEvent` | 61 |
| | | `ReleaseEvent`, `CommitCommentEvent`, `DiscussionEvent` | 16 |

Volume per repository is very uneven. The busiest repository (`google-gemini/gemini-cli`) had 434 events that day, the quietest three had 3 to 4. Eleven repositories had fewer than 30.

The day also showed two renames inside the window: repository 1103012935 appears as `steipete/warelay` (now `openclaw/openclaw`) and 975734319 as `sst/opencode` (now `anomalyco/opencode`). `repo.name` in an event is the name at the time of the event, which confirms that `repo.id` is the only stable key.

Estimates, not measured:

- Multiplying the day by 365 gives about 1.1 million events and 34 MB of Parquet for 12 months. This is a lower bound: the sample day is before OpenClaw's growth. It received 1 star that day and has 395,201 stars today. Even ten times the estimate (about 11 million events, 350 MB) stays below Iceberg's default target file size of 512 MB.
- A monthly partition of one repository holds between about 90 and 13,000 events, a few KB to a few hundred KB of Parquet.

Constraints from other decisions:

- Athena charges for at least 10 MB per query ([#18](https://github.com/misterbykl/agent-growth-lakehouse/issues/18)). A full scan of the estimated table costs about the same as that minimum, so partitioning cannot lower query cost in a noticeable way. It changes the number of files and what a query has to open.
- The workgroup cancels queries above 10 GB scanned. The table is several orders of magnitude below that limit.
- Data quality checks in #9 look at the event type mix and expect `PushEvent` to be zero after 2026-10-14 ([ADR-0002](0002-data-source-and-validation.md)).
- Lake Formation will hide the user name column from one role and limit another role to certain rows ([ADR-0008](https://github.com/misterbykl/agent-growth-lakehouse/issues/20), not written yet). A row filter is an expression on the table's own columns, so its key (organisation or `vendor_owned`) must be a column of the filtered table.
- Athena does not run DDL on Iceberg tables registered with Lake Formation, so the schema should be complete before the table is registered.
- Fields missing from the source after October 2025 (`pull_request.user`, `pull_request.created_at`) are not used; `actor.login` and `created_at` are (ADR-0002).

## Options

The decision has two parts: what a row holds, and how the rows are laid out.

### Rows and columns

**Which events.**

1. Only what the metrics need: `WatchEvent`, and `PullRequestEvent` with `action = opened`. About 515 events per sample day, 17% of the filtered events.
2. Every event of the selected repositories. About 3,005 per sample day. The type-mix checks of #9 can run on the table itself, and a later question about issues, forks or releases does not need a new download. The difference in storage and query cost is below Athena's 10 MB minimum.

**Which columns.** Candidates, all present in every event type:

| Column | Source | Used for |
| --- | --- | --- |
| `event_id` | `id` | With `created_at`, the identity of an event: a key for `MERGE` in incremental loads; detecting rows loaded twice. Not unique on its own: GH Archive shows some IDs twice for different events ([ADR-0006](0006-loading-job.md)) |
| `event_type` | `type` | Star and PR metrics; type-mix checks |
| `action` | `payload.action` | `opened` PRs; empty for most other types |
| `repo_id` | `repo.id` | Join key to the repository dimension (ADR-0003) |
| `repo_name` | `repo.name` | Name at the time of the event; renames stay visible |
| `actor_id` | `actor.id` | Stable user key; a renamed user keeps it; resolves to a login through the API |
| `actor_login` | `actor.login` | Contributors (distinct PR authors, `[bot]` excluded); the column Lake Formation hides |
| `created_at` | `created_at` | Month and date dimension; partition source |

Three further choices:

- **The row-filter key.** Copying the organisation or `vendor_owned` from `repos.csv` into the fact table lets Lake Formation filter rows on it. Leaving it out keeps the fact table free of reference data, but then ADR-0008 has to filter a different table.
- **The raw `payload` as a JSON string.** It would make the table a replacement for the raw layer. It also contains user names (for example `pull_request.user.login` until October 2025), so hiding `actor_login` alone would no longer hide user names. Its size for the selected events has not been measured.
- **`actor_id` in clear or masked.** `actor_id` identifies a user as well as `actor_login` does, because the GitHub API resolves it to a login. Lake Formation can hide a column but cannot mask it, so masking has to happen when the Glue job writes. A plain SHA-256 hash does not protect it: user IDs are sequential integers below a few hundred million, so hashing every possible ID and matching the results takes minutes on a laptop. A keyed hash (HMAC-SHA256 with a secret key) cannot be reversed without the key and still gives the same value for the same user, so distinct counts stay correct.

### Partitioning

Iceberg partitions are defined by transforms on columns (for example `month(created_at)`), so queries filter on `created_at` and never mention a partition column. The partition specification can be changed later without rewriting the old files. Each Iceberg data file also stores minimum and maximum values per column, which lets a query skip files even when the table is not partitioned.

#### A. No partitioning

- The whole table fits in a few files. Every query reads all of it, which costs the 10 MB minimum anyway.
- Each Glue job run (one commit) adds new files; without compaction the table becomes many small files over the backfill.
- Shows the least of Iceberg's partitioning features.

#### B. By month: `month(created_at)`

- 12 partitions (13 if the window starts mid-month). Every analysis query in #12 groups by month, and a check of one month opens only that month's files.
- An estimated 3 to 30 MB per month: small files, but few of them.
- Reruns and corrections of one month (for example after a failed job) stay inside one partition.

#### C. By event type: `event_type`, alone or with month

- Star queries read only `WatchEvent`, contributor queries only `PullRequestEvent`.
- With option 1 for events there are only two types, which makes the partition close to useless. With option 2 there are about 15 types, and most of them are a few KB per month.
- Month × type is about 180 partitions, mostly of a few KB.

#### D. By repository: `repo_id` (identity or `bucket(N, repo_id)`)

- A query for one repository reads one partition; the main queries compare all repositories, so they read every partition.
- Identity on `repo_id` gives 32 partitions with very uneven sizes (3 to 434 events per day). Adding a repository adds a partition.
- With month as well: about 380 partitions, many of a few KB. This is the small-file problem in its typical form.

## Decision

**Events: every event of the selected repositories (option 2).** They will be useful for other analyses later, and keeping them costs little: about 3,005 rows per sample day instead of 515, both far below Athena's 10 MB minimum.

**Columns: all eight candidates, plus `repo_owner`.** `repo_owner` is the owner part of the current `full_name` in `reference/repos.csv`, joined on `repo_id`. It is not taken from the event's `repo.name`, which holds the name at the time of the event (`steipete` instead of `openclaw` on the sample day). It gives Lake Formation a readable row-filter key such as `repo_owner = 'langchain-ai'`.

**`actor_id` is replaced by `actor_key` and `is_bot`.** `actor_key` is HMAC-SHA256 of `actor.id` with a key kept in AWS Secrets Manager that only the Glue job's role can read. `is_bot` is true when `actor_login` ends in `[bot]`, computed when the job writes. A role that cannot see `actor_login` can still count distinct PR authors without bots (`COUNT(DISTINCT actor_key) ... WHERE NOT is_bot`) and gets the same number as a role that sees the names. This shows pseudonymisation for a demonstration: the restricted role can do the analysis but cannot tell who the people are. The table has ten columns: `event_id`, `event_type`, `action`, `repo_id`, `repo_name`, `repo_owner`, `actor_key`, `actor_login`, `is_bot`, `created_at`.

**No `payload`.** No planned query needs it beyond `action`, which is a column of its own. It contains user names and, at least before October 2025, commit authors' names and e-mail addresses, so hiding `actor_login` would no longer hide who did what. A field needed later is extracted into its own column.

**Partitioning: `month(created_at)` and `bucket(4, repo_id)` (option D with month).** The table could do without partitions at this size. This layout is chosen to show Iceberg's hidden partitioning with two transforms. `bucket` limits the number of partitions to 4 per month instead of one per repository. It does not solve the small-file problem by itself: files written by each commit still accumulate, and compaction is what reduces them. Identity partitioning on `repo_id` was rejected because it gives 32 very uneven partitions per month and a new partition for every added repository.

Left open: the row-filter key itself and the column filter are decided in ADR-0008. Which payload fields may become columns later is not decided.

## Consequences

### Positive

- Data: the type-mix checks of #9, including `PushEvent` being zero after 2026-10-14, run on the table itself without reading the raw layer.
- Reversibility: a later question about issues, reviews, forks or releases does not need the 245 GiB again. The partition specification can be changed later without rewriting old files (partition evolution).
- Billing: the table is estimated at 34 to 350 MB for 12 months. A full scan costs about the 10 MB minimum, about USD 0.00005. Storage cost is negligible.
- Permissions: without `payload` and with `actor_id` masked, `actor_login` is the only column that names a user, so one column filter is enough to hide who did what.
- Data: the restricted role answers the contributor question with `actor_key` and `is_bot` and gets the same result as the analyst role; hiding names does not cost analysis.
- Observability: Athena reports the bytes actually scanned even below the billed minimum, so a query filtered on `repo_id` and `created_at` shows partition pruning in numbers.

### Negative

- Partitioning is not needed at this size. 52 partitions (13 months × 4 buckets) hold an estimated 0.7 to 7 MB each, far below Iceberg's 512 MB target. The README states that the layout is for demonstration.
- Buckets are uneven: `bucket` places repositories by hash, so the bucket that holds OpenClaw will be much larger than the others.
- Small files: a backfill committed day by day adds about 4 files per day, about 1,500 over the year, until they are compacted.
- Correctness: `repo_owner` is reference data copied into the fact table. If a repository moves to another owner, rows already loaded keep the old owner until they are rewritten.
- Schema and time: a payload field that turns out to be needed after the raw files expire can only be recovered by downloading again. New columns have to be added before the table is registered with Lake Formation.
- Communication: `repo_owner` and `repo_name` can be personal accounts (`steipete`), and they are not hidden by the column filter.
- Masking is static: the clear `actor_id` is not stored, so no role can read it. A question that needs the real user ID needs the raw data again.
- Lifecycle: `actor_key` depends on the key. If the key is lost, rotated or recreated (for example after `cdk destroy` and a new deploy), the same user gets a different value, and data loaded with different keys must not be mixed. A full reload with one key is the only fix.
- Billing: the secret costs USD 0.40 per month, charged pro rata.

### Follow-ups

Turned into checklist items on #9:

- Create the table with the ten columns (`created_at` as a UTC timestamp) and the partition specification above before Lake Formation registration.
- Create the HMAC key as a Secrets Manager secret in the stack, readable only by the Glue job's role. Measure what `cdk destroy` does with it: Secrets Manager normally keeps a deleted secret for a recovery window of 7 to 30 days. Add the result to Full cleanup.
- Make re-runs idempotent on `event_id` (corrected in ADR-0006 to `event_id` and `created_at`), for example with `MERGE` or by overwriting the partitions a run touches, so a repeated run does not load an event twice.
- Compact after the backfill (Athena `OPTIMIZE ... REWRITE DATA USING BIN_PACK` or Glue's automatic compaction) and record the file count before and after. Done on 2026-12-01 with Athena: 60 files became 48 ([ADR-0006](0006-loading-job.md)).
- Expiring old snapshots (`VACUUM`) removes the versions that time travel reads, so the retention period has to keep at least one earlier version for the time-travel query. Done on 2026-12-02: three days and at least two snapshots ([ADR-0006](0006-loading-job.md)).

For ADR-0008:

- Use `repo_owner` as the row-filter key, or decide another key before the table is registered.
- The restricted role's column filter excludes `actor_login` and keeps `actor_key` and `is_bot`; the demonstration runs the contributor query with both roles and compares the results.

For #18:

- The 10 GB scan limit is far above the table size; it stays because a one-day raw check scans about 0.9 GB.

## Revision 2026-12-03: dimensions

The decision above covers the fact table. The analysis (#11) also needs the two dimensions of the model: the repositories, with `category`, `vendor_owned` and `cohort`, and the months of the window.

### Options for the repository dimension

- **A. An external table over `reference/repos.csv`, the file copied to the bucket by hand.** The same pattern as the API counts ([ADR-0007](0007-source-coverage-table.md)); no new resource besides the table. The copy can be forgotten after the file changes.
- **B. The same table, the file copied by a CDK `BucketDeployment`.** The file and the table never differ, but it adds a Lambda function and one more log group that `cdk destroy` leaves behind.
- **C. A view with the 32 rows written as `VALUES`.** Nothing to upload, but the list then exists twice and the copies can drift, which [ADR-0003](0003-repository-identity.md) avoids.

### Decision

Option A. `repos` is an external table created by the stack, read from `reference/repos/`. The risk of a stale copy is covered by a check in `sql/analysis.sql`: 32 rows, 32 distinct IDs, and no event of a repository the dimension does not know.

The date dimension is a view, `months`: twelve rows produced by `sequence` and `UNNEST`, with no data in S3. A second view, `star_share`, holds the star share per repository and month of the main cohort, because the ranking reads it.

The dimensions are what makes the result complete: the queries start from `repos CROSS JOIN months` and join the counts to it, so a repository and month without any event is a row with zero and not a missing row. Measured on 2026-12-03: 370 rows without the grid, 372 with it.

### Consequences

- Correctness: a CSV table is read by position. A unit test compares the table's columns with the header of `repos.csv`, and another fails if the file gets a quoted field or an extra comma.
- Correctness: the Glue job reads its own copy of `repos.csv`, uploaded as a CDK asset on deploy. The two copies are the same file in the repository but reach S3 by different paths; the check above compares their effect.
- Lifecycle: the two views are created by statements in `sql/analysis.sql`, not by CloudFormation. Their definition is in the repository, but the stack does not know them. Follow-up: confirm at the final `cdk destroy` that they are removed with the database. Confirmed on 2026-12-04: the only Glue database left was `default`.
- Dependencies: the statements in `sql/analysis.sql` have to run from top to bottom, because later ones read the views.
- Dependencies: Lake Formation (ADR-0008) has `repos` and the two views to cover besides the tables.
