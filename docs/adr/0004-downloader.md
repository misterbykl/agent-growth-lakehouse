# ADR-0004: Downloader service

- Status: Accepted
- Date: 2026-11-24

## Context

[ADR-0001](0001-ingestion.md) decided to copy every hourly GH Archive file of the 12-month window unchanged into the raw layer (`raw/` in the lake bucket), and to do it inside AWS. It left the service open. This ADR chooses it.

Constraints from earlier decisions:

- **No VPC.** Inside a VPC the download would need a NAT Gateway (about USD 30 a month plus about USD 11 for the full window), which breaks the USD 10 budget ([ADR-0001](0001-ingestion.md)).
- **Once and complete.** Raw files expire after 7 days. The repository list must be frozen before the backfill, because adding a repository later means re-downloading ([ADR-0003](0003-repository-identity.md)).
- **Idempotent by key.** Each hour maps to one S3 key. An S3 PUT replaces the whole object, so a re-run can skip keys that already exist and overwrite at no extra cost ([ADR-0001](0001-ingestion.md)).
- **No orchestration service.** Airflow and Step Functions are out of scope for this project (`docs/project-brief.md`, Out of scope).
- **Removable with `cdk destroy`.**

What we measured ourselves (2026-11-24, `HEAD` requests to `data.gharchive.org`):

- **Volume.** About 8,760 hourly files and about 245 GiB for the window ([ADR-0001](0001-ingestion.md)).
- **File size.** 72 hours sampled from three days (2025-12-02, 2026-03-10, 2026-07-14):
  - The smallest file was 20.0 MB, the largest 43.6 MB (2026-03-10 23:00), and the mean 31.3 MB.
  - After the collector loss of 2026-10-14 files are much smaller, for example 5 MB for 2026-11-02 15:00 ([ADR-0002](0002-data-source-and-validation.md)).
  - Every requested hour existed.

What we estimated but have not measured:

- **Throughput from `data.gharchive.org` into AWS.** On a laptop a 35 MB file downloaded in a few seconds. The rate from eu-central-1 is unknown until the first run.
- **Prices for eu-central-1** as of 2026-11, before free tier:
  - Lambda: USD 0.0000166667 per GB-second and USD 0.20 per million requests.
  - SQS: USD 0.40 per million requests.
  - Glue: USD 0.44 per DPU-hour.

## Options

All options stream each file from GH Archive straight into S3, without storing it on local disk, and skip keys that already exist.

### A. Lambda per hour, fed by an SQS queue

A seed step puts one message per hour (about 8,760) on an SQS queue. A Lambda function outside any VPC takes each message, downloads that hour and writes it to `raw/`. Failed messages are retried and finally land in a dead-letter queue.

- **Parallel and resumable without code.** SQS spreads the work and retries failures. The dead-letter queue lists exactly the hours that failed.
- **Cost:** about 8,760 invocations × 10 s × 0.5 GB ≈ 44,000 GB-seconds, roughly USD 0.75 before free tier. SQS adds about 26,000 requests, which costs well under a cent.
- **Limits fit:** one file at most about 45 MB, so the 15-minute timeout and 512 MB of memory leave a wide margin.
- **More moving parts:** a queue, a dead-letter queue, an event source mapping and a seed step. Concurrency needs a cap, so that hundreds of parallel downloads do not hit GH Archive at once.
- A queue is close to the orchestration that is out of scope, though it does no scheduling or branching.

### B. One Glue Python shell job

One Glue Python shell job loops over the window, downloads each hour that is not yet in S3 (using a few threads) and writes it to `raw/`. A re-run continues from where the last one stopped.

- **Fewest parts:** one job and one script, in the same service as the loading step ([project brief](../project-brief.md)).
- **Cost:** the smallest size is 1/16 DPU. About 12 hours sequentially is roughly USD 0.35; threads shorten that.
- **Long single run:** progress lives in the S3 listing, not in a queue. A failed hour is only visible in the job log, and the job has to be started again by hand.
- **Slower feedback:** Glue jobs take longer to start than Lambda, and testing locally needs a different set-up than the job itself.

### C. Lambda per day, invoked from a local script

A Lambda function outside any VPC downloads the 24 hours of one day per invocation. A script on the developer's machine calls it once for each of the 365 days and reports any day that failed.

- **No queue:** only one AWS resource besides the bucket. The data still flows only inside AWS; the laptop only sends 365 small requests.
- **Cost:** the same Lambda compute as option A, about USD 0.75 before free tier.
- **Limits:** 24 files of up to 45 MB must finish within 15 minutes, which needs about 1.2 MB/s or more. That is likely but not measured.
- **Depends on the laptop:** the backfill runs only while the script runs. Thanks to the skip-if-exists rule, an interrupted run continues where it stopped.
- The run is not reproducible from AWS alone. Someone has to keep the script and run it.

## Decision

Decision effectively depends on operational reasons because the cost is more or less the same for all options. Creating an end-to-end AWS lakehouse story has to be considered and well covered within selection: an event-driven ingestion step with a dead-letter queue is a common production pattern.

Option A is selected. Option A has the most resources to define, but the least manual work during the run: failed messages are retried automatically and the remaining failures are listed in the dead-letter queue. The queue does not conflict with the out-of-scope rule on orchestration: it only distributes independent messages and does no scheduling, ordering or branching. Download speed is not an issue for this option because each Lambda call downloads only one file: the largest sampled file was 43.6 MB, so even about 0.05 MB/s finishes within the 15-minute timeout. Two points are left open on purpose: a) how many Lambda invocations run concurrently? b) what puts the 8,760 messages on the queue (the seed step)? Both are decided during implementation.

Option B is not selected because it needs more manual work during the run than option A. Job has to be started again by hand on a failed attempt, which is only visible in the job log, means log should be monitored periodically with another process. 

Option C is not selected because it has a dependency on developer's machine call. This is not a desired solution for two reasons; a) someone has to keep the script and run it, b) download speed is not known in advance and might not finish within 15 minutes. 

## Consequences

### Positive
- Billing: Lambda and SQS are charged per use, not per hour it exists. Lambda roughly costs USD 0.75 before free tier. SQS adds about 26,000 requests, which costs well under a cent.
- Network path: Lambda runs outside VPC by default. There's no NAT gateway defined.
- Reversibility: a two-way door. The raw layer does not depend on which service wrote it, so switching to option B or C replaces only the writer. The key layout stays the same and the Glue job does not change. The queue, the dead-letter queue and the function are removed with the stack.

### Negative
- Moving parts: option A has the most resources of the three: a queue, a dead-letter queue, an event source mapping, the function and a seed step. Each one has to be defined, tested and removed by `cdk destroy`.
- Load on the source: SQS scales Lambda out on its own. Without a concurrency cap, hundreds of parallel downloads could reach `data.gharchive.org` at once and be throttled or blocked. The cap is one of the two points left open in the decision.
- Duplicate delivery: SQS delivers each message at least once, so an hour can be downloaded twice. This is harmless because an S3 PUT replaces the whole object ([ADR-0001](0001-ingestion.md)), but it wastes compute and counts towards the receive limit that sends a message to the dead-letter queue.
- Message expiry: SQS keeps a message for 4 days by default. If the backfill is paused for longer, the remaining messages expire and the seed step has to run again. Skipping existing keys makes that safe.

### Follow-ups
- Dependencies: Glue job must be changed if the key structure, i.e. `raw/2025-12-02-15.json.gz`, changes. 
- Lifecycle: `cdk destroy` deletes SQS queue, DLQ and Lambda. The function's log group must be defined in the stack (`logGroup` with `RemovalPolicy.DESTROY`), so that `cdk destroy` removes it.
- Interruption: visibility timeout for SQS must be configured at least six times the Lambda timeout. If not, messages become visible and another Lambda tries to re-download the same hour and received messages increases unnecessarily.
- Permissions: Lambda role should have an IAM policy `s3:PutObject` for `raw/*` prefix, `s3:GetObject` and `s3:ListBucket` to check if data exists, `SqsEventSource` policy for SQS queue.
- Observability: the object count under `raw/` is 8,760 and the dead-letter queue is empty.
- Communication: README must state how backfill process starts and how DLQ could be observed.

