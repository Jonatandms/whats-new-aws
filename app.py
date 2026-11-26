#!/usr/bin/env python3
import aws_cdk as cdk

from news_digest.news_digest_stack import NewsDigestStack

app = cdk.App()

stack = NewsDigestStack(
    app,
    "AwsNewsDigestStack",
    description="AWS News Digest — ingesta, resumen (Bedrock) y entrega por Telegram",
)
cdk.Tags.of(stack).add("Project", "aws-news-digest")

app.synth()
