# ADR-0003: Repository identity

- Status: Accepted
- Date: 2026-11-24

## Context

The pipeline has to decide, for every GH Archive event, whether it belongs to one of the tracked repositories. The tracked set is [`reference/repos.csv`](../../reference/repos.csv); its selection criteria are in [`reference/README.md`](../../reference/README.md). Every event carries the repository as `repo.id` (GitHub's numeric ID) and `repo.name` (`owner/name`).

What we measured ourselves:

- **Names change often in this category.** Of the 40 candidates checked against the GitHub API (2026-11-19 and 2026-11-24), 6 now have a different name than the one we started with:

  | Name we checked | Current name |
  | --- | --- |
  | `All-Hands-AI/OpenHands` | `OpenHands/OpenHands` |
  | `geekan/MetaGPT` | `FoundationAgents/MetaGPT` |
  | `OpenInterpreter/open-interpreter` | `openinterpreter/openinterpreter` |
  | `block/goose` | `aaif-goose/goose` (moved to another organization) |
  | `strands-agents/sdk-python` | `strands-agents/harness-sdk` |
  | `sst/opencode` | `anomalyco/opencode` |

  GitHub redirects old names, so API calls with an old name still work. That hides the problem rather than solving it.
- **GH Archive stores the name at the time of the event, and at least two renames happened inside the window.** In the hour 2025-12-02 15:00 UTC, 18 of the 32 tracked repositories had events:
  - IDs `846698999` and `975734319` appeared as `block/goose` (11 events) and `sst/opencode` (8 events).
  - In the hour 2026-11-02 15:00 UTC, all events of tracked repositories carried the current name.
- **`repo.id` is stable across a rename and a transfer between organizations.** The same ID appears under both names, and the goose move crossed organizations.
- **Almost every event has an ID.** In the 2025-12-02 15:00 hour, 4 of 151,462 events had an empty `repo` object, all of them `ForkEvent`. The project's metrics use neither forks nor those events.

What we know but have not tested:

- GitHub assigns a new ID when a repository is deleted and a new one is created under the same name. None of the 32 tracked repositories is known to have done this.

## Options

### A. Match on the current name

Filter events where `repo.name` equals `full_name` from `repos.csv`.

- Simplest filter, and the name is human-readable in queries.
- Silently drops every event recorded under an earlier name. For goose and opencode this is the part of the window before the rename. The loss looks like low activity, not like an error, so no check would notice it.

### B. Match on the name, with a list of earlier names

Keep an alias list per repository and match on any of its names.

- Keeps names in the filter, and fixes the known renames.
- GitHub does not expose rename history. Earlier names can only be found by noticing redirects for names we already know, or by scanning GH Archive by ID, which already requires option C.
- Correct only as long as the alias list is complete, and a missing alias fails silently in the same way as option A.

### C. Match on `repo.id`; use the name only for display

Filter events where `repo.id` is in `repos.csv`, and take the display name from `full_name` in that file, not from the event.

- Survives renames and transfers without upkeep, as measured above.
- The display name is the same for the whole window, so a chart does not split one repository into two series.
- Queries and charts need a join to the repository dimension to show a name. A bare ID is not readable.
- A repository that is deleted and recreated gets a new ID and would look like a different repository. That is arguably correct, but it would need a second ID in the list.

## Decision

Option C is selected because `repo.id` stayed stable across both renames and the transfer we measured. It also keeps the display name the same for the whole window. Showing a name requires a join to the repository dimension, which holds `full_name`. By selecting option C, a repository that is deleted and recreated gets a new ID and would look like a different repository. This needs a solution by adding a second ID in the list. We will handle it if a check that every ID still returns `200 OK` from `GET /repositories/{id}` fails.

Option A is dismissed because matching on the current name silently drops events recorded under an earlier name, and the loss looks like low activity. Option B is dismissed because an alias list can never be exhaustive, and an incomplete alias leads to the silent loss of events, as seen in A. Besides, GitHub does not disclose `full_name` history and the only way to find earlier names is to scan GH Archive by `repo.id`, which is option C itself.

## Consequences

### Positive
- Maintenance: the filter survives renames and transfers between organizations without an alias list, as measured for goose and opencode.
- Display: each repository keeps one display name for the whole window, so a chart never splits one repository into two series.
- Dependencies: the condition for [ADR-0002](0002-data-source-and-validation.md) was met for two sample hours.

### Negative
- Reversibility: switching from `repo.id` to name matching is a two-way door, because the Iceberg table also keeps `repo.name`. The repository list is close to a one-way door: the Glue job keeps only events of listed IDs, and raw data expires after 7 days ([ADR-0001](0001-ingestion.md)), so adding a repository later means re-downloading the window (about USD 1.3).
- Communication: charts label every month with today's name, so December 2025 shows `aaif-goose/goose` although the repository was `block/goose` then.
- Correctness: a repository that is deleted and recreated gets a new ID and would look like a different repository.

### Follow-ups
- Observability: track monthly event counts per repository. A series that suddenly drops to zero points to a deleted and recreated repository or to a filter bug.
- Communication: the README states that charts use each repository's name as of 2026-11-24, which may differ from its name at the time of an event.
- Dependencies: a data quality check in the Glue job verifies that `repo.id` is present in every `WatchEvent` and `PullRequestEvent` of the window, the condition set by [ADR-0002](0002-data-source-and-validation.md). Other event types are not used; 4 of 151,462 events in one sampled hour were `ForkEvent`s without a repository. Measured on 2026-12-01: the whole window was loaded with the check and no run failed, so the condition holds for all 8,760 hours ([ADR-0006](0006-loading-job.md)).
- Dependencies: the API coverage script searches with `repo:owner/name`, which does not accept an ID. It reads the name from `full_name` in `repos.csv`.
- Correctness: before the backfill and before the coverage script, check that every ID in `repos.csv` still returns `200 OK` from `GET /repositories/{id}` and that its name matches `full_name`.
