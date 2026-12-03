# ADR-0002: Data source completeness and validation

- Status: Accepted
- Date: 2026-11-17

## Context

The project measures how 15–20 AI agent repositories grew over the last 12 months, using [GH Archive](https://www.gharchive.org/) as the source (see [ADR-0001](0001-ingestion.md)). While sizing the download we found that GH Archive is not a complete record of public GitHub activity for this window.

What we measured ourselves (2026-11-17):

- Comparing the 12:00 UTC hour of 2026-09-15 with the same hour of 2026-10-15:

  | Metric | 2026-09-15 12:00 | 2026-10-15 12:00 |
  | --- | --- | --- |
  | Events | 55,822 | 3,192 (−94%) |
  | `PushEvent` | 36,998 | 0 |
  | `CreateEvent`, `DeleteEvent` | present | 0 |
  | `WatchEvent` (stars) | 1,158 | 225 |
  | Average bytes per event | ~2.0 KB | ~5.9 KB |

  Average event size went up, so payloads did not shrink. Events are missing.
- The break happened in steps on 2026-10-14, between 15:00 and 19:00 UTC. Every hourly file still exists.

What others report but we have not verified:

- An issue on the GH Archive repository ([igrigorik/gharchive.org#326](https://github.com/igrigorik/gharchive.org/issues/326), opened 2026-10-30) attributes the loss to a single-page polling collector that cannot keep up with GitHub's event stream. It describes several earlier stages of loss, starting in 2025. In one of them (2026-02 to 2026-03), non-push events, watch events included, dropped while push events held. The maintainer had not responded as of 2026-11-17.
- GitHub reduced Events API payloads in October 2025 ([changelog](https://github.blog/changelog/2025-08-08-upcoming-changes-to-github-events-api-payloads/)).

What we can and cannot use as ground truth:

- **Stars:** not available. The REST stargazer list returns 404 for a public repository we do not administer (tested on `langchain-ai/langgraph`), and the GraphQL `stargazers` connection returns no edges. GitHub's documentation states that, starting July 2026, stargazer listing is limited to admins and collaborators. Only the current total (`stargazerCount`) is public.
- **Pull requests:** available. `created_at` and `merged_at` are public, and the search API returns a monthly count in one request (for example, 236 PRs opened in `langchain-ai/langgraph` in 2026-09).

Consequence for the question: monthly star counts from GH Archive mix two effects, the growth of each repository and the share of events the collector captured that month. Coverage also appears to differ by event type, so PR coverage is not proof of star coverage.

## Options

### A. Stars from GH Archive, reported as a share within the selected set

Rank repositories by their share of all stars the set received each month. This cancels coverage loss if the collector misses events uniformly across repositories. That assumption cannot be verified.

### B. Pull request activity as the primary metric, validated against the GitHub API

Measure growth as monthly PRs opened and distinct PR authors from GH Archive. Compute a monthly coverage ratio (GH Archive PRs ÷ API PRs) per repository and store it as a data quality table in the lakehouse. Stars from GH Archive are shown as a secondary metric with an explicit caveat.

### C. Both: stars as share-of-set, PR coverage as the measured quality signal

Keep stars as the headline (option A), and use the PR coverage ratio from option B to show how complete the source is each month. State plainly that star coverage itself is not measured.

### D. Shrink the window to a period with better coverage

Unverified; the reported loss starts in 2025, so a "last 12 months" question would no longer fit.

## Decision

Option C has been selected. This option covers original solution, measures the incompleteness issue by computing monthly coverage ratio per repository and defines the limitations.

Stars metric shows the visibility, interaction performance of repositories while PR coverage measures the completeness of the source for each repository. README must state the possible gap in star share statistics and PR coverage ratio is used as a complementary quality metric which is the closest available signal. 

Final graph contains star share metric while supporting graph provides monthly PR coverage.

Contributors are defined as distinct PR authors.

Monthly PR counts are collected through unauthenticated search API once, from a local machine.

Any PR author names ending with `[bot]` in any repository are excluded from contributors.

## Consequences

### Positive

- Permissions: Since no token is used there is no secret to be stored, returned and might be leaked by nature. 
- Billing: No cost for API calling.
- Network: Requests should be called inside local machine due to IP sharing nature of AWS resources. Calls coming from same IP source might get blocked on API side due to IP limitation on unauthenticated requests.

### Negative

- Correctness: Both parameters of PR coverage metric must be evaluated with the same rules. Bots are excluded only from contributor counts; both sides of the coverage ratio include bots. Coverage ratio is defined below:

  `coverage(repository, month): Number of 'opened' PRs in GH Archive / Monthly PR count requested via API call`
- Communication: Star metrics cannot be validated due to missing time frame, instead complementary approach has been introduced that is the completeness of the source for each repository.
- Schema and time: `pull_request.user` and `pull_request.created_at` are missing after October 2025. Fields such as `actor.login` and `created_at` will be used.
- Reversibility: Due to lifecycle policy raw data is deleted after 7 days and changing the method of metric collection is costly because re-downloading 245 GiB 

### Follow-ups

- Dependencies: This ADR creates [ADR-0003](0003-repository-identity.md) in terms of identity fields of repository and its consistency. The selected fields must be present throughout the entire 12-month window.
- Lifecycle (done, see [ADR-0007](0007-source-coverage-table.md)): Coverage rate should be stored in a separate table such as `source_coverage` table and should not be deleted after 7 days of expiration period. To do so, data retrieved from API calls must be stored outside `raw/` folder such as `reference/github-api/` in order to exclude from lifecycle policy which applies to `raw/` folder only
- Interruption: There should be more than 6 seconds of delay before next request and if any request hits limitation (10 req/min) error (403/429) response details must be examined, which are the headers such as `Retry-After` or `X-RateLimit-Reset`. In order to ensure the reprocess method safe, each response for every 'repository,month' tuple could be written to a separate file and records that matches the existing one on the file could be ignored in the case of reprocess.
- Observability: row count per hour and variety of data. If rows or distribution in data type are not large enough, method does not produce quality result. Data quality rule could be applied to `PushEvent` type whether it is zero or non-zero. (Records dated after 14 October 2026 are known in advance that are null or zero)
