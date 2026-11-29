-- Data quality checks on the events table (issue #9).
--
-- Run each statement separately in Athena, workgroup `agent-growth-lakehouse`. The table is
-- small, so every query stays at Athena's 10 MB minimum (about USD 0.00005).
--
-- Each check states what it expects. The expected numbers for the sample day 2025-12-02 were
-- counted from the raw JSON files for ADR-0005, with a different engine and different code, so
-- a match means the loading job filtered, joined and deduplicated correctly.

-- 1. Totals. Sample day: 3,005 events, 872 actors, 32 or fewer repositories.
--    Full window, loaded 2026-11-29: 1,070,491 events, 270,102 actors, 32 repositories.
SELECT
  count(*) AS events,
  count(DISTINCT actor_key) AS actors,
  count(DISTINCT repo_id) AS repositories
FROM agent_growth_lakehouse.events;

-- 2. No event is loaded twice. An event is identified by its ID and its time: GH Archive reuses
--    IDs for different events, about two months apart (ADR-0006). Expected: no rows.
SELECT event_id, created_at, count(*) AS copies
FROM agent_growth_lakehouse.events
GROUP BY event_id, created_at
HAVING count(*) > 1;

-- 3. Event type mix. Sample day: 435 WatchEvent; 274 PullRequestEvent, 80 of them opened.
--    PushEvent is zero after 2026-10-14 (collector loss, ADR-0002): expected, not an error.
SELECT
  event_type,
  count(*) AS events,
  count_if(action = 'opened') AS opened
FROM agent_growth_lakehouse.events
GROUP BY event_type
ORDER BY events DESC;

-- 4. Hours that have events. Expected: total_events equal to check 1, and about one hour for
--    every loaded file. Sample day: 24 hours, 3,005 events. Full window: 8,757 of 8,760 hours.
--    An hour without events is a gap only if its raw file holds tracked events: the three
--    missing hours were checked in the raw files and hold none (ADR-0006).
--    If hours are missing, run the inner query on its own to see which.
SELECT
  sum(hourly.events) AS total_events,
  count(*) AS hours_with_events
FROM (
  SELECT count(*) AS events, date_trunc('hour', created_at) AS "hour"
  FROM agent_growth_lakehouse.events
  GROUP BY date_trunc('hour', created_at)
) hourly;

-- 5. Every repository ID in the table is a tracked one, and each has one current owner.
--    Expected: no rows.
SELECT repo_id, count(DISTINCT repo_owner) AS owners
FROM agent_growth_lakehouse.events
GROUP BY repo_id
HAVING count(DISTINCT repo_owner) <> 1;

-- 6. Pseudonymisation. Expected: every actor_key is 64 hex characters, and one login never
--    maps to two keys within a day (a user keeps one key; a renamed login is the exception).
SELECT
  count_if(NOT regexp_like(actor_key, '^[0-9a-f]{64}$')) AS malformed_keys,
  count(DISTINCT actor_login) AS logins,
  count(DISTINCT actor_key) AS keys
FROM agent_growth_lakehouse.events;

-- 7. Bots. Expected: is_bot is true exactly for logins that end in [bot]; no rows.
SELECT actor_login, is_bot
FROM agent_growth_lakehouse.events
WHERE is_bot <> (actor_login LIKE '%[bot]')
LIMIT 10;

-- 8. Monthly events per repository (observability). A repository whose series drops to zero
--    in a month where it had events before is flagged for a look: renamed, archived or lost.
SELECT
  repo_owner,
  arbitrary(repo_name) AS repo_name,
  date_trunc('month', created_at) AS month,
  count(*) AS events,
  count_if(event_type = 'WatchEvent') AS stars
FROM agent_growth_lakehouse.events
GROUP BY repo_owner, repo_id, date_trunc('month', created_at)
ORDER BY repo_owner, repo_name, month;
