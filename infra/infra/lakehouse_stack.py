from aws_cdk import (
    Duration,
    Stack,
    aws_s3 as s3, RemovalPolicy,
)
from constructs import Construct

from infra.catalog import Catalog
from infra.coverage import Coverage
from infra.downloader import Downloader
from infra.governance import Governance
from infra.loader import Loader
from infra.pseudonymisation import Pseudonymisation
from infra.query import QueryEngine
from infra.reference import Reference

# S3 key prefix of the raw layer. Lifecycle rules apply to this prefix only,
# so processed (Iceberg) data in the same bucket is never expired.
RAW_PREFIX = "raw/"
RAW_RETENTION_DAYS = 7  # ADR-0001


class LakehouseStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.lake_bucket = s3.Bucket(self, id="LakeBucket",
                                     lifecycle_rules=[s3.LifecycleRule(prefix=RAW_PREFIX,
                                                                       expiration=Duration.days(RAW_RETENTION_DAYS))],
                                     block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                     enforce_ssl=True,
                                     encryption=s3.BucketEncryption.S3_MANAGED,
                                     removal_policy=RemovalPolicy.DESTROY,
                                     auto_delete_objects=True,
                                     )

        self.downloader = Downloader(self, "Downloader", bucket=self.lake_bucket, raw_prefix=RAW_PREFIX)
        self.query_engine = QueryEngine(self, "QueryEngine", bucket=self.lake_bucket)
        self.catalog = Catalog(self, "Catalog", bucket=self.lake_bucket)
        self.coverage = Coverage(self, "Coverage", bucket=self.lake_bucket, database=self.catalog.database)
        self.reference = Reference(self, "Reference", bucket=self.lake_bucket, database=self.catalog.database)
        self.pseudonymisation = Pseudonymisation(self, "Pseudonymisation")
        self.loader = Loader(
            self,
            "Loader",
            bucket=self.lake_bucket,
            raw_prefix=RAW_PREFIX,
            hmac_key=self.pseudonymisation.hmac_key,
        )
        self.governance = Governance(
            self,
            "Governance",
            bucket=self.lake_bucket,
            database=self.catalog.database,
            events_table=self.catalog.events_table,
        )
