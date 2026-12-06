# ADR-0006: Loading job

- Status: Accepted
- Date: 2026-11-28, revised 2026-11-29 (event identity, backfill measurements)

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
| 2026-11-29, part 1: 2025-11 to 2026-02 (2,880 files, 99.7 GiB) | 10 | 514,760 rows, 2,880 hours with events | 504 s | 1.402 |
| 2026-11-29, part 2: 2026-03 to 2026-05 (2,208 files, about 71 GiB), first try | 10 | Failed: one raw file was missing. Nothing was written | 80 s | 0.224 |
| 2026-11-29, part 2 again, after the missing hour was downloaded | 10 | 889,681 rows, 5,088 hours with events | 371 s | 0.868 |
| 2026-11-29, part 1 again, after the event identity fix | 10 | Rows that the first load had dropped are added (see below) | 472 s | 1.314 |
| 2026-11-29, part 2 again, after the event identity fix | 10 | 889,694 rows: 13 more than before the fix | 386 s | 1.074 |
| 2026-11-29, part 3: 2026-06 to 2026-08 (2,208 files, about 41 GiB) | 10 | 961,319 rows | 319 s | 0.888 |
| 2026-11-29, part 4: 2026-09 to 2026-10 (1,464 files, 26.1 GiB) | 10 | 1,070,491 rows, 270,102 distinct `actor_key`, 32 repositories | 312 s | 0.867 |
| 2026-12-01, part 1 again, with the `repo.id` check | 10 | Succeeded | 525 s | 1.219 |
| 2026-12-01, part 2 again, with the `repo.id` check | 10 | Succeeded | 421 s | 0.946 |
| 2026-12-01, part 3 again, with the `repo.id` check | 10 | Succeeded | 361 s | 0.741 |
| 2026-12-01, part 4 again, with the `repo.id` check | 10 | Succeeded; 1,070,491 rows, 270,102 distinct `actor_key`, as before | 229 s | 0.446 |

Prices: Flex costs USD 0.29 per DPU hour (eu-central-1 price list, 2026-11-25). The December run cost about USD 0.19.

**The backfill as a whole.** The window is loaded: 8,760 files, 237.7 GiB of raw data, 1,070,491 rows.

- The four parts used 4.03 DPU hours, about USD 1.17. With the December run, the failed run and the two reloads, the ten-worker runs of November add up to 7.28 DPU hours, about USD 2.11.
- Loading the four parts again on 2026-12-01 for the `repo.id` check used 3.35 DPU hours, about USD 0.97. All ten-worker runs together: 10.63 DPU hours, about USD 3.08.
- Downloads: 720 files in 127 seconds, 2,136 in 375, 2,208 in 379, 2,208 in 260 and 1,464 in 169. That is 5.7 to 8.7 files per second.
- One download failed out of 8,736: the request for hour `2026-05-20-22` timed out while reading from GH Archive. The message was not retried before the load started, so the job stopped on the missing file. Downloading that hour again fixed it.
- 8,757 of the 8,760 hours have events. The three raw files were read with `jq`: one holds 587 events where its neighbours hold about 160,000, and two are full but hold no event of a tracked repository. Nothing was lost in the job.

**`event_id` does not identify an event.** Data quality check 2 found three IDs twice in the table after part 2. In the first seven months, 16 IDs appear twice:

- The two rows are different events every time: a different event type in all 16 pairs, a different repository in 14.
- The second event comes 59 to 68 days after the first. The gap shrinks over the window: 65 to 68 days for IDs first seen in November and December, 59 to 60 for March.
- Why GH Archive shows the same ID twice was not known when this was written. A report read on 2026-12-05 ([issue 326](https://github.com/igrigorik/gharchive.org/issues/326) in GH Archive's tracker) says that GitHub restarted the event ID sequence on 2025-10-08 or 09 and has run two sequences in parallel since, one for pushes, creations and deletions and one for the other event types, and that their IDs collide. That would fit the different event type in all 16 pairs. It was not verified here.
- The job treated the second event as a copy and dropped it without an error. 13 events were lost this way, about 0.0015% of the rows. Three pairs were in the table only because their two events fell into different parts.
- After the fix, loading parts 1 and 2 again added exactly those 13 rows.

**Every star and pull request event has a repository.** [ADR-0003](0003-repository-identity.md) matches events on `repo.id`, so an event without one would vanish in the join. The job now keeps a `WatchEvent` or `PullRequestEvent` without `repo.id` and gives it a null `repo_id`, which the required column rejects. All four parts were loaded again with this check on 2026-12-01:

- All four runs succeeded, so no such event exists in the 8,760 hours.
- The table has the same 1,070,491 rows and 270,102 distinct `actor_key` as before: a full reload of the window added nothing.

**Compaction, time travel and snapshot expiry**, measured with the statements in [`sql/maintenance.sql`](../../sql/maintenance.sql):

| | Before compaction | After |
| --- | --- | --- |
| Data files of the current snapshot | 60 | 48, one in each partition |
| Rows | 1,070,491 | 1,070,491 |
| Bytes | 27,722,697 | 27,837,150 |
| Smallest file | 3,103 bytes | 19,068 bytes |

- The backfill left little to compact. Every run wrote one file into each partition it touched, and the window was loaded in a few large runs. Only 12 of the 48 partitions had two files: the four of December 2025, loaded in two runs, and eight that received the 13 rows of the event identity fix.
- Athena's `OPTIMIZE` on 2026-12-01 rewrote those 12 partitions (394,790 rows) in 4 seconds and scanned 11.95 MB. It committed a `replace` snapshot; every load before it is an `append`.
- The replaced files stay in S3: 72 Parquet files, of which the table reads 48.
- Time travel reads the earlier versions: 1,070,491 rows in 60 files just before compaction, and 889,681 rows on the evening of 2026-11-29, before the event identity fix was loaded.
- `VACUUM` on 2026-12-02, with a snapshot age of three days and at least two snapshots kept, expired the two snapshots of 2026-11-28. 12 of 14 remain, the version before compaction can still be queried, and no data file was deleted: later snapshots use the files of the two expired ones.
- `VACUUM` on 2026-12-04, after one more `OPTIMIZE` and one more load of two days that added no row, left 2 snapshots and 48 Parquet files in S3: the 24 replaced files are deleted. The table still has 1,070,491 rows. The versions before compaction can no longer be queried: the time-travel statements of `sql/maintenance.sql` now fail or return the current version.

What we estimated but have not measured:

- **The first estimate was wrong by a factor of three.** Scaling the sample day by size (0.089 ÷ 0.86 × 245 GiB) gave 25.5 DPU hours, about USD 7.4, and USD 9.3 for the whole backfill. The December run used 0.641 DPU hours where that estimate said 2.2. Most of the sample day's run was fixed work (starting Spark, the commit), and scaling by size multiplied that share as well.
- **A rough split from the first two loads:** about 130 seconds of fixed time per run and about 1.2 executor seconds per file. It did not hold: parts 2 and 3 have the same number of files and took 371 and 319 seconds. The size of the files matters as well as their number.
- **The full window.** Scaled from December by size, the estimate was 6 to 8 DPU hours, USD 1.8 to 2.2 for Glue. The four parts used 4.03. The later months are smaller than December: GH Archive collected fewer events ([ADR-0002](0002-data-source-and-validation.md)).
- **The bill.** Storage, requests and the secret are still estimates: about USD 1.4 for seven days of raw storage and about USD 0.5 for the rest. With Glue at USD 2.11 the backfill is about USD 4, against a monthly budget of USD 10. Read on 2026-12-01, the budget for the project tag showed USD 2.22 for November, where the measured Glue runs come to about USD 2.16. Read again on 2026-12-03, with the month's cost data complete, November is USD 2.23: the first reading was already complete. It counts tagged resources only. Most of the raw storage (about USD 1.2) and the runs of 2026-12-01 fall into December, which stood at USD 1.41 on 2026-12-03. The stack was removed on 2026-12-04. December read USD 1.89 on 2026-12-05 and the same on 2026-12-06, so the project cost USD 4.12 in the two months.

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

**Insert-only `MERGE` (A), on `event_id` and `created_at`.** Overwriting partitions (B) is wrong for a monthly partition and a daily load. Delete-then-append (C) is not atomic.

The first version merged on `event_id` alone, as option A is written above. That lost events, because GH Archive shows some IDs twice for different events. Since 2026-11-29 an event is identified by its ID and its time together. Two rows are the same event only if both are equal.

Details of the merge:

- The `ON` condition also bounds `t.created_at` to the batch's own range, as literal timestamps. Without it the merge reads the whole table; with it Iceberg prunes to the batch's months. This cannot separate an event from its copy, because a copy has the same `created_at`, which is part of the identity. Spark rejects a subquery in a `MERGE` condition, so the bounds are computed first.
- The batch is deduplicated on `event_id` and `created_at` before the merge.
- `created_at` has a precision of one second. Two different events with the same ID in the same second would still become one row. The closest pair we measured is 59 days apart.
- A window with no tracked events makes no commit.

**The HMAC key stays out of the query plan.** The job reads the key once on the driver, and the Python UDF closes over it. Passed as a literal column instead, the key appears in `explain()` output and in the Spark UI. The UDF runs after the repository filter, on about 3,000 rows a day instead of 3.6 million. A missing user ID gives a null `actor_key`, which the required column rejects, so the run fails instead of loading a made-up user.

**A star or pull request event without a repository stops the run.** The join with the repository list is a left join followed by a filter. It keeps the events of tracked repositories and, for `WatchEvent` and `PullRequestEvent` only, the events that have no `repo.id` at all. Those reach the write with a null `repo_id` and fail it, the same way as a null `actor_key`. Other event types without a repository are dropped: the metrics do not use them.

**The backfill runs in four parts of two to four months, with ten workers.** The window is 2025-11-01 to 2026-10-31, 8,760 hours.

- With two workers a month would not fit inside the 30-minute timeout. Ten workers and that timeout cap one run at 5 DPU hours, about USD 1.45; a test checks the cap.
- The fixed time of a run is billed for every worker, about USD 0.10 per run with ten. Fewer, larger runs pay it less often. The rough split puts a part of three to four months at 7 to 10 minutes.
- One run for the whole window was rejected: the rough split puts it above 20 minutes, close to the timeout, and a run that times out commits nothing.
- Each part is downloaded just before it is loaded. The download is fast enough that the seven-day expiry never gets close.
- The first plan was one month per run across two billing months, made when the estimate was USD 9.3. The December run was done that way; its measurement replaced both the estimate and the plan.

**Maintenance runs in Athena, by hand.** `OPTIMIZE ... REWRITE DATA USING BIN_PACK` compacts and `VACUUM` expires snapshots. Both are single statements and need no new resource; a Spark procedure in a Glue job would cost the fixed time of a run, about USD 0.10, for a table of 28 MB. `VACUUM` keeps snapshots for three days and never fewer than two, set as table properties. Two snapshots keep one earlier version for time travel, and nothing in this project reads a version older than three days.

## Consequences

### Positive

- Interruption: a run that fails or is stopped can be started again with the same window. Checked on Glue: the second run added nothing, and the run that failed on a missing file wrote nothing.
- Repair: because raw files were still there and a reload only adds what is missing, the 13 lost events were recovered by loading two parts again, for about USD 0.69.
- Correctness: the row count and the distinct user count of the table match the numbers counted from the raw files with a different engine (Athena on JSON).
- Billing: about USD 0.02 to 0.03 per sample day. A run that adds rows never rewrites existing files.
- Permissions: the role reads `raw/`, reads and writes `warehouse/`, reads the one secret and can update only this table. The job receives the secret's name, not its ARN, because the ARN contains the account ID.
- Lifecycle: both log groups are defined in the stack, so `cdk destroy` removes them.

### Negative

- A wrong assumption about identity loses rows without an error. The check that found it looks only at the table, and saw the reused IDs only because the window was loaded in parts. Loaded in one run, all 16 second events would have been dropped and the check would have passed.
- An hour without events is not always a gap. Three hours of the window have a raw file and no event of a tracked repository, so "one hour for every loaded file" cannot be checked from the table alone.
- The `repo.id` check sees only events that Spark could parse. The job reads JSON in the default permissive mode: a malformed line becomes a row of nulls, has no event type and is dropped by the filter without being counted.
- A re-run that finds nothing new still commits an empty snapshot: no data file, but a new metadata file and manifest list of a few kB. Accepted. Checking first would read the target a second time on every normal run. Snapshot expiry removes them.
- The caller tracks which windows are loaded. A day that was never requested is simply missing, and only the hourly counts of the data quality checks show the gap.
- An event already in the table is never updated. A wrong value needs a delete or a reload, not a re-run.
- Small files: every run adds files to the partitions it touches (ADR-0005). After the backfill that was 60 files where 48 are enough; a daily load would add up to 4 files a day.
- Maintenance is not scheduled. The snapshot age is counted from the moment `VACUUM` runs, so the same statement expires more on a later day, and nothing runs it unless someone does.
- Compaction frees no storage by itself. The 24 files it replaced are deleted only when every snapshot that uses them has expired, and with two snapshots kept that needs a commit after the compaction.
- The retention is a table property set in Athena, not in the stack. A table created again by `cdk deploy` starts with Athena's defaults (five days, one snapshot).
- Performance: the job uses a Python UDF, because Spark 3.5 has no built-in HMAC function. Unnoticeable at this size.
- Observability: Spark UI and Glue job metrics are off, so stage timings are not visible. The difference between the two measured runs cannot be attributed.

### Follow-ups

- Compare the row counts with an independent count for the whole window, not only for the sample day. Done on 2026-12-02 for opened pull requests: GH Archive holds 30,085 of the 265,706 that the GitHub API counts ([ADR-0007](0007-source-coverage-table.md)).
- Read the budget again once the cost data for November is complete, and record the final amount (#8). Done on 2026-12-03: USD 2.23.
- Run `VACUUM` again after 2026-12-04 and a later commit, and record whether the 24 replaced files are deleted (72 Parquet files now, 48 expected) (#9). Done on 2026-12-04: 48 files, 2 snapshots.
- Measure what a Glue run leaves behind after `cdk destroy` and add it to Full cleanup (#9). Done on 2026-12-04: nothing. After 8,760 loaded hours and the later runs, no log group with `aws-glue` in its name was left; the two log groups of the job are defined in the stack and went with it.
