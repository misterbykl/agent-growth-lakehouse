# ADR-0007: Source coverage table

- Status: Accepted
- Date: 2026-12-02

## Context

[ADR-0002](0002-data-source-and-validation.md) decided to measure how complete GH Archive is by comparing its opened pull requests with the monthly counts of the GitHub search API, and to keep the result as a `source_coverage` table in the lakehouse. It fixed the definition:

`coverage(repository, month) = pull requests opened in GH Archive / pull requests counted by the API`

It left open how the API counts are stored, how the table is built and where its schema lives. The `events` table is loaded ([ADR-0006](0006-loading-job.md)), so both sides of the ratio now exist.

Constraints from earlier decisions:

- **The API is called from a local machine, unauthenticated** (ADR-0002): 10 search requests per minute, no secret.
- **API data lives under `reference/github-api/`**, outside the 7-day lifecycle of `raw/` (ADR-0002).
- **The search API takes a name, not an ID** ([ADR-0003](0003-repository-identity.md)); the name comes from `reference/repos.csv`.
- **Everything is removable with `cdk destroy`**, and table schemas so far are in the stack and covered by unit tests ([ADR-0005](0005-iceberg-table-design.md)).

What we measured ourselves (2026-12-02):

- `scripts/fetch_pr_counts.py` made 384 requests (32 repositories, 12 months) between 08:30 and 09:17 UTC, 6.5 seconds apart. One request was rate limited and succeeded after a 3-second wait. Every request returned a count; the total is 265,706 pull requests.
- The count for `langchain-ai/langgraph` in 2026-09 is 236, the same as measured for ADR-0002 on 2026-11-17.
- `scripts/check_repos.py` ran first: 32 of 32 repository IDs still resolve to the names in `repos.csv`.

## Options

### A. Tables in the stack, filled by an Athena `MERGE`

CloudFormation creates two tables: an external table over the JSON count files, and an empty Iceberg table `source_coverage`. One `MERGE` statement in `sql/source_coverage.sql`, run by hand in Athena, joins the counts with the `events` table and writes one row per repository and month.

- Schemas are in code and unit tested, like the `events` table; both tables go with `cdk destroy`.
- No new compute, role or secret. Each query stays at Athena's 10 MB minimum, about USD 0.00005.
- The fill is a manual step, and the statement is not covered by any test.

### B. A second Glue job

A PySpark job reads the JSON files and the `events` table and writes `source_coverage`.

- Testable locally like the loading job, and it could be scheduled.
- A new job, role and script for 384 rows. The two-worker runs of the loading job used 0.066 to 0.089 DPU hours, about USD 0.02 to 0.03 each; a Glue run also takes minutes where Athena takes seconds.

### C. Athena `CREATE TABLE AS`

One statement creates and fills the table.

- The least code.
- The schema exists only in a SQL file, not in the stack or its tests. The statement cannot be run twice: the table must be dropped first, so a refresh is a delete followed by a create.

## Decision

Option A. The table is small and derived, so Athena is enough; Glue (B) adds a job and a role for a query that scans a few megabytes. Option C was rejected because every other table's schema is in the stack, and because a statement that must be preceded by a `DROP` is not safe to run again.

**Only the count is stored.** A search response with `per_page=1` also carries one pull request and its author. The script keeps `repo_id`, `full_name`, `month`, `pull_requests` and `fetched_at` and discards the rest. This differs from issue #10, which asked for one response file per request: it is one small JSON file per request, with five fields.

**Files are written locally, then copied.** The script writes to the git-ignored `data/github-api/<repo_id>/<YYYY-MM>.json` and skips a file that exists, so an interrupted run continues where it stopped. `aws s3 sync` copies the files to `reference/github-api/`.

**A row is identified by repository and month.** The `MERGE` updates a row that exists and inserts one that does not. The API counts are on the left side of the join, so a repository and month in which GH Archive recorded no opened pull request still gets a row, with zero pull requests and a coverage of zero. Coverage is null only when the API count itself is zero.

**Bots are counted on both sides**, as ADR-0002 requires.

Left open: why GH Archive holds so few of the pull requests (see below), and how the analysis presents pull request series with this coverage.

## Consequences

### What the table shows

Measured on 2026-12-02, after the fill. The table has 384 rows; a second run of the `MERGE` changed none of the totals.

| Month | Opened in GH Archive | Counted by the API | Coverage |
| --- | --- | --- | --- |
| 2025-11 | 2,084 | 5,877 | 0.355 |
| 2025-12 | 2,305 | 6,165 | 0.374 |
| 2026-01 | 3,915 | 11,500 | 0.340 |
| 2026-02 | 6,612 | 22,799 | 0.290 |
| 2026-03 | 5,535 | 29,249 | 0.189 |
| 2026-04 | 3,016 | 19,511 | 0.155 |
| 2026-05 | 1,768 | 18,824 | 0.094 |
| 2026-06 | 621 | 18,352 | 0.034 |
| 2026-07 | 170 | 27,166 | 0.006 |
| 2026-08 | 176 | 27,603 | 0.006 |
| 2026-09 | 3,224 | 36,764 | 0.088 |
| 2026-10 | 659 | 41,896 | 0.016 |
| Total | 30,085 | 265,706 | 0.113 |

- **GH Archive never holds more than 37% of the opened pull requests**, also in the months before the losses that ADR-0002 describes.
- **The fall from March 2026 is loss in the source, not a fall in activity:** the API counts rise over the same months.
- **Every repository is affected.** Over the whole window, coverage per repository runs from 0.077 to 0.265. No repository is near zero and none is near one, so a renamed repository or a wrong ID does not explain it.
- **One repository holds 47% of the API total** (124,873 of 265,706). Its own coverage is 0.104, close to the overall figure, but the monthly rows above follow it closely.

Not measured: the cause. One observation points at the raw files and away from the loading job: for the sample day 2025-12-02, 80 opened pull requests were counted directly from the raw JSON (ADR-0005), while the API's December count averages 199 a day. That is one day against a monthly average, so it is an indication and not proof.

### Positive

- Billing: no cost for the API; Athena queries at the 10 MB minimum; 384 small objects in S3.
- Lifecycle: both tables are in the stack, and the count files are in the stack's bucket, so `cdk destroy` removes all of it. The `events` table's CloudFormation resource is unchanged by this addition.
- Interruption: the fetch skips files that exist, and the `MERGE` gives the same table when it is run again (measured).
- Permissions: no new role and no secret.
- Observability: `sql/source_coverage.sql` checks the counts before the fill (384 rows, 32 repositories, 12 months) and the table after it.
- Correctness: the comparison is the first independent count for the whole window, a follow-up of ADR-0006.

### Negative

- Correctness: coverage of pull requests is not coverage of stars (ADR-0002). The table says how complete the source is for one event type.
- Correctness: ADR-0002's option A assumed that the collector misses events evenly across repositories. For pull requests the ratio differs by a factor of about three between repositories, and the smallest repositories have few events behind their ratio (22 of 83 for the highest).
- Schema and time: the counts are a reading of 2026-12-02. The API counts pull requests that exist on that day; `fetched_at` records it. A refresh means deleting the local files and running the script again, about 47 minutes.
- Lifecycle: after `cdk destroy` the counts exist only on the machine that fetched them, in a git-ignored directory.
- Interruption: the upload and the fill are manual steps, and the external table reads every file under the prefix: a stray file there changes the result. Statement 1 of the SQL file would show it.
- Correctness: the `MERGE` statement has no automated test; its checks are the row counts in the same file.
- Dependencies: Lake Formation now has three tables to cover instead of one.

### Follow-ups

- Communication: the README and every pull request chart must state the coverage. A trend in opened pull requests over time cannot be read from GH Archive for this window; a comparison between repositories within one month is less affected.
- Dependencies: the analysis (#11) decides how to use pull request series at this coverage, and whether contributor counts, which come from the same events, need the same caveat.
- Open question: why coverage is at most 37% from the first month. Comparing one repository and month event by event with the API's list would show which pull requests are missing.
- Numbering: the Lake Formation ADR, announced as ADR-0007 in ADR-0005 and issue #20, becomes ADR-0008.
