"""Secret key for pseudonymising user IDs (issue #9, ADR-0005).

The Glue job writes `actor_key = HMAC-SHA256(key, actor.id)` instead of the user ID. A plain hash
would not protect it: user IDs are sequential integers, so every possible ID can be hashed and
matched. Without the key the HMAC cannot be reproduced, and the same user still gets the same
value, so distinct counts stay correct.

The key lives in Secrets Manager. Only the Glue job's role is granted read access (when the job is
added), so neither the analyst nor the restricted role can recompute or reverse `actor_key`.
"""

from aws_cdk import RemovalPolicy, aws_secretsmanager as secretsmanager
from constructs import Construct


# Secrets Manager charges USD 0.40 per secret and month, pro rata, plus USD 0.05 per 10,000 calls.
# The job reads the key once per run. The default AWS managed key (aws/secretsmanager) encrypts it
# at no extra cost; a customer managed KMS key would add USD 1 per month.


class Pseudonymisation(Construct):
    def __init__(self, scope: Construct, construct_id: str) -> None:
        super().__init__(scope, construct_id)

        self.hmac_key = secretsmanager.Secret(
            self,
            "HmacKey",
            description="Key for pseudonymising user IDs: the Glue job writes HMAC-SHA256 of actor.id.",
            # 32 letters and digits, about 190 bits; no punctuation, so the key needs no escaping.
            generate_secret_string=secretsmanager.SecretStringGenerator(
                exclude_punctuation=True,
                password_length=32,
            ),
            # No secret_name: CloudFormation generates one, so it cannot clash with another secret in
            # the account. CloudFormation deletes the secret without a recovery window (measured
            # 2026-11-27), so a redeploy after `cdk destroy` is not blocked either way.
            # DESTROY: a new deploy creates a new key anyway, so a retained secret would only be left
            # outside the stack, unused and still charged (ADR-0005: a new key means a full reload).
            removal_policy=RemovalPolicy.DESTROY,
        )
