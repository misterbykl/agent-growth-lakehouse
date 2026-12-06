# agent-growth-lakehouse

[![Tests](https://github.com/misterbykl/agent-growth-lakehouse/actions/workflows/tests.yml/badge.svg)](https://github.com/misterbykl/agent-growth-lakehouse/actions/workflows/tests.yml)
[![Repository check](https://github.com/misterbykl/agent-growth-lakehouse/actions/workflows/repo-check.yml/badge.svg)](https://github.com/misterbykl/agent-growth-lakehouse/actions/workflows/repo-check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A small end-to-end lakehouse on AWS: S3, Glue, Apache Iceberg, Lake Formation and Athena, all defined in AWS CDK (Python). One command deploys it, one removes it. It measures how 31 open-source AI agent projects grew over twelve months.

This is a portfolio and learning project, not a production system. It claims only what it measures, and it says where the data is too thin to carry a conclusion. Scope and the definition of done are in the [project brief](docs/project-brief.md).

![Architecture: GH Archive files are downloaded to Amazon S3, loaded into an Iceberg table by an AWS Glue job, and queried with Amazon Athena under AWS Lake Formation filters](docs/architecture.svg)

**What was built**

- **Ingestion.** 8,760 hourly GH Archive files, 237.7 GiB, are downloaded to Amazon S3 by AWS Lambda behind an Amazon SQS queue, with a dead-letter queue for the hours that fail. [Architecture](#architecture)
- **Loading.** An AWS Glue job merges 1,070,491 events into one Apache Iceberg table, so a window can be loaded twice without duplicates.
- **Access control.** AWS Lake Formation gives two roles different results for the same Amazon Athena statement: one sees the rows of seven owners, the other sees every row but not the user name column. [More](#access-control)
- **Operation.** One CDK stack with 132 unit tests. Building it, running it and removing it cost about USD 4, under a budget of USD 10 a month. [Cost](#cost)

**What the data shows**

1. **One repository outgrew all the others together.** `openclaw/openclaw` received 43,008 stars in January 2026; the 31 repositories of the main cohort received 33,167. [More](#growth)
2. **Coding agents take most of the stars.** They are 10 of the 31 repositories and hold between 48% and 74% of the cohort's stars in every month. [More](#growth)

**How far to read it.** Both results compare repositories within the same month, on star events from GH Archive, and the archive loses events: it holds 11.3% of the pull requests that were opened in these repositories. That loss is a reported problem of the source ([issue 326](https://github.com/igrigorik/gharchive.org/issues/326)), not a finding of this project. It was measured here to know how far the charts can be read: they hold if the loss is even across repositories, and that is an assumption. [More](#how-complete-the-source-is)

What went wrong on the way is [listed below](#what-went-wrong).

**State.** The stack ran from November 2026 and was removed with `cdk destroy` on 2026-12-04. Nothing of it is deployed. The numbers below are measurements from that period; the query results behind the charts are stored in [`docs/charts/results`](docs/charts/results).

## Architecture

The numbers are those in the [diagram at the top](docs/architecture.svg).

1. A Lambda function, run by hand, puts one message per hour of the window on an SQS queue. An hour that fails three times goes to the dead-letter queue.
2. The downloader, a second Lambda function, copies each hourly GH Archive file to `raw/`.
3. A Glue job reads `raw/`, keeps the events of the 32 repositories, replaces user IDs with an HMAC (the key is in Secrets Manager) and merges the rows into the Iceberg table under `warehouse/`.
4. A local script asks the GitHub search API for the pull request counts; they are stored under `reference/` with the repository list.
5. Athena reads all of it through the Glue Data Catalog, in three workgroups.
6. Lake Formation filters what two roles see in `events`: one gets the rows of seven owners, the other gets every row without `actor_login`. Everyone else reads through IAM.


- **Raw layer:** each GH Archive hour unchanged, 8,760 files for the window, deleted after 7 days.
- **Processed layer:** one Iceberg table, `events`, with 1,070,491 rows of 32 repositories, partitioned by `month(created_at)` and `bucket(4, repo_id)`. User IDs are stored as an HMAC.
- **Model:** the fact table `events`, the dimensions `repos` and `months`, and the data quality table `source_coverage`.
- **Everything is in one CDK stack**, covered by 132 unit tests.

## Access control

Two roles run the same statement on the same Iceberg table and get different results ([ADR-0008](docs/adr/0008-lake-formation-permission-model.md), [`sql/access_control.sql`](sql/access_control.sql)). Measured on 2026-12-04:

| Statement | Organisation role (row filter) | No-user-name role (column filter) |
| --- | --- | --- |
| Events per `repo_owner` | 7 owners, 220,648 events | 30 owners, 1,070,491 events |
| The same with `count(DISTINCT actor_login)` | 7 owners, with counts | `COLUMN_NOT_FOUND` |

The organisation role sees only the owners of its filter. The no-user-name role sees every row, 1,070,491 is the row count of the table, but for it the column `actor_login` does not exist.

The location is registered with Lake Formation in hybrid access mode. Lake Formation restricts these two roles; it does not protect the lake as a whole. Everyone who is not opted in, including the loading job, still reads and writes through IAM. Neither role has S3 access to the data, and each has its own Athena workgroup and result prefix, because Lake Formation does not protect query results.

## What the data shows

### Growth

![Share of the stars the 31 repositories received each month](docs/charts/star_share.svg)

Each line is a repository's share of all stars that the 31 repositories of the main cohort received in a month, November 2025 to October 2026. A share is used, not a count, because the source loses events: if it loses them evenly, the loss cancels out. That is an assumption, not a measurement ([ADR-0002](docs/adr/0002-data-source-and-validation.md)).

- The four coloured lines are the repositories with the highest share in any single month: `anomalyco/opencode` (54% in January 2026, 18,055 stars), `openai/codex` (25% in August 2026), `aaif-goose/goose` (14% in April 2026) and `google-gemini/gemini-cli` (12% in November 2025). The choice rewards a peak, not a steady share.
- The peak of `openai/codex` is 104 stars: it falls in a shaded month.
- The shaded months rest on few events: the cohort received 14,559 stars in November 2025 and 488 and 416 in July and August 2026. A large share in those months can be a handful of stars.
- Repository names are those of 2026-11-24. Repositories are matched by `repo.id`, so a rename does not split a series ([ADR-0003](docs/adr/0003-repository-identity.md)).

![Stars per month: one repository against the 31 of the main cohort](docs/charts/case_study_openclaw.svg)

A 32nd repository, `openclaw/openclaw`, is kept out of the shares as a case study. In January 2026 it received 43,008 stars, more than the whole cohort (33,167); inside the cohort it would have held more than half of every share for three months and flattened the other 31 lines. This chart shows counts, not shares, so it also shows the source's loss: both lines fall towards zero from May 2026, while the API's pull request counts for the same repositories rise.

![Share of the main cohort's stars by category, per month](docs/charts/star_share_by_group.svg)

The same shares, added up by category. The 10 coding agents hold between 48% and 74% of the cohort's stars in every month, the 16 frameworks between 18% and 42%, and the 5 general agents between 8% and 16%. The peak of January 2026 is one repository, `anomalyco/opencode`. The labels at the right give the share in October 2026. July and August 2026 rest on 488 and 416 stars, as above. The query also splits each category by who maintains the project; the chart leaves that out to keep three readable bands.

The queries are in [`sql/analysis.sql`](sql/analysis.sql): star share, contributors with coverage, a breakdown by category and by who maintains the project, the case study, and a monthly ranking with the change in position.

### How complete the source is

![Share of opened pull requests that GH Archive holds](docs/charts/source_coverage.svg)

[GH Archive](https://www.gharchive.org/) is the only source of the events. To find out how much of the activity it holds, the opened pull requests in the lakehouse were compared with the counts of the GitHub search API for every repository and month ([ADR-0007](docs/adr/0007-source-coverage-table.md)).

- GH Archive holds 30,085 of 265,706 opened pull requests: 11.3%.
- It never holds more than 37.4% in a month, and 0.6% in July and August 2026.
- The fall is in the source, not in the activity: the API's counts rise over the same months.
- Every repository is affected, from 7.7% to 26.5% over the whole window.

![Share of opened pull requests that GH Archive holds, per repository](docs/charts/source_coverage_by_repository.svg)

No repository is near 100% and none is near zero, so a renamed repository or a wrong ID does not explain the loss. The best covered repositories are small ones: `letta-ai/letta` has 22 of 83 pull requests.

What follows from that: a trend in pull requests or contributors over time cannot be read from this data. Contributor counts are lower bounds. Coverage of pull requests is not coverage of stars, and star coverage cannot be measured: GitHub lists stargazers with dates only for a repository's collaborators.

**The loss is a reported problem of the source.** It was found after the measurement, on 2026-12-05, in GH Archive's issue tracker:

- [Issue 310](https://github.com/igrigorik/gharchive.org/issues/310), July 2025: events drop sharply after 2025-05-23.
- [Issue 320](https://github.com/igrigorik/gharchive.org/issues/320), May 2026: fewer and fewer star events are captured since June 2025.
- [Issue 326](https://github.com/igrigorik/gharchive.org/issues/326), October 2026: the hourly files hold about 3,000 events since 2026-10-27, where 60,000 to 170,000 are normal. In its comments the reporter, who works on CNCF DevStats, counts pull request events in sampled hours: 10,632 in January 2026, 2,986 in early March, 108 in August.

That is consistent with the table here: 34.0% in January, 18.9% in March, 0.6% in August. It is not a confirmation. Those counts are for all of GitHub in single sampled hours; this project counts opened pull requests of 32 repositories over whole months.

The reporter's explanation is that the collector reads only the first page of 100 events on each poll since a change of 2025-05-24, and so misses what does not fit on it. The maintainers have not answered in the issue, and this project did not test the explanation: the cause is reported, not confirmed.

The same reports say that star events are lost as well: 3,838 in a sampled hour early in 2026, 25 in August. The growth chart above uses star events. A share stays right only if the loss is even across repositories, and that remains an assumption.

## Why these decisions

| Decision | Chosen | Main reason |
| --- | --- | --- |
| [ADR-0001](docs/adr/0001-ingestion.md) Ingestion | Download the hourly files to S3, keep them 7 days | The raw layer is 237.7 GiB; keeping it would break the budget |
| [ADR-0002](docs/adr/0002-data-source-and-validation.md) Source and validation | GH Archive, checked against the GitHub API | The source is known to lose events; the loss has to be measured, not assumed |
| [ADR-0003](docs/adr/0003-repository-identity.md) Repository identity | Match by `repo.id` | Names change, IDs do not |
| [ADR-0004](docs/adr/0004-downloader.md) Downloader | SQS queue and one Lambda call per hour | Retries and a list of failed hours without code |
| [ADR-0005](docs/adr/0005-iceberg-table-design.md) Table design | One narrow fact table, dimensions outside it | Ten columns answer the question; `vendor_owned` and `category` can change without a rewrite |
| [ADR-0006](docs/adr/0006-loading-job.md) Loading | Glue job with `MERGE` on the event identity | A window can be loaded again without duplicates |
| [ADR-0007](docs/adr/0007-source-coverage-table.md) Source coverage | Tables in the stack, filled by one Athena `MERGE` | 384 rows do not need a second job |
| [ADR-0008](docs/adr/0008-lake-formation-permission-model.md) Permissions | Lake Formation in hybrid access mode | The loading job and the maintenance keep working unchanged |

Each ADR lists the options that were rejected and what the decision costs.

## Cost

A budget of USD 10 a month filters on the tag `project=agent-growth-lakehouse`. It counts tagged resources only.

| Month | Cost | Read on |
| --- | --- | --- |
| November 2026: the backfill and the load | USD 2.23 | 2026-12-03, with the month's cost data complete |
| December 2026: storage, Lake Formation, the last runs, until the removal on 2026-12-04 | USD 1.89 | 2026-12-05 and again on 2026-12-06, two days after the removal: the same amount |
| Total | USD 4.12 | |

## Run it

Deploying, testing and removing the stack are described in [`infra/README.md`](infra/README.md), including what `cdk destroy` leaves behind. The commands below use the stack's outputs.

### Start the backfill

The seeder puts one message per hour on the queue; it is never started by a deploy. The window is given as first and last hour, both included:

```bash
aws lambda invoke --function-name <SeederFunctionName> --cli-binary-format raw-in-base64-out --payload '{"start":"2025-11-01-0","end":"2025-11-01-23"}' /dev/stdout
```

A window can be seeded again: the downloader skips hours that are already in S3. At most eight downloads run at once.

### Inspect the dead-letter queue

An hour that fails three times is moved to the dead-letter queue and kept for 14 days. Find the queue and count its messages:

```bash
aws sqs list-queues --queue-name-prefix AgentGrowthLakehouse-DownloaderDeadLetterQueue --query 'QueueUrls[0]' --output text
```

```bash
aws sqs get-queue-attributes --queue-url <url> --attribute-names ApproximateNumberOfMessages
```

Read which hours failed, without removing them:

```bash
aws sqs receive-message --queue-url <url> --max-number-of-messages 10 --visibility-timeout 0 --query 'Messages[].Body'
```

The backfill is complete when `raw/` holds 8,760 objects and this queue is empty.

### Load and query

```bash
aws glue start-job-run --job-name <LoaderJobName> --arguments '{"--start":"2025-11-01-0","--end":"2025-11-01-23"}'
```

Then run the statements of [`sql/`](sql/) in Athena, workgroup `agent-growth-lakehouse`: `source_coverage.sql`, `analysis.sql`, `maintenance.sql` and `access_control.sql`.

### Rebuild from nothing

`cdk deploy` creates the infrastructure: the bucket, the empty tables, the job, the roles and the Lake Formation set-up. The data comes from the steps below, in this order. `<bucket>` is the stack's lake bucket.

1. **Deploy** the stack ([`infra/README.md`](infra/README.md)).
2. **Backfill** the window, `2025-11-01-0` to `2026-10-31-23`, with the seeder as above: 8,760 files, 237.7 GiB, a few hours.
3. **Load** the window with the Glue job, in parts if wanted, within 7 days of the download: the raw files expire. The four parts of the first load used 4.03 DPU hours, about USD 1.17.
4. **Copy the repository list** to the prefix of the `repos` table:

   ```bash
   aws s3 cp reference/repos.csv s3://<bucket>/reference/repos/repos.csv
   ```

5. **Fetch and copy the API counts.** The fetch takes about 47 minutes and skips files that exist in the git-ignored `data/github-api/`:

   ```bash
   python3 scripts/fetch_pr_counts.py
   ```

   ```bash
   aws s3 sync data/github-api s3://<bucket>/reference/github-api/
   ```

6. **Fill the coverage table:** statement 2 of `sql/source_coverage.sql`.
7. **Create the views:** statements 2 and 3 of `sql/analysis.sql`.
8. **Set the snapshot retention** and compact: `sql/maintenance.sql`.

What a rebuild does not bring back:

- `actor_key` values. A deploy creates a new HMAC key, so the same user gets a different key. Counts of contributors are not affected.
- The API counts of 2026-12-02, unless `data/github-api/` still exists locally: a new fetch counts the pull requests that exist on that day.
- The snapshot history of the table.
- The names of the two restricted roles, which carry a generated suffix.

### Redraw the charts

```bash
python3 scripts/make_charts.py
```

The charts are drawn from the query results in [`docs/charts/results`](docs/charts/results), downloaded from Athena on 2026-12-04. They hold counts per repository and month and no user. The results of the contributor query and of the ranking are kept there too, without a chart: at this coverage a contributor trend would show the source's loss, not the activity.

The architecture diagram is drawn the same way, by `python3 scripts/make_architecture.py`. It follows the layout of AWS architecture diagrams and uses the AWS Architecture Icons, which are kept in [`docs/aws-icons`](docs/aws-icons) with a note on where they come from.

## What went wrong

Mistakes and surprises, each with where it is recorded.

- **The source was trusted before it was measured.** The plan was a growth analysis on GH Archive. A comparison with the GitHub API, made after the load, showed that the archive holds 11.3% of the opened pull requests. The comparison belongs before the analysis ([ADR-0007](docs/adr/0007-source-coverage-table.md)). So does a look at the source's issue tracker: the first report of dropped events ([issue 310](https://github.com/igrigorik/gharchive.org/issues/310)) is from July 2025, before this project began, and it was read only after the project was finished.
- **An event ID that is not unique.** GH Archive shows some IDs twice, for different events. The job took the second event for a copy and dropped it without an error: 13 events, 0.0015% of the rows. No check could see those 13; the duplicate check showed three pairs of the same kind that had reached the table, and they led to the cause. The identity is now the ID with the timestamp, and loading the same hours again brought the 13 events back ([ADR-0006](docs/adr/0006-loading-job.md)). A report in [issue 326](https://github.com/igrigorik/gharchive.org/issues/326) says that GitHub restarted the event ID sequence in October 2025 and has run two sequences since, whose IDs collide. That would explain it; this project did not verify it.
- **A cost estimate from one sample day.** Scaled up, it said USD 9.3 for the backfill. It came to about USD 4 ([ADR-0006](docs/adr/0006-loading-job.md)).
- **A row filter that was not SQL.** The expression was first built as `repo_owner IN ['a', 'b']`, a Python list. Four unit tests passed, because they looked for the names and not at the syntax. A fifth test now does.
- **`cdk destroy` failed the first time.** CloudFormation deleted two Lake Formation opt-ins at the same moment and Lake Formation refused one. A second run finished ([Full cleanup](infra/README.md#full-cleanup)).
- **A directory that Git ignored without a word.** The chart data was first stored in `docs/charts/data`, and the rule `data/` in `.gitignore`, meant for local downloads, matched it. The directory is now `docs/charts/results`.

## Limits and future work

What the project did not do or did not measure. Each line is a place to continue.

**The data**

- Why GH Archive holds so little of the activity is reported ([issue 326](https://github.com/igrigorik/gharchive.org/issues/326)) but not confirmed, neither by its maintainers nor by this project.
- The measurement was not repeated on another archive. OpenDigger publishes a mirror in the same format ([issue 323](https://github.com/igrigorik/gharchive.org/issues/323)), but it starts on 2026-09-06, so it could cover only the last two months of the window. It was not tried.
- Star coverage cannot be measured, and star events are reported to be lost as well. The growth chart rests on the assumption that the loss is even across repositories.

**Access control**

- A view over `events` was not tested with a restricted role, nor were the Lake Formation modes of the Glue job.
- Lake Formation restricts two roles. Everyone else still reads the table through IAM and S3.
- The opt-ins of the two roles could not be listed, because the working role is not a Lake Formation administrator.

**Deploy and teardown**

- The first `cdk destroy` failed on the concurrent delete of the two opt-ins. They now run one at a time; that change has not been through a deploy and a destroy.
- The stack was deployed to an account that was already in use, not to a clean one.
- Removing the bootstrap stack `CDKToolkit` was not tested.
- CI runs 111 of the 132 unit tests of the stack. The other 21 test the transformation and the merge of the Glue job; they need PySpark and a Java runtime, which CI does not install, and are skipped there. All 132 run locally (`uv sync --group spark`, then `uv run pytest tests/unit` in `infra/`).

## Repository layout

| Path | Content |
| --- | --- |
| `infra/` | The CDK app, the Lambda functions, the Glue script and their tests |
| `sql/` | Athena statements, each with its expected and measured result |
| `scripts/` | Local scripts: repository ID check, API counts, charts, the architecture diagram, a query runner, the teardown check |
| `reference/` | The list of the 32 repositories |
| `docs/` | The brief, the ADRs and the charts |
