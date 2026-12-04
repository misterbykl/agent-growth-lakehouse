# agent-growth-lakehouse

How 31 open-source AI agent projects grew over twelve months, built as a small end-to-end lakehouse on AWS: S3, Glue, Apache Iceberg, Lake Formation and Athena, all defined in AWS CDK (Python). One command deploys it, one removes it.

This is a portfolio and learning project, not a production system. It claims only what it measures, and it says where the data is too thin to carry a conclusion. Scope and the definition of done are in the [project brief](docs/project-brief.md).

## What it shows

### Growth

![Share of the stars the 31 repositories received each month](docs/charts/star_share.svg)

Each line is a repository's share of all stars that the 31 repositories of the main cohort received in a month, November 2025 to October 2026. A share is used, not a count, because the source loses events: if it loses them evenly, the loss cancels out. That is an assumption, not a measurement ([ADR-0002](docs/adr/0002-data-source-and-validation.md)).

- The four coloured lines are the repositories with the highest share in any single month: `anomalyco/opencode` (54% in January 2026, 18,055 stars), `openai/codex` (25% in August 2026), `aaif-goose/goose` (14% in April 2026) and `google-gemini/gemini-cli` (12% in November 2025). The choice rewards a peak, not a steady share.
- The peak of `openai/codex` is 104 stars: it falls in a shaded month.
- The shaded months rest on few events: the cohort received 14,559 stars in November 2025 and 488 and 416 in July and August 2026. A large share in those months can be a handful of stars.
- A 32nd repository, `openclaw/openclaw`, is kept out of the shares as a case study: in January 2026 it received 43,008 stars, more than the whole cohort (33,167).
- Repository names are those of 2026-11-24. Repositories are matched by `repo.id`, so a rename does not split a series ([ADR-0003](docs/adr/0003-repository-identity.md)).

The queries are in [`sql/analysis.sql`](sql/analysis.sql): star share, contributors with coverage, a breakdown by category and by who maintains the project, the case study, and a monthly ranking with the change in position.

### How complete the source is

![Share of opened pull requests that GH Archive holds](docs/charts/source_coverage.svg)

[GH Archive](https://www.gharchive.org/) is the only source of the events. To find out how much of the activity it holds, the opened pull requests in the lakehouse were compared with the counts of the GitHub search API for every repository and month ([ADR-0007](docs/adr/0007-source-coverage-table.md)).

- GH Archive holds 30,085 of 265,706 opened pull requests: 11.3%.
- It never holds more than 37.4% in a month, and 0.6% in July and August 2026.
- The fall is in the source, not in the activity: the API's counts rise over the same months.
- Every repository is affected, from 7.7% to 26.5% over the whole window.

What follows from that: a trend in pull requests or contributors over time cannot be read from this data. Contributor counts are lower bounds. Coverage of pull requests is not coverage of stars, and star coverage cannot be measured: GitHub lists stargazers with dates only for a repository's collaborators. Why coverage is this low from the first month is not known.

### Access control

Two roles run the same statement on the same Iceberg table and get different results ([ADR-0008](docs/adr/0008-lake-formation-permission-model.md), [`sql/access_control.sql`](sql/access_control.sql)). Measured on 2026-12-04:

| Statement | Organisation role (row filter) | No-user-name role (column filter) |
| --- | --- | --- |
| Events per `repo_owner` | 7 owners, 220,648 events | 30 owners, 1,070,491 events |
| The same with `count(DISTINCT actor_login)` | 7 owners, with counts | `COLUMN_NOT_FOUND` |

The organisation role sees only the owners of its filter. The no-user-name role sees every row, 1,070,491 is the row count of the table, but for it the column `actor_login` does not exist.

The location is registered with Lake Formation in hybrid access mode. Lake Formation restricts these two roles; it does not protect the lake as a whole. Everyone who is not opted in, including the loading job, still reads and writes through IAM. Neither role has S3 access to the data, and each has its own Athena workgroup and result prefix, because Lake Formation does not protect query results.

## Architecture

```mermaid
flowchart LR
    gha[GH Archive<br/>hourly files] --> fn
    seed[Seeder<br/>Lambda, run by hand] --> q[SQS queue]
    q --> fn[Downloader<br/>Lambda]
    q -. after 3 failures .-> dlq[Dead-letter queue]
    fn --> raw[(S3 raw/<br/>expires after 7 days)]
    raw --> job[Glue job<br/>PySpark, MERGE]
    key[Secrets Manager<br/>HMAC key] --> job
    job --> events[(S3 warehouse/<br/>Iceberg table events)]
    api[GitHub search API<br/>local script] --> ref[(S3 reference/<br/>counts and repository list)]
    events --- cat[Glue Data Catalog]
    ref --- cat
    cat --> athena[Athena<br/>three workgroups]
    lf[Lake Formation<br/>row and column filter] --> athena
    athena --> user[Unrestricted user<br/>through IAM]
    athena --> r1[Organisation role]
    athena --> r2[No-user-name role]
```

- **Raw layer:** each GH Archive hour unchanged, 8,760 files for the window, deleted after 7 days.
- **Processed layer:** one Iceberg table, `events`, with 1,070,491 rows of 32 repositories, partitioned by `month(created_at)` and `bucket(4, repo_id)`. User IDs are stored as an HMAC.
- **Model:** the fact table `events`, the dimensions `repos` and `months`, and the data quality table `source_coverage`.
- **Everything is in one CDK stack**, covered by 131 unit tests.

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

A budget of USD 10 a month filters on the tag `project=agent-growth-lakehouse`. November 2026, the month of the backfill and the load, cost USD 2.23.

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

### Redraw the charts

```bash
python3 scripts/make_charts.py
```

The charts are drawn from the query results in [`docs/charts/results`](docs/charts/results), which hold counts per repository and month and no user.

## Repository layout

| Path | Content |
| --- | --- |
| `infra/` | The CDK app, the Lambda functions, the Glue script and their tests |
| `sql/` | Athena statements, each with its expected and measured result |
| `scripts/` | Local scripts: repository ID check, API counts, charts, a query runner |
| `reference/` | The list of the 32 repositories |
| `docs/` | The brief, the ADRs and the charts |
