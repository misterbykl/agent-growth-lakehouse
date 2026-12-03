-- Model and analysis queries (issue #11).
--
-- One fact table, `events`, and two dimensions: `repos` (one row per tracked repository, read
-- from reference/repos.csv) and `months` (one row per month of the window). Run each statement
-- separately in Athena, workgroup `agent-growth-lakehouse`, from top to bottom: statements 2
-- and 3 create the views `months` and `star_share`, which later statements read.
--
-- Pull request figures from GH Archive are incomplete: see sql/source_coverage.sql and ADR-0007.

-- 1. The repository dimension is readable and complete. Expected: 32 repositories, 31 of them
--    in the main cohort, and no event of a repository that the dimension does not know.
SELECT
    (SELECT count(*) FROM agent_growth_lakehouse.repos) AS repositories,
    (SELECT count(*) FROM agent_growth_lakehouse.repos WHERE cohort = 'main') AS main_cohort,
    (SELECT count(DISTINCT repo_id) FROM agent_growth_lakehouse.repos) AS distinct_ids,
    (
        SELECT count(DISTINCT e.repo_id)
        FROM agent_growth_lakehouse.events e
        WHERE NOT EXISTS (SELECT 1 FROM agent_growth_lakehouse.repos r WHERE r.repo_id = e.repo_id)
    ) AS unknown_repositories;

-- 2. The date dimension: one row per month of the window, 2025-11 to 2026-10.
CREATE OR REPLACE VIEW agent_growth_lakehouse.months AS
    SELECT CAST("month" AS DATE) AS "month"
    FROM UNNEST(
        sequence(
            DATE '2025-11-01',
            DATE '2026-10-01',
            INTERVAL '1' MONTH
        )
    ) AS t("month");

-- 3. Star share per month within the main cohort: the stars a repository received in a month,
--    divided by the stars all 31 repositories of the cohort received in that month. A share
--    cancels the collector's loss if the loss is the same for every repository; that is an
--    assumption, not a measurement (ADR-0002, ADR-0007).
--    Expected: 372 rows (31 repositories, 12 months), and the shares of a month add up to 1.
--    Measured on 2026-12-03: 372 rows, every month adds up to 1. Two rows have no star at all:
--    SWE-agent/SWE-agent in 2026-07 and agno-agi/agno in 2026-08, the two months in which GH
--    Archive holds 0.6% of the pull requests (ADR-0007). They are kept as zero, not dropped.
CREATE OR REPLACE VIEW agent_growth_lakehouse.star_share AS WITH monthly_stars AS (
    SELECT
        repo_id,
        CAST(date_trunc('month', created_at) AS date) AS "month",
        count(*) AS stars
    FROM agent_growth_lakehouse.events
    WHERE event_type = 'WatchEvent'
    GROUP BY repo_id, CAST(date_trunc('month', created_at) AS date)
)
SELECT r.full_name, m."month", COALESCE(s.stars, 0) AS stars, COALESCE(s.stars, 0) / NULLIF(CAST((SUM(COALESCE(s.stars, 0)) OVER (PARTITION BY m."month")) AS double), 0) as star_share
FROM agent_growth_lakehouse.repos AS r
CROSS JOIN agent_growth_lakehouse.months AS m
LEFT JOIN monthly_stars AS s ON r.repo_id = s.repo_id AND s."month" = m."month"
WHERE r.cohort = 'main';

-- 4. Contributors per repository and month: distinct authors of opened pull requests, without
--    bots (ADR-0002). `coverage` is the share of the repository's pull requests that GH Archive
--    holds for that month, bots included; a low value means the contributor count is a lower
--    bound. Expected: 384 rows (32 repositories, 12 months).
--    Measured on 2026-12-03: 384 rows, 28,270 pull requests by people (GH Archive holds 30,085
--    with bots), and 48 repository-months without any contributor.
WITH authors AS (
    SELECT
        repo_id,
        CAST(date_trunc('month', created_at) AS date) AS "month",
        count(DISTINCT actor_key) AS contributors,
        count(*) AS pull_requests
    FROM agent_growth_lakehouse.events
    WHERE event_type = 'PullRequestEvent'
        AND action = 'opened'
        AND NOT is_bot
    GROUP BY repo_id, CAST(date_trunc('month', created_at) AS date)
)
SELECT
    r.full_name,
    m."month",
    COALESCE(a.contributors, 0) AS contributors,
    COALESCE(a.pull_requests, 0) AS pull_requests,
    c.coverage
FROM agent_growth_lakehouse.repos AS r
CROSS JOIN agent_growth_lakehouse.months AS m
LEFT JOIN authors AS a ON a.repo_id = r.repo_id AND a."month" = m."month"
LEFT JOIN agent_growth_lakehouse.source_coverage AS c ON c.repo_id = r.repo_id AND c."month" = m."month"
ORDER BY r.full_name, m."month";

-- 5. Star share per month by category and by who maintains the project, main cohort.
--    Expected: one row per month and combination of `category` and `vendor_owned`; the shares
--    of a month add up to 1.
--    Measured on 2026-12-03: 60 rows, five combinations (no general agent is vendor owned).
--    The cohort's stars fall from 14,559 in 2025-11 to 488 in 2026-07 and 416 in 2026-08: the
--    shares of those months rest on few events.
WITH monthly_stars AS (
    SELECT
        repo_id,
        CAST(date_trunc('month', created_at) AS date) AS "month",
        count(*) AS stars
    FROM agent_growth_lakehouse.events
    WHERE event_type = 'WatchEvent'
    GROUP BY repo_id, CAST(date_trunc('month', created_at) AS date)
)
SELECT
    m."month",
    r.category,
    r.vendor_owned,
    count(DISTINCT r.repo_id) AS repositories,
    COALESCE(sum(s.stars), 0) AS stars,
    COALESCE(sum(s.stars), 0) / NULLIF(CAST(sum(sum(s.stars)) OVER (PARTITION BY m."month") AS double), 0) AS star_share
FROM agent_growth_lakehouse.repos AS r
CROSS JOIN agent_growth_lakehouse.months AS m
LEFT JOIN monthly_stars AS s ON s.repo_id = r.repo_id AND s."month" = m."month"
WHERE r.cohort = 'main'
GROUP BY m."month", r.category, r.vendor_owned
ORDER BY m."month", star_share DESC;

-- 6. The case study, on its own: OpenClaw's stars, opened pull requests and contributors per
--    month, as counts and not as shares. The counts are what GH Archive holds; `coverage` says
--    how much of the pull requests that is. `pull_requests` includes bots, as the coverage
--    does; `contributors` does not. Expected: 12 rows.
--    Measured on 2026-12-03: 12 rows; 43,008 stars in 2026-01, more than the 33,167 of the
--    whole main cohort in that month.
SELECT
    m."month",
    count_if(e.event_type = 'WatchEvent') AS stars,
    count_if(e.event_type = 'PullRequestEvent' AND e.action = 'opened') AS pull_requests,
    count(DISTINCT CASE
        WHEN e.event_type = 'PullRequestEvent' AND e.action = 'opened' AND NOT e.is_bot THEN e.actor_key
    END) AS contributors,
    arbitrary(c.coverage) AS coverage
FROM agent_growth_lakehouse.repos AS r
CROSS JOIN agent_growth_lakehouse.months AS m
LEFT JOIN agent_growth_lakehouse.events AS e
    ON e.repo_id = r.repo_id AND CAST(date_trunc('month', e.created_at) AS date) = m."month"
LEFT JOIN agent_growth_lakehouse.source_coverage AS c ON c.repo_id = r.repo_id AND c."month" = m."month"
WHERE r.cohort = 'case_study'
GROUP BY m."month"
ORDER BY m."month";

-- 7. Monthly ranking within the main cohort, by star share.
--    `position` 1 is the largest share; repositories with the same share have the same
--    position. `position_change` compares with the month before: positive means the repository
--    moved up, negative that it fell, and it is empty in the first month.
--    Expected: 372 rows. Measured on 2026-12-03: 372 rows; the 31 rows of 2025-11 have no change.
WITH star_share_position_by_month AS (
	SELECT "month",
		full_name,
		star_share,
		RANK() OVER (
			PARTITION BY "month"
			ORDER BY star_share DESC
		) AS "position"
	FROM agent_growth_lakehouse.star_share
)
SELECT "month", full_name, star_share, "position",
	LAG("position") OVER(
		PARTITION BY full_name
		ORDER BY "month"
	) - "position" AS position_change
FROM star_share_position_by_month
ORDER BY "month", "position";

