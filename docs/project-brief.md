# Project brief

A living document: it states what this project is for and when it counts as done. Individual decisions live in [`docs/adr/`](adr/); when an ADR changes the scope, this brief is updated to match.

## What this is

A small, end-to-end lakehouse on AWS, built as a portfolio and learning project. Anyone can deploy it to their own account with one command and remove it with another.

This is not a production system. Iceberg and the star schema were not used in production; the repository makes no claim beyond what it demonstrates.

## Question

The project answers one question: how did 32 selected AI agent repositories grow over the last 12 months? Using stars as share-of-set and PR coverage as the measured quality signal. **The first two metrics compare repositories while third one demonstrates reliability**.

- Star share: Stars metric shows the visibility by their share of all stars the set received each month.
- Contributors: Number of contributors shows the activity of repository by using the distinct PR authors.
- Source coverage: Shows how complete the source is each month per repository. In other words, what proportion of PRs GH Archive captures each month, see [ADR-0002](adr/0002-data-source-and-validation.md)

  Coverage also appears to differ by event type, so PR coverage is not proof of star coverage. Besides, stargazer listing is limited to admins and collaborators so star coverage cannot be measured. 

## Audience

Recruiters and technical interviewers who want to see how a data engineer reasons about sources, cost and trade-offs, not only which services were used.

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

- `cdk deploy` works on a clean account.
- The README shows the two roles getting different results for the same query.
- The README shows the growth chart and the source coverage chart.
- An architecture diagram and a "why these decisions" section are written.
- After `cdk destroy`, no project resources remain in the account.
