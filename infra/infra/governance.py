"""Lake Formation for the events table: hybrid access mode and two restricted roles (ADR-0008).

The warehouse location is registered in hybrid access mode. Everyone who is not opted in keeps
reading and writing through IAM, as before: the Glue job, the maintenance statements, the manual
MERGE. Two new roles are opted in and reach the `events` table only through a data filter:

- the organisation role sees every column, but only rows of selected repository owners;
- the no-user-name role sees every row, but not the column that names a user.

Neither role has S3 access to the lake prefixes. Each has its own Athena workgroup and result
prefix, because Lake Formation does not protect query results.
"""

from aws_cdk import (
    CfnOutput,
    Fn,
    RemovalPolicy,
    Stack,
    aws_athena as athena,
    aws_glue as glue,
    aws_iam as iam,
    aws_lakeformation as lakeformation,
    aws_logs as logs,
    aws_s3 as s3,
    custom_resources as cr,
)
from constructs import Construct

from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME, WAREHOUSE_PREFIX
from infra.query import BYTES_SCANNED_CUTOFF_PER_QUERY, RESULTS_PREFIX

# Owners of the repositories that are `vendor_owned` in reference/repos.csv. A row filter can
# only read the columns of its own table, so the list is repeated here; a unit test compares it
# with the CSV file.
VENDOR_OWNERS = ["anthropics", "google", "google-gemini", "huggingface", "openai", "strands-agents", "vercel"]

# The only column of `events` that names a user (ADR-0005).
USER_NAME_COLUMNS = ["actor_login"]

ORGANISATION_ROLE = "organisation"
NO_USER_NAME_ROLE = "no-user-name"


def organisation_row_filter(owners: list[str]) -> str:
    """The row filter expression of the organisation role: rows whose `repo_owner` is in `owners`.

    Lake Formation takes the expression as text, in the syntax of a SQL WHERE clause without the
    word WHERE, for example `is_bot = false`.
    """
    if owners is None or len(owners) == 0:
        raise ValueError("Organisation row filter expression must not be empty.")

    quoted = ", ".join("'" + o.replace("'", "''") + "'" for o in owners)
    return f"repo_owner IN ({quoted})"


class Governance(Construct):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        bucket: s3.Bucket,
        database: glue.CfnDatabase,
        events_table: glue.CfnTable,
    ) -> None:
        super().__init__(scope, construct_id)

        stack = Stack.of(self)
        account = stack.account

        # --- Registration -------------------------------------------------------------------
        # Lake Formation assumes this role to hand out temporary credentials for the files of a
        # governed table. It is the stack's own role, not the service-linked one (ADR-0008).
        self.registration_role = iam.Role(
            self,
            "RegistrationRole",
            assumed_by=iam.ServicePrincipal("lakeformation.amazonaws.com"),
            description="Lake Formation reads the warehouse prefix with this role for opted-in principals.",
        )
        bucket.grant_read(self.registration_role, f"{WAREHOUSE_PREFIX}*")

        self.registration = lakeformation.CfnResource(
            self,
            "WarehouseLocation",
            resource_arn=bucket.arn_for_objects(WAREHOUSE_PREFIX.rstrip("/")),
            use_service_linked_role=False,
            role_arn=self.registration_role.role_arn,
            # Hybrid: principals that are not opted in stay on IAM.
            hybrid_access_enabled=True,
        )
        # The role's policy must exist before Lake Formation checks the registration.
        self.registration.node.add_dependency(self.registration_role)

        # --- The opt-in call ----------------------------------------------------------------
        # CloudFormation has no resource type for a hybrid-mode opt-in, so a custom resource
        # makes the API call on create and its opposite on delete. One Lambda function serves
        # both opt-ins; its role is created here so that it can be a Lake Formation administrator.
        # Named in the stack so that `cdk destroy` removes it; a log group that Lambda creates
        # by itself is left behind.
        self.opt_in_log_group = logs.LogGroup(
            self,
            "OptInLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.opt_in_role = iam.Role(
            self,
            "OptInRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Custom resource that opts the two restricted roles in to Lake Formation.",
        )
        self.opt_in_log_group.grant_write(self.opt_in_role)
        self.opt_in_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "lakeformation:CreateLakeFormationOptIn",
                    "lakeformation:DeleteLakeFormationOptIn",
                    "glue:GetDatabase",
                    "glue:GetTable",
                ],
                resources=["*"],
            )
        )

        # --- Administrators -----------------------------------------------------------------
        # Only a data lake administrator may create filters, grants and opt-ins. The settings
        # are account-wide: APPEND adds the two roles and leaves existing administrators alone.
        self.settings = lakeformation.CfnDataLakeSettings(
            self,
            "Settings",
            mutation_type="APPEND",
            admins=[
                lakeformation.CfnDataLakeSettings.DataLakePrincipalProperty(
                    # The role CloudFormation deploys this stack with.
                    data_lake_principal_identifier=Fn.sub(stack.synthesizer.cloud_formation_execution_role_arn)
                ),
                lakeformation.CfnDataLakeSettings.DataLakePrincipalProperty(
                    data_lake_principal_identifier=self.opt_in_role.role_arn
                ),
            ],
        )

        # --- Filters ------------------------------------------------------------------------
        organisation_filter = lakeformation.CfnDataCellsFilter(
            self,
            "OrganisationFilter",
            table_catalog_id=account,
            database_name=DATABASE_NAME,
            table_name=EVENTS_TABLE_NAME,
            name="vendor_owned_organisations",
            row_filter=lakeformation.CfnDataCellsFilter.RowFilterProperty(
                filter_expression=organisation_row_filter(VENDOR_OWNERS)
            ),
            # Every column.
            column_wildcard=lakeformation.CfnDataCellsFilter.ColumnWildcardProperty(),
        )
        no_user_name_filter = lakeformation.CfnDataCellsFilter(
            self,
            "NoUserNameFilter",
            table_catalog_id=account,
            database_name=DATABASE_NAME,
            table_name=EVENTS_TABLE_NAME,
            name="without_user_name",
            # Every row.
            row_filter=lakeformation.CfnDataCellsFilter.RowFilterProperty(all_rows_wildcard={}),
            column_wildcard=lakeformation.CfnDataCellsFilter.ColumnWildcardProperty(
                excluded_column_names=USER_NAME_COLUMNS
            ),
        )
        for data_filter in (organisation_filter, no_user_name_filter):
            data_filter.add_resource_dependency(self.settings)
            data_filter.add_resource_dependency(self.registration)
            data_filter.add_resource_dependency(events_table)

        # --- Roles, workgroups, grants, opt-ins ---------------------------------------------
        self.roles: dict[str, iam.Role] = {}
        self.workgroups: dict[str, athena.CfnWorkGroup] = {}
        previous_opt_in: cr.AwsCustomResource | None = None
        for name, data_filter in ((ORGANISATION_ROLE, organisation_filter), (NO_USER_NAME_ROLE, no_user_name_filter)):
            role, workgroup = self._restricted_reader(name, bucket=bucket, database=database)
            self.roles[name] = role
            self.workgroups[name] = workgroup

            grant = lakeformation.CfnPrincipalPermissions(
                self,
                f"{_pascal(name)}Grant",
                principal=lakeformation.CfnPrincipalPermissions.DataLakePrincipalProperty(
                    data_lake_principal_identifier=role.role_arn
                ),
                resource=lakeformation.CfnPrincipalPermissions.ResourceProperty(
                    data_cells_filter=lakeformation.CfnPrincipalPermissions.DataCellsFilterResourceProperty(
                        table_catalog_id=account,
                        database_name=DATABASE_NAME,
                        table_name=EVENTS_TABLE_NAME,
                        name=data_filter.name,
                    )
                ),
                # A filter can only be granted for reading.
                permissions=["SELECT"],
                permissions_with_grant_option=[],
            )
            grant.add_resource_dependency(data_filter)

            opt_in = self._opt_in(name, role)
            opt_in.node.add_dependency(grant)
            opt_in.node.add_dependency(self.settings)
            # One opt-in at a time. Lake Formation refuses two changes to the opt-ins of one
            # table at the same moment: on 2026-12-04 `cdk destroy` deleted both in parallel
            # and one failed with "concurrent modifications".
            if previous_opt_in is not None:
                opt_in.node.add_dependency(previous_opt_in)
            previous_opt_in = opt_in

            # The name, not the ARN: an ARN carries the account ID into every deploy log.
            CfnOutput(self, f"{_pascal(name)}RoleName", value=role.role_name)
            CfnOutput(self, f"{_pascal(name)}WorkGroupName", value=workgroup.ref)

    def _restricted_reader(
        self, name: str, *, bucket: s3.Bucket, database: glue.CfnDatabase
    ) -> tuple[iam.Role, athena.CfnWorkGroup]:
        stack = Stack.of(self)
        results_prefix = f"{RESULTS_PREFIX}{name}/"
        workgroup_name = f"agent-growth-lakehouse-{name}"

        workgroup = athena.CfnWorkGroup(
            self,
            f"{_pascal(name)}WorkGroup",
            name=workgroup_name,
            description=f"Queries of the {name} role; its results are readable by that role only.",
            recursive_delete_option=True,
            work_group_configuration=athena.CfnWorkGroup.WorkGroupConfigurationProperty(
                enforce_work_group_configuration=True,
                bytes_scanned_cutoff_per_query=BYTES_SCANNED_CUTOFF_PER_QUERY,
                engine_version=athena.CfnWorkGroup.EngineVersionProperty(
                    selected_engine_version="Athena engine version 3"
                ),
                result_configuration=athena.CfnWorkGroup.ResultConfigurationProperty(
                    # Under the results prefix, so the existing lifecycle rule expires it too.
                    output_location=f"s3://{bucket.bucket_name}/{results_prefix}",
                    encryption_configuration=athena.CfnWorkGroup.EncryptionConfigurationProperty(
                        encryption_option="SSE_S3"
                    ),
                ),
            ),
        )

        role = iam.Role(
            self,
            f"{_pascal(name)}Role",
            # Anyone in this account whom IAM allows to assume the role.
            assumed_by=iam.AccountRootPrincipal(),
            description=f"Reads the events table through the Lake Formation filter of the {name} role.",
        )
        # Athena, in the role's own workgroup only.
        role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "athena:StartQueryExecution",
                    "athena:StopQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:GetWorkGroup",
                ],
                resources=[stack.format_arn(service="athena", resource="workgroup", resource_name=workgroup_name)],
            )
        )
        # Query results, in the role's own prefix only. No statement names the lake prefixes:
        # the table's files are reached with the credentials Lake Formation hands out.
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
                resources=[bucket.arn_for_objects(f"{results_prefix}*")],
            )
        )
        role.add_to_policy(iam.PolicyStatement(actions=["s3:GetBucketLocation"], resources=[bucket.bucket_arn]))
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["s3:ListBucket"],
                resources=[bucket.bucket_arn],
                conditions={"StringLike": {"s3:prefix": [f"{results_prefix}*"]}},
            )
        )
        # The catalog calls Athena makes to plan a query. Lake Formation decides what they return.
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables", "glue:GetPartitions"],
                resources=[
                    stack.format_arn(service="glue", resource="catalog"),
                    stack.format_arn(service="glue", resource="database", resource_name=DATABASE_NAME),
                    stack.format_arn(service="glue", resource="table", resource_name=f"{DATABASE_NAME}/*"),
                ],
            )
        )
        # Asks Lake Formation for the temporary credentials; it has no resource to scope to.
        role.add_to_policy(iam.PolicyStatement(actions=["lakeformation:GetDataAccess"], resources=["*"]))
        workgroup.add_resource_dependency(database)
        return role, workgroup

    def _opt_in(self, name: str, role: iam.Role) -> cr.AwsCustomResource:
        parameters = {
            "Principal": {"DataLakePrincipalIdentifier": role.role_arn},
            "Resource": {
                "Table": {
                    "CatalogId": Stack.of(self).account,
                    "DatabaseName": DATABASE_NAME,
                    "Name": EVENTS_TABLE_NAME,
                }
            },
        }
        opt_in = cr.AwsCustomResource(
            self,
            f"{_pascal(name)}OptIn",
            role=self.opt_in_role,
            # The SDK of the Lambda runtime knows the two calls; no download at deploy time.
            install_latest_aws_sdk=False,
            log_group=self.opt_in_log_group,
            on_create=cr.AwsSdkCall(
                service="LakeFormation",
                action="createLakeFormationOptIn",
                parameters=parameters,
                physical_resource_id=cr.PhysicalResourceId.of(f"{DATABASE_NAME}.{EVENTS_TABLE_NAME}:{name}"),
            ),
            on_delete=cr.AwsSdkCall(
                service="LakeFormation",
                action="deleteLakeFormationOptIn",
                parameters=parameters,
            ),
        )
        # The role's policy must be attached before the call is made, and still be there on delete.
        opt_in.node.add_dependency(self.opt_in_role)
        return opt_in


def _pascal(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("-"))
