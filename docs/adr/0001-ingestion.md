# ADR-0001: Ingestion design for GH Archive

- Status: Accepted
- Date: 2026-11-16

## Context

The project answers one question: how did 15–20 selected AI agent repositories grow over the last 12 months (monthly new stars and contributors)? The source is [GH Archive](https://www.gharchive.org/), which publishes one gzip-compressed, newline-delimited JSON file per hour at `https://data.gharchive.org/YYYY-MM-DD-H.json.gz`. Each line is one public GitHub event.

Before this decision we expected hourly files of 70–100+ MB (figures from secondary sources), which would put 12 months at roughly 0.6–1 TB compressed. We measured instead, using HTTP `HEAD` requests (`Content-Length`) for every hour of two days:

| Day | Hours | Total (compressed) | Min / max per hour | Avg per hour |
| --- | --- | --- | --- | --- |
| 2026-11-01 (Sunday) | 24 | 134.9 MiB | 1.8 / 8.8 MiB | 5.6 MiB |
| 2026-11-03 (Tuesday) | 24 | 97.1 MiB | 3.2 / 5.5 MiB | 4.0 MiB |

These two days turned out to be unrepresentative. A second measurement on 2026-11-17 sampled the 15th of every month in the window (24 hours each):

| Period | Compressed size per day |
| --- | --- |
| 2025-11 to 2026-04 | 755–917 MiB |
| 2026-05 to 2026-08 | 471–580 MiB |
| 2026-09-15 | 987 MiB |
| 2026-10-15 | 124 MiB |

The average of the twelve sampled days is about 690 MiB per day, so 12 months is about **245 GiB compressed**. The sharp drop after 2026-10-14 is a loss of events at the source, not smaller files; see [ADR-0002](0002-data-source-and-validation.md).

The selected repositories are a tiny fraction of all events. The repository list is not final yet, and repositories may be renamed or moved during the year, so matching must use `repo.id`, not the name (see [ADR-0003](0003-repository-identity.md)).

Constraints:

- Monthly AWS budget alarm of USD 10.
- Everything must be removable with `cdk destroy`.
- The project should demonstrate a realistic raw → processed lakehouse flow.

## Options

### A. Land all raw data in S3, filter in Glue

Download every hourly file for 12 months into the raw layer unchanged; the Glue job filters by `repo.id` while writing the Iceberg table.

- Raw layer is a faithful, replayable copy of the source; changing the repository list only means re-running Glue, not re-downloading.
- Matches the classic lakehouse pattern (immutable raw zone, transformations downstream).
- About 245 GiB in S3 Standard: roughly USD 5.6 per month in storage. Glue cost depends on job runtime (DPU-hours), not on bytes stored.
- About 8,760 objects to download; where the download runs (laptop vs. inside AWS) affects time and upload bandwidth.

### B. Filter while downloading, land only selected repositories

The download step streams each hourly file, keeps only events whose `repo.id` is in the list, and writes the filtered result to S3.

- Smallest S3 footprint (likely a few MiB to a few hundred MiB in total).
- The raw layer is no longer raw: it already contains business logic (the repository list).
- Adding or replacing a repository means re-downloading all 12 months.
- Glue has little to do, which weakens the "Glue loads raw data" part of the demonstration.

### C. Hybrid: one week of full raw data, 12 months filtered

Keep one full week unfiltered for exploration and for demonstrating the raw → Glue path; land the rest of the year filtered as in B.

- Shows both patterns, at the cost of two code paths and two layouts in the raw layer.
- Still requires re-downloading if the repository list changes.

## Decision

* Option A has been selected. It follows the classic lakehouse pattern. The cost of storing about 245 GiB in S3 Standard - roughly $5.6 per month - is half of the monthly budget so data lifecycle is decided as 7 days. The process of downloading every hourly file for 12 months into the raw-data layer will remain unchanged during lifecycle period. Therefore, the Glue job will need to run when the selected repository list changes in 7 days of time. Downloads will run within AWS because uploading the files could take time due to limited upload bandwidth. The specific service will be decided in the next step.
* Option B has been discarded since the raw layer is no longer raw, which is outside the scope of the project, lakehouse PoC. Plus, adding and replacing a repository means re-downloading the whole data which adds operational overhead.

### Update

Since the complete data set size has been estimated as 245 GiB, data will stay on S3 Standard storage and will be automatically deleted when lifecycle (7 days) expires

## Consequences

- Replayability: changing the repository list not only re-runs Glue, but also re-downloads complete set if its lifecycle expires
- Volume: ~8,760 objects, ~245 GiB; the Glue job reads all of it on every full run.
- New CDK resource: an in-AWS download step (service decided in the next step).
- Network cost trap: running the downloader inside a VPC needs a NAT Gateway
  (~USD 30+/month for being operational, ~11 USD/245GiB), which breaks the budget; it must run outside a VPC.
- Teardown: a non-empty S3 bucket survives `cdk destroy` unless the bucket uses
  RemovalPolicy.DESTROY and auto_delete_objects=True.
    * Using Destroy parameters is intentional since it deletes the raw data for good. The removal policy must be set to DESTROY explicitly; the default is RETAIN. This has been tested in two rounds during deployment test on 2026-11-19: first round test for `cdk destroy` did not destroy the bucket and the data, although it reported success, while second did delete the bucket. However, a log group for auto-delete Lambda function remained. This will be carried out with full cleanup. See [Full cleanup](../../infra/README.md#full-cleanup) for details.

- Querying the raw layer directly in Athena scans ~245 GiB (~USD 1.25 per query);
  analysis queries go to the Iceberg table instead.
- Having Glue located outside VPC, which is the default behaviour, brings no additional cost. If VPC is mandatory by design, then using S3 Gateway Endpoint should be considered. This is not mentioned as a constraint to the project but should be discussed in advance.
- When the download stops halfway, next run will check if the data is already downloaded in S3.
- If the same hour is downloaded twice, latest data is overwritten and there will be no additional cost. Reason: PUT operation in S3 is atomic and records are not duplicated
- Re-downloading after expiry costs another week of storage (~USD 1.3) plus PUT requests (~USD 0.04).
- Lifecycle must be performed only for raw data layer rather than the bucket
- Prices are for eu-central-1 as of 2026-11



