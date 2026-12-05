# Project brief

This brief states what the project is for and when it counts as done. Individual decisions are in [`docs/adr/`](adr/); when an ADR changed the scope, the brief was updated to match. The project was finished on 2026-12-05, and the last section says how each condition turned out.

## What this is

A small, end-to-end lakehouse on AWS, built as a portfolio and learning project. Anyone can deploy it to their own account with one command and remove it with another.

This is not a production system, and nothing in it was run in production. The repository makes no claim beyond what it demonstrates.

## Question

The project answers one question: how did 32 selected AI agent repositories grow over the last 12 months? It uses three metrics. **The first two compare repositories; the third says how far the source can be relied on.**

- Star share: a repository's share of all stars the set received in a month. It stands for visibility.
- Contributors: the number of distinct pull request authors in a month. It stands for activity.
- Source coverage: the share of opened pull requests that GH Archive holds, per repository and month. It says how complete the source is ([ADR-0002](adr/0002-data-source-and-validation.md)).

  Coverage also appears to differ by event type, so pull request coverage is not proof of star coverage. Star coverage cannot be measured: GitHub lists stargazers with dates only for a repository's collaborators.

  After the project was finished, the loss turned out to be a reported problem of the source ([issue 326](https://github.com/igrigorik/gharchive.org/issues/326) in GH Archive's tracker), which also reports lost star events. The README says what is reported and what was measured here.

## Scope

1. **Ingestion:** hourly [GH Archive](https://www.gharchive.org/) files for the last 12 months land in the S3 raw layer ([ADR-0001](adr/0001-ingestion.md)).
2. **Storage:** S3 raw and processed layers; the processed layer is an Apache Iceberg table.
3. **Loading:** a Glue job reads raw data, filters the selected repositories by `repo.id` and writes to Iceberg.
4. **Model:** one fact table (events) and two dimensions (repository, date), plus a separate data quality table for source coverage ([ADR-0002](adr/0002-data-source-and-validation.md)).
5. **Access control:** Lake Formation with two roles. One sees only rows for selected organisations; the other cannot see the user name column. The same Athena query is run with both roles.
6. **Analysis:** a monthly ranking query and its charts.

Stretch goals, if the core is done: Iceberg time travel queries, and incremental loading with `MERGE`.

## Repositories

32 AI agent frameworks and products, matched by `repo.id` rather than by name. The list is [`reference/repos.csv`](../reference/repos.csv), frozen on 2026-11-24: 31 repositories form the main cohort and one, `openclaw/openclaw`, is a case study that is kept out of the shares ([ADR-0003](adr/0003-repository-identity.md)).

## Constraints

- **Cost:** everything stays within a USD 10 monthly budget alarm (alerts at 50%, 80% and 100%).
- **Teardown:** `cdk destroy` removes every resource the project created.
- **Infrastructure as code:** all of it in AWS CDK (Python).

## Out of scope

Streaming data, orchestration (Airflow, Step Functions), dbt, dashboards, CI/CD and machine learning. The "advanced" part of the project is covered by Iceberg features instead.

## Done when

The conditions, and how each turned out.

| Condition | Outcome |
| --- | --- |
| `cdk deploy` works on a clean account. | Partly. The stack was deployed many times, but to an account that was already in use, not to a clean one. |
| The README shows the two roles getting different results for the same query. | Met ([ADR-0008](adr/0008-lake-formation-permission-model.md)). |
| The README shows the growth chart and the source coverage chart. | Met, with three more charts. |
| An architecture diagram and a "why these decisions" section are written. | Met. |
| After `cdk destroy`, no project resources remain in the account. | Almost. One log group is created during the destroy itself and was deleted by hand; the bootstrap stack `CDKToolkit` stays. The first `cdk destroy` failed and the second finished ([Full cleanup](../infra/README.md#full-cleanup)). |

Both stretch goals were reached: a time travel query, and loading with `MERGE`. What was not done or not measured is listed in the README under "Limits and future work".
