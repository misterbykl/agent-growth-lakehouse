-- Access control with Lake Formation (issues #21 and #12, ADR-0008).
--
-- The same statements are run three times: by the unrestricted user in workgroup
-- `agent-growth-lakehouse`, by the organisation role in `agent-growth-lakehouse-organisation`
-- and by the no-user-name role in `agent-growth-lakehouse-no-user-name`. For the two roles:
--
--   aws-vault exec <profile of the role> -- scripts/athena_query.sh <workgroup> "<statement>"
--
-- No statement returns a user name: `actor_login` is only counted.

-- 1. Rows per repository owner. Shows the row filter.
--    Expected: every owner for the unrestricted user and the no-user-name role; only the
--    vendor-owned owners of reference/repos.csv for the organisation role.
--    Measured on 2026-12-04: organisation role 7 owners and 220,648 events; no-user-name role
--    30 owners and 1,070,491 events, the row count of the table.
SELECT repo_owner, count(*) AS events
FROM agent_growth_lakehouse.events
GROUP BY repo_owner
ORDER BY repo_owner;

-- 2. The same with the user name column. Shows the column filter.
--    Expected: a result for the unrestricted user and the organisation role; an error for the
--    no-user-name role, for which the column does not exist.
--    Measured on 2026-12-04: 7 rows for the organisation role; COLUMN_NOT_FOUND for the
--    no-user-name role.
SELECT repo_owner, count(*) AS events, count(DISTINCT actor_login) AS user_names
FROM agent_growth_lakehouse.events
GROUP BY repo_owner
ORDER BY repo_owner;

-- 3. Findings, not part of the demonstration: what a restricted role gets from a view over the
--    filtered table, and from an Iceberg metadata table. Neither role has a grant on the view.
--    Measured on 2026-12-04 with the organisation role: the view fails with PERMISSION_DENIED on
--    s3:ListBucket (the `repos` table under it is read with IAM, and the role has no S3
--    permission there); the metadata table fails with TABLE_NOT_FOUND.
SELECT count(*) FROM agent_growth_lakehouse.star_share;
SELECT count(*) FROM agent_growth_lakehouse."events$snapshots";
