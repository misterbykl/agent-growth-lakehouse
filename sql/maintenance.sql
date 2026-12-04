-- Maintenance of the events table (issue #9): compaction, time travel and snapshot expiry.
--
-- Run each statement separately in Athena, workgroup `agent-growth-lakehouse`. OPTIMIZE, ALTER
-- TABLE and VACUUM change the table; the other statements only read it. The numbers in the
-- comments were measured on 2026-12-01, after the backfill (ADR-0006).

-- 1. Data files of the current snapshot. Before compaction: 60 files, 27,722,697 bytes, the
--    smallest 3,103 bytes. After: 48 files, 27,837,150 bytes, the smallest 19,068 bytes.
SELECT
  count(*) AS files,
  sum(record_count) AS "rows",
  sum(file_size_in_bytes) AS bytes,
  min(file_size_in_bytes) AS smallest,
  max(file_size_in_bytes) AS largest
FROM "agent_growth_lakehouse"."events$files";

-- 2. Files per partition. Before compaction 12 of the 48 partitions had two files: the four of
--    December 2025, which was loaded in two runs, and eight that received the rows recovered by
--    the event identity fix. After: one file in every partition.
SELECT partition, record_count, file_count, total_size
FROM "agent_growth_lakehouse"."events$partitions"
ORDER BY file_count DESC;

-- 3. Snapshots. Every load is an `append`, also a load that adds nothing. Compaction is a
--    `replace`: the same rows in other files.
SELECT
  committed_at,
  operation,
  summary['added-data-files'] AS added_files,
  summary['added-records'] AS added_records
FROM "agent_growth_lakehouse"."events$snapshots"
ORDER BY committed_at;

-- 4. Compaction. Rewrote the 12 partitions that had two files (394,790 rows, 11.95 MB scanned,
--    4 seconds) and left the other 36 alone. The files it replaced stay in S3 until the
--    snapshots that use them expire: 72 Parquet files in the warehouse, 48 of them current.
OPTIMIZE agent_growth_lakehouse.events REWRITE DATA USING BIN_PACK;

-- 5. Time travel. `$path` is the file a row is read from.
--    Just before compaction: 1,070,491 rows in 60 files. Without the FOR clause: 48 files.
SELECT count(*) AS "rows", count(DISTINCT "$path") AS files
FROM agent_growth_lakehouse.events
FOR TIMESTAMP AS OF TIMESTAMP '2026-12-01 11:00:00 UTC';

--    Before the event identity fix was loaded: 889,681 rows for the first seven months, 13 fewer
--    than the same months hold now. This query fails once the snapshot of 2026-11-29 14:07 UTC
--    has expired.
SELECT count(*) AS "rows"
FROM agent_growth_lakehouse.events
FOR TIMESTAMP AS OF TIMESTAMP '2026-11-29 15:00:00 UTC';

-- 6. Snapshot expiry. VACUUM removes a snapshot that is older than the age limit and is not one
--    of the newest two; a file is deleted when no remaining snapshot uses it. Three days and two
--    snapshots keep the version before compaction for the time-travel query above; nothing in
--    this project reads an older version.
--    Run on 2026-12-02 07:37 UTC: the two snapshots of 2026-11-28 expired and 12 of 14 remain.
--    No data file was deleted (still 72 Parquet files): later snapshots use the files that the
--    two expired ones added.
--    Run again on 2026-12-04: 2 snapshots remain and S3 holds 48 Parquet files, so the 24
--    replaced files are deleted. The time-travel statements above no longer reach the versions
--    they were written for.
ALTER TABLE agent_growth_lakehouse.events SET TBLPROPERTIES (
  'vacuum_max_snapshot_age_seconds' = '259200', -- 3 days
  'vacuum_min_snapshots_to_keep' = '2'
);

VACUUM agent_growth_lakehouse.events;
