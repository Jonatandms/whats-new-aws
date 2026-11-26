#!/usr/bin/env python3
import aws_cdk as cdk

from news_digest.github_deploy_role_stack import GithubDeployRoleStack
from news_digest.news_digest_stack import NewsDigestStack

app = cdk.App()

stack = NewsDigestStack(
    app,
    "AwsNewsDigestStack",
    description="AWS News Digest — ingesta, resumen (Bedrock) y entrega por Telegram",
)
cdk.Tags.of(stack).add("Project", "aws-news-digest")

# Se despliega una vez a mano; el workflow de GitHub solo despliega AwsNewsDigestStack.
deploy_role_stack = GithubDeployRoleStack(
    app,
    "GithubDeployRoleStack",
    github_repo=app.node.try_get_context("github_repo"),
    existing_oidc_provider_arn=app.node.try_get_context("github_oidc_provider_arn"),
    description="Rol OIDC para que GitHub Actions despliegue AwsNewsDigestStack",
)
cdk.Tags.of(deploy_role_stack).add("Project", "aws-news-digest")

app.synth()
