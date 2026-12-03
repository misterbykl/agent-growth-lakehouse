-- Source coverage (issue #10, ADR-0002): how many of the pull requests that the GitHub API counts
-- for a repository and month GH Archive recorded as opened.
--
--   coverage = pull requests opened in GH Archive / pull requests counted by the API
--
-- Bots are counted on both sides. Run each statement separately in Athena, workgroup
-- `agent-growth-lakehouse`. Statement 2 writes to `source_coverage`; the others only read.

-- 1. The API counts are readable. Expected: 384 rows, 32 repositories, 12 months, 265,706 pull
--    requests (fetched on 2026-12-02).
SELECT
  count(*) AS "rows",
  count(DISTINCT repo_id) AS repositories,
  count(DISTINCT month) AS months,
  sum(pull_requests) AS pull_requests
FROM agent_growth_lakehouse.github_pr_counts;

-- 2. Fill the table. Safe to run again: a row is identified by repository and month.
MERGE INTO agent_growth_lakehouse.source_coverage s USING (
	WITH count_of_pr_events_and_opened_actions AS (
		SELECT COUNT(1) AS archive_pull_requests,
			repo_id,
			date_format(created_at, '%Y-%m') AS "month"
		FROM agent_growth_lakehouse.events
		WHERE event_type = 'PullRequestEvent'
			AND action = 'opened'
		GROUP BY date_format(created_at, '%Y-%m'),
			repo_id
	)
	SELECT pr.repo_id,
		CAST(pr."month" || '-01' AS date) AS "month",
		COALESCE(c.archive_pull_requests, 0) as archive_pull_requests,
		pr.pull_requests as api_pull_requests,
		COALESCE(CAST(c.archive_pull_requests AS double), 0) / NULLIF(pr.pull_requests, 0) AS coverage
	FROM agent_growth_lakehouse.github_pr_counts as pr
		LEFT JOIN count_of_pr_events_and_opened_actions AS c ON pr.repo_id = c.repo_id
		AND pr."month" = c."month"
) a ON (
	s.repo_id = a.repo_id
	AND s."month" = a."month"
)
WHEN MATCHED THEN
    UPDATE SET
        archive_pull_requests = a.archive_pull_requests,
        api_pull_requests = a.api_pull_requests,
        coverage = a.coverage
WHEN NOT MATCHED THEN
    INSERT (repo_id, "month", archive_pull_requests, api_pull_requests, coverage)
    VALUES (a.repo_id, a."month", a.archive_pull_requests, a.api_pull_requests, a.coverage);


-- 3. Every repository and month has exactly one row. Expected: 384 rows, 32 repositories,
--    12 months, and the same API total as statement 1.
--    Measured on 2026-12-02: 384 rows, 265,706 pull requests in the API, 30,085 in GH Archive.
--    A second run of statement 2 left all five numbers unchanged.
SELECT
  count(*) AS "rows",
  count(DISTINCT repo_id) AS repositories,
  count(DISTINCT month) AS months,
  sum(api_pull_requests) AS api_pull_requests,
  sum(archive_pull_requests) AS archive_pull_requests
FROM agent_growth_lakehouse.source_coverage;

-- 4. Coverage per month over all repositories.
--    Measured on 2026-12-02: never above 0.374 (2025-12), 0.006 in 2026-07 and 2026-08.
SELECT
  month,
  sum(archive_pull_requests) AS archive_pull_requests,
  sum(api_pull_requests) AS api_pull_requests,
  round(CAST(sum(archive_pull_requests) AS double) / sum(api_pull_requests), 3) AS coverage
FROM agent_growth_lakehouse.source_coverage
GROUP BY month
ORDER BY month;

-- 5. Coverage per repository over the whole window, lowest first. Shows whether the loss is
--    spread over every repository or carried by a few large ones.
--    Measured on 2026-12-02: every repository is low, from 0.077 to 0.265, so the loss is in
--    the source as a whole. One repository holds 124,873 of the 265,706 API pull requests
--    (47%), so the monthly figures of statement 4 follow it closely.
SELECT
  p.full_name,
  sum(s.archive_pull_requests) AS archive_pull_requests,
  sum(s.api_pull_requests) AS api_pull_requests,
  round(CAST(sum(s.archive_pull_requests) AS double) / NULLIF(sum(s.api_pull_requests), 0), 3) AS coverage
FROM agent_growth_lakehouse.source_coverage s
JOIN (
  SELECT DISTINCT repo_id, full_name
  FROM agent_growth_lakehouse.github_pr_counts
) p ON p.repo_id = s.repo_id
GROUP BY p.full_name
ORDER BY coverage;
