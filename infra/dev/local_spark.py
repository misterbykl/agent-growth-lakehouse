"""A local Spark and Iceberg set-up for trying the Glue job's code (issue #9).

Same Spark minor version (3.5) and Iceberg version (1.7.1) as AWS Glue 5.0. The Glue Data
Catalog is replaced by Iceberg's file-based Hadoop catalog under `data/warehouse/`, so the table
can be created, merged into and dropped without an AWS account. IAM, S3 and Glue settings are not
covered: the first run on Glue tests those.

Install with `uv sync --group spark`. Java 11 or 17 must be installed.

    from dev.local_spark import local_session, create_events_table, job_script
    spark = local_session()
    create_events_table(spark)
    load_events = job_script()  # call again after editing glue/load_events.py
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME, PARTITION_FIELDS, SCHEMA_FIELDS

if TYPE_CHECKING:
    from pyspark.sql import SparkSession

INFRA_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = INFRA_DIR.parent
# `data/` is ignored by git: sample files and the local table never reach the repository.
DATA_DIR = REPO_DIR / "data"
WAREHOUSE_DIR = DATA_DIR / "warehouse"
REPOS_CSV = REPO_DIR / "reference" / "repos.csv"
JOB_SCRIPT = INFRA_DIR / "glue" / "load_events.py"

# The Iceberg version built into Glue 5.0. Downloaded from Maven Central on the first session
# and cached in ~/.ivy2.
ICEBERG_PACKAGE = "org.apache.iceberg:iceberg-spark-runtime-3.5_2.12:1.7.1"
# The same catalog name as in the job, so SQL written here runs there unchanged.
CATALOG = "glue_catalog"
EVENTS_TABLE = f"{CATALOG}.{DATABASE_NAME}.{EVENTS_TABLE_NAME}"

# Iceberg type names (infra/catalog.py) to Spark SQL types. Spark's TIMESTAMP is stored as
# Iceberg timestamptz; TIMESTAMP_NTZ would be timestamp without a time zone.
SPARK_TYPES = {"long": "BIGINT", "string": "STRING", "boolean": "BOOLEAN", "timestamptz": "TIMESTAMP"}


def _java_home() -> None:
    # macOS: let /usr/libexec/java_home pick an installed JDK when JAVA_HOME is not set.
    if "JAVA_HOME" not in os.environ and Path("/usr/libexec/java_home").exists():
        for version in ("17", "11"):
            found = subprocess.run(["/usr/libexec/java_home", "-v", version], capture_output=True, text=True)
            if found.returncode == 0:
                os.environ["JAVA_HOME"] = found.stdout.strip()
                return


def local_session(*, iceberg: bool = True) -> SparkSession:
    """A Spark session on this machine. Without Iceberg it starts faster and needs no download."""
    from pyspark.sql import SparkSession

    _java_home()
    builder = (
        SparkSession.builder.master("local[*]")
        .appName("agent-growth-lakehouse")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.driver.memory", "4g")
        # Few partitions: the local data is small, and 200 shuffle partitions only add overhead.
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.showConsoleProgress", "false")
    )
    if iceberg:
        WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)
        builder = (
            builder.config("spark.jars.packages", ICEBERG_PACKAGE)
            .config("spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions")
            .config(f"spark.sql.catalog.{CATALOG}", "org.apache.iceberg.spark.SparkCatalog")
            .config(f"spark.sql.catalog.{CATALOG}.type", "hadoop")
            .config(f"spark.sql.catalog.{CATALOG}.warehouse", WAREHOUSE_DIR.as_uri())
        )
    return builder.getOrCreate()


def _partition_expression(source: str, transform: str) -> str:
    if transform == "month":
        return f"months({source})"
    bucket = re.fullmatch(r"bucket\[(\d+)\]", transform)
    if bucket:
        return f"bucket({bucket.group(1)}, {source})"
    raise ValueError(f"no Spark expression for partition transform {transform!r}")


def events_table_ddl(table: str = EVENTS_TABLE) -> str:
    """CREATE TABLE for the events table, built from the same lists CloudFormation uses."""
    names = {field_id: name for field_id, name, _, _ in SCHEMA_FIELDS}
    columns = ",\n  ".join(
        f"{name} {SPARK_TYPES[iceberg_type]}{' NOT NULL' if required else ''}"
        for _, name, required, iceberg_type in SCHEMA_FIELDS
    )
    partitions = ", ".join(
        _partition_expression(names[source_id], transform) for _, _, source_id, transform in PARTITION_FIELDS
    )
    return (
        f"CREATE TABLE IF NOT EXISTS {table} (\n  {columns}\n)\n"
        f"USING iceberg\nPARTITIONED BY ({partitions})\nTBLPROPERTIES ('format-version' = '2')"
    )


def add_catalog(spark: SparkSession, name: str, warehouse: Path) -> None:
    """Add another file-based Iceberg catalog to a running session, for example for tests.

    Catalogs are read from the session configuration when first used, so they can be added after
    the session has started; the Iceberg extensions cannot, which is why every session loads them.
    """
    spark.conf.set(f"spark.sql.catalog.{name}", "org.apache.iceberg.spark.SparkCatalog")
    spark.conf.set(f"spark.sql.catalog.{name}.type", "hadoop")
    spark.conf.set(f"spark.sql.catalog.{name}.warehouse", warehouse.as_uri())


def create_events_table(spark: SparkSession, table: str = EVENTS_TABLE, *, replace: bool = False) -> None:
    """Create the events table (by default the local one); `replace=True` drops it and its files first."""
    if replace:
        spark.sql(f"DROP TABLE IF EXISTS {table} PURGE")
    namespace = table.rsplit(".", 1)[0]
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {namespace}")
    spark.sql(events_table_ddl(table))


def job_script() -> ModuleType:
    """Import glue/load_events.py, or reload it so that edits to the file take effect."""
    from pyspark import cloudpickle

    # Loaded from the file every time: importlib.reload() cannot find a module that is not on
    # sys.path, and a fresh load picks up edits just the same.
    spec = importlib.util.spec_from_file_location("load_events", JOB_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["load_events"] = module
    spec.loader.exec_module(module)
    # Spark sends Python UDFs to its worker processes by pickling them. A function from an
    # importable module is pickled as a reference, and the workers cannot import this file.
    # Pickling by value sends the code itself. On Glue the script runs as __main__, which
    # cloudpickle always pickles by value, so this is needed only here.
    cloudpickle.register_pickle_by_value(module)
    return module
