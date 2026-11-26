"""Rol IAM que asume GitHub Actions (vía OIDC, sin claves de larga duración)
para desplegar AwsNewsDigestStack. Se despliega una sola vez a mano:

    cdk deploy GithubDeployRoleStack

El rol no tiene permisos sobre recursos directamente: solo puede asumir los
roles que creó `cdk bootstrap` (deploy, file/image publishing, lookup), que
son los que realmente ejecutan el despliegue.
"""
from aws_cdk import CfnOutput, Duration, Stack, aws_iam as iam
from constructs import Construct

GITHUB_OIDC_URL = "https://token.actions.githubusercontent.com"
DEPLOY_ENVIRONMENT = "production"


class GithubDeployRoleStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        github_repo: str,
        existing_oidc_provider_arn: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Solo puede haber un proveedor OIDC por URL en la cuenta: si ya
        # existe uno para GitHub, se reutiliza (contexto github_oidc_provider_arn).
        if existing_oidc_provider_arn:
            provider = iam.OpenIdConnectProvider.from_open_id_connect_provider_arn(
                self, "GithubOidc", existing_oidc_provider_arn
            )
        else:
            provider = iam.OpenIdConnectProvider(
                self, "GithubOidc", url=GITHUB_OIDC_URL, client_ids=["sts.amazonaws.com"]
            )

        role = iam.Role(
            self,
            "DeployRole",
            role_name="whats-new-aws-github-deploy",
            description=f"Despliegue de AwsNewsDigestStack desde {github_repo} (GitHub Actions)",
            max_session_duration=Duration.hours(1),
            assumed_by=iam.WebIdentityPrincipal(
                provider.open_id_connect_provider_arn,
                conditions={
                    "StringEquals": {
                        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                        # Solo jobs del environment "production" de este repo
                        # (el workflow solo lo usa en pushes a main).
                        "token.actions.githubusercontent.com:sub": (
                            f"repo:{github_repo}:environment:{DEPLOY_ENVIRONMENT}"
                        ),
                    }
                },
            ),
        )
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["sts:AssumeRole"],
                resources=[f"arn:aws:iam::{self.account}:role/cdk-hnb659fds-*-{self.account}-{self.region}"],
            )
        )

        CfnOutput(self, "DeployRoleArn", value=role.role_arn, description="Variable AWS_DEPLOY_ROLE_ARN del repo")
