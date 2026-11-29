# ADR-0006: Loading job

- Status: Accepted
- Date: 2026-11-28

## Context

[ADR-0005](0005-iceberg-table-design.md) fixed the `events` table: ten columns, partitioned by `month(created_at)` and `bucket(4, repo_id)`. It left open how rows get there. This ADR decides how the Glue job chooses its input, how it stays safe to run twice, and where the HMAC key is used.

Constraints from earlier decisions:

- **Raw files expire after 7 days** ([ADR-0001](0001-ingestion.md)). A day that was loaded wrongly has to be loadable again while its files exist, and the full window is loaded in pieces as it is downloaded.
- **One file per hour**, named `raw/YYYY-MM-DD-H.json.gz` ([ADR-0004](0004-downloader.md)).
- **Re-runs must not load an event twice** (ADR-0005, follow-up on #9).
- **Only the job's role reads the HMAC key** (ADR-0005).
- **No VPC, no orchestration service, removable with `cdk destroy`.**

What we measured ourselves (Glue 5.0, G.1X workers, Flex):

| Run | Workers | Result | Run time | DPU hours |
| --- | --- | --- | --- | --- |
| 2026-11-28, sample day 2025-12-02 (24 files, 0.86 GiB, 3,598,504 events) | 2 | 3,005 rows, 872 distinct `actor_key`, the same as counted from the raw files for ADR-0005 | about 160 s, from the DPU hours | 0.089 |
| 2026-11-28, same window again | 2 | 0 rows added; an empty snapshot was committed | about 120 s, from the DPU hours | 0.066 |
| 2026-11-29, December 2025 (744 files, 25.76 GiB) | 10 | 82,001 rows in the table, 744 hours with events, no duplicate `event_id` | 230 s | 0.641 |

The December run cost about USD 0.19 at the Flex price of USD 0.29 per DPU hour (eu-central-1 price list, 2026-11-25). Downloading its 720 missing files took 127 seconds.

What we estimated but have not measured:

- **The first estimate was wrong by a factor of three.** Scaling the sample day by size (0.089 ÷ 0.86 × 245 GiB) gave 25.5 DPU hours, about USD 7.4, and USD 9.3 for the whole backfill. The December run used 0.641 DPU hours where that estimate said 2.2. Most of the sample day's run was fixed work (starting Spark, the commit), and scaling by size multiplied that share as well.
- **A rough split from the two loads:** about 130 seconds of fixed time per run and about 1.2 executor seconds per file. Two points only, so this is a guide and not a model to rely on.
- **The full window.** Scaled from December by size: about 6 DPU hours, or about 8 if every month cost as much as December. That is USD 1.8 to 2.2 for Glue. With about USD 1.4 for seven days of raw storage and about USD 0.5 for the secret and requests, the backfill is about USD 4, against a monthly budget of USD 10.

## Options

### Which hours a run loads

**A. Window parameters.** Every run is started with `--start` and `--end` in GH Archive's hour format, the same as the seeder. The job builds the 24 keys of a day itself and fails if one is missing.

- Loading a window again is an ordinary run with the same parameters.
- The caller has to keep track of what was loaded.

**B. Glue job bookmarks.** Glue remembers which S3 objects a job has already read and passes only new ones.

- No bookkeeping for the caller.
- Loading a day again means resetting or rewinding the bookmark, and the bookmark state lives in Glue, outside the stack and the repository.
- Bookmarks work on Glue's `DynamicFrame` reader, not on the plain Spark reader the job uses.

### How a re-run avoids duplicates

**A. `MERGE INTO` on `event_id`, insert only.** `WHEN NOT MATCHED THEN INSERT *` and no `WHEN MATCHED` clause. Iceberg runs it as an anti join followed by an append: no existing file is rewritten.

**B. Overwrite the partitions a run touches.** Simple, and common for tables partitioned by day. This table is partitioned by month, so loading one day would replace the whole month and delete its other days.

**C. Delete the window, then append.** Two commits. Between them readers see the window missing, and the rule is on time, not on `event_id`.

## Decision

**Window parameters (A).** Raw files expire, so loading a window again has to be a deliberate, visible action. The bookmark's hidden state works against that. Bookmarks are switched off explicitly.

**Insert-only `MERGE` on `event_id` (A).** Overwriting partitions (B) is wrong for a monthly partition and a daily load. Delete-then-append (C) is not atomic.

Details of the merge:

- The `ON` condition also bounds `t.created_at` to the batch's own range, as literal timestamps. Without it the merge reads the whole table; with it Iceberg prunes to the batch's months. This cannot separate an event from its copy, because an event's `created_at` never changes. Spark rejects a subquery in a `MERGE` condition, so the bounds are computed first.
- The batch is deduplicated on `event_id` before the merge.
- A window with no tracked events makes no commit.

**The HMAC key stays out of the query plan.** The job reads the key once on the driver, and the Python UDF closes over it. Passed as a literal column instead, the key appears in `explain()` output and in the Spark UI. The UDF runs after the repository filter, on about 3,000 rows a day instead of 3.6 million. A missing user ID gives a null `actor_key`, which the required column rejects, so the run fails instead of loading a made-up user.

**The backfill runs in four parts of two to four months, with ten workers.** The window is 2025-11-01 to 2026-10-31, 8,760 hours.

- With two workers a month would not fit inside the 30-minute timeout. Ten workers and that timeout cap one run at 5 DPU hours, about USD 1.45; a test checks the cap.
- The fixed time of a run is billed for every worker, about USD 0.10 per run with ten. Fewer, larger runs pay it less often. The rough split puts a part of three to four months at 7 to 10 minutes.
- One run for the whole window was rejected: the rough split puts it above 20 minutes, close to the timeout, and a run that times out commits nothing.
- Each part is downloaded just before it is loaded. The download is fast enough that the seven-day expiry never gets close.
- The first plan was one month per run across two billing months, made when the estimate was USD 9.3. The December run was done that way; its measurement replaced both the estimate and the plan.

Left open: compaction and snapshot expiry stay on #9.

## Consequences

### Positive

- Interruption: a run that fails or is stopped can be started again with the same window. Checked on Glue: the second run added nothing.
- Correctness: the row count and the distinct user count of the table match the numbers counted from the raw files with a different engine (Athena on JSON).
- Billing: about USD 0.02 to 0.03 per sample day. A run that adds rows never rewrites existing files.
- Permissions: the role reads `raw/`, reads and writes `warehouse/`, reads the one secret and can update only this table. The job receives the secret's name, not its ARN, because the ARN contains the account ID.
- Lifecycle: both log groups are defined in the stack, so `cdk destroy` removes them.

### Negative

- A re-run that finds nothing new still commits an empty snapshot: no data file, but a new metadata file and manifest list of a few kB. Accepted. Checking first would read the target a second time on every normal run. Snapshot expiry removes them.
- The caller tracks which windows are loaded. A day that was never requested is simply missing, and only the hourly counts of the data quality checks show the gap.
- An event already in the table is never updated. A wrong value needs a delete or a reload, not a re-run.
- Small files: every run adds files to the partitions it touches (ADR-0005). Compaction is still needed.
- Performance: the job uses a Python UDF, because Spark 3.5 has no built-in HMAC function. Unnoticeable at this size.
- Observability: Spark UI and Glue job metrics are off, so stage timings are not visible. The difference between the two measured runs cannot be attributed.

### Follow-ups

- Record the DPU hours of each part and compare the total with the estimate (#8).
- Measure what a Glue run leaves behind after `cdk destroy` and add it to Full cleanup (#9).
- Data quality checks on the sample day (#9).
