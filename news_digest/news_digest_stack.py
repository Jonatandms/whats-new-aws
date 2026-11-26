from pathlib import Path

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    RemovalPolicy,
    Stack,
    aws_apigatewayv2 as apigwv2,
    aws_apigatewayv2_integrations as apigwv2_integrations,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cloudwatch_actions,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as _lambda,
    aws_scheduler as scheduler,
    aws_scheduler_targets as scheduler_targets,
    aws_sns as sns,
    aws_sns_subscriptions as sns_subscriptions,
)
from aws_cdk.aws_lambda_python_alpha import PythonFunction, PythonLayerVersion
from constructs import Construct

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# CloudFormation no soporta crear parámetros SecureString (limitación
# documentada de AWS::SSM::Parameter) — el parámetro se crea manualmente tras
# el deploy (ver README) bajo este nombre fijo; CDK solo concede permisos IAM.
TELEGRAM_PARAM_NAME = "/news-digest/telegram"

# Regiones a las que enrutan los inference profiles "cross-region" de Bedrock,
# por prefijo. Necesarias para conceder bedrock:InvokeModel también sobre los
# foundation models subyacentes en cada región (requisito documentado de AWS).
# Lista "eu" verificada con `aws bedrock get-inference-profile` (superset que
# cubre tanto amazon.nova-lite-v1:0 como anthropic.claude-haiku-4-5) —
# re-verificar si cambia el modelo en bedrock_text_model_id, el set de
# regiones varía por modelo.
INFERENCE_PROFILE_REGIONS = {
    "eu": ["eu-north-1", "eu-west-1", "eu-west-3", "eu-central-1", "eu-south-1", "eu-south-2"],
    "us": ["us-east-1", "us-east-2", "us-west-2"],
    "apac": ["ap-northeast-1", "ap-northeast-2", "ap-south-1", "ap-southeast-1", "ap-southeast-2"],
}


class NewsDigestStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        ctx = self.node.try_get_context

        bedrock_text_model_id = ctx("bedrock_text_model_id")
        bedrock_embed_model_id = ctx("bedrock_embed_model_id")
        telegram_user_id = ctx("telegram_user_id") or ""
        daily_item_limit = str(ctx("daily_item_limit"))
        dedup_ttl_days = str(ctx("dedup_ttl_days"))
        max_entry_age_days = str(ctx("max_entry_age_days") or 7)
        if int(max_entry_age_days) >= int(dedup_ttl_days):
            raise ValueError(
                "max_entry_age_days debe ser menor que dedup_ttl_days: si no, al caducar "
                "el registro de dedup se reenviarían entradas que siguen en el feed"
            )
        cost_alert_threshold_usd = ctx("cost_alert_threshold_usd")
        alert_email = ctx("alert_email") or ""
        schedule_timezone = ctx("schedule_timezone")
        weekly_cost_report = ctx("weekly_cost_report") is not False
        min_relevance_score = str(ctx("min_relevance_score") or 6)

        # ---------------------------------------------------------------
        # DynamoDB — single table
        # ---------------------------------------------------------------
        table = dynamodb.Table(
            self,
            "Table",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ---------------------------------------------------------------
        # Lambda layer común
        # ---------------------------------------------------------------
        common_layer = PythonLayerVersion(
            self,
            "CommonLayer",
            entry=str(PROJECT_ROOT / "layers" / "common"),
            compatible_runtimes=[_lambda.Runtime.PYTHON_3_12],
            description="Cliente DynamoDB, Telegram y Bedrock compartido por las 3 Lambdas",
        )

        common_env = {
            "TABLE_NAME": table.table_name,
            "TELEGRAM_PARAM_NAME": TELEGRAM_PARAM_NAME,
            "BEDROCK_TEXT_MODEL_ID": bedrock_text_model_id,
            "BEDROCK_EMBED_MODEL_ID": bedrock_embed_model_id,
            "TELEGRAM_ALLOWED_USER_ID": telegram_user_id,
        }

        # ---------------------------------------------------------------
        # Lambdas
        # ---------------------------------------------------------------
        digest_daily_fn = PythonFunction(
            self,
            "DigestDailyFunction",
            function_name="digest-daily",
            entry=str(PROJECT_ROOT / "lambdas" / "digest_daily"),
            runtime=_lambda.Runtime.PYTHON_3_12,
            index="handler.py",
            handler="lambda_handler",
            layers=[common_layer],
            # Margen para la primera ejecución (sin nada en el dedup) con ~18
            # fuentes; en régimen normal tarda bastante menos.
            timeout=Duration.minutes(10),
            memory_size=512,
            environment={
                **common_env,
                "DAILY_ITEM_LIMIT": daily_item_limit,
                "DEDUP_TTL_DAYS": dedup_ttl_days,
                "MAX_ENTRY_AGE_DAYS": max_entry_age_days,
                "MIN_RELEVANCE_SCORE": min_relevance_score,
                "COST_ALERT_THRESHOLD_USD": str(cost_alert_threshold_usd),
            },
        )

        telegram_webhook_fn = PythonFunction(
            self,
            "TelegramWebhookFunction",
            function_name="telegram-webhook",
            entry=str(PROJECT_ROOT / "lambdas" / "telegram_webhook"),
            runtime=_lambda.Runtime.PYTHON_3_12,
            index="handler.py",
            handler="lambda_handler",
            layers=[common_layer],
            # Hasta 3-4 llamadas a Telegram por update (10 s de timeout cada
            # una); 29 s es el máximo de integración del HTTP API.
            timeout=Duration.seconds(29),
            memory_size=256,
            environment=common_env,
        )

        profile_weekly_fn = PythonFunction(
            self,
            "ProfileWeeklyFunction",
            function_name="profile-weekly",
            entry=str(PROJECT_ROOT / "lambdas" / "profile_weekly"),
            runtime=_lambda.Runtime.PYTHON_3_12,
            index="handler.py",
            handler="lambda_handler",
            layers=[common_layer],
            timeout=Duration.minutes(2),
            memory_size=256,
            environment={**common_env, "WEEKLY_COST_REPORT": str(weekly_cost_report).lower()},
        )

        # ---------------------------------------------------------------
        # Permisos IAM (mínimos por función)
        # ---------------------------------------------------------------
        table.grant_read_write_data(digest_daily_fn)
        table.grant_read_write_data(telegram_webhook_fn)
        table.grant_read_write_data(profile_weekly_fn)

        telegram_param_arn = f"arn:aws:ssm:{self.region}:{self.account}:parameter{TELEGRAM_PARAM_NAME}"
        ssm_managed_key_arn = f"arn:aws:kms:{self.region}:{self.account}:alias/aws/ssm"
        telegram_param_read_statements = [
            iam.PolicyStatement(actions=["ssm:GetParameter"], resources=[telegram_param_arn]),
            iam.PolicyStatement(actions=["kms:Decrypt"], resources=[ssm_managed_key_arn]),
        ]
        for statement in telegram_param_read_statements:
            digest_daily_fn.add_to_role_policy(statement)
            telegram_webhook_fn.add_to_role_policy(statement)
            profile_weekly_fn.add_to_role_policy(statement)  # resumen semanal

        if weekly_cost_report:
            # Cost Explorer no admite permisos a nivel de recurso.
            profile_weekly_fn.add_to_role_policy(
                iam.PolicyStatement(actions=["ce:GetCostAndUsage"], resources=["*"])
            )

        for statement in self._bedrock_invoke_statements(bedrock_text_model_id):
            digest_daily_fn.add_to_role_policy(statement)
            profile_weekly_fn.add_to_role_policy(statement)

        for statement in self._bedrock_invoke_statements(bedrock_embed_model_id):
            digest_daily_fn.add_to_role_policy(statement)

        digest_daily_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["cloudwatch:PutMetricData"],
                resources=["*"],
                conditions={"StringEquals": {"cloudwatch:namespace": "AwsNewsDigest"}},
            )
        )

        # ---------------------------------------------------------------
        # IAM — GitHub Actions deploy role
        # ---------------------------------------------------------------
        # El rol y el proveedor OIDC ("jdm-github-actions-oidc") viven en la
        # stack compartida "platform-oidc-github" (organization-aws/github.yaml),
        # donde este repo debe estar en la lista de `sub` de confianza. Aquí
        # solo se importa y se le adjunta una política con nombre propio:
        # add_to_principal_policy sobre el rol importado generaría una
        # "default policy" con el mismo nombre que la de otros stacks que
        # importan el mismo rol, y CloudFormation rechazaría el deploy.
        github_actions_role = iam.Role.from_role_arn(
            self,
            "GithubActionsDeployRole",
            f"arn:aws:iam::{self.account}:role/jdm-github-actions-oidc",
        )
        iam.Policy(
            self,
            "GithubActionsDeployPolicy",
            policy_name="whats-new-aws-github-actions-deploy",
            roles=[github_actions_role],
            statements=[
                # "cdk deploy" solo necesita asumir los roles del bootstrap de
                # CDK; son ellos los que tienen permisos sobre CloudFormation.
                iam.PolicyStatement(
                    actions=["sts:AssumeRole"],
                    resources=[f"arn:aws:iam::{self.account}:role/cdk-hnb659fds-*-role-{self.account}-{self.region}"],
                ),
            ],
        )

        # ---------------------------------------------------------------
        # EventBridge Scheduler
        # ---------------------------------------------------------------
        time_zone = cdk.TimeZone.of(schedule_timezone)

        scheduler.Schedule(
            self,
            "DigestDailySchedule",
            schedule=scheduler.ScheduleExpression.cron(
                minute=ctx("digest_minute"),
                hour=ctx("digest_hour"),
                time_zone=time_zone,
            ),
            target=scheduler_targets.LambdaInvoke(digest_daily_fn),
            description="Dispara digest-daily cada día",
        )

        scheduler.Schedule(
            self,
            "ProfileWeeklySchedule",
            schedule=scheduler.ScheduleExpression.cron(
                minute=ctx("profile_minute"),
                hour=ctx("profile_hour"),
                week_day=ctx("profile_week_day"),
                time_zone=time_zone,
            ),
            target=scheduler_targets.LambdaInvoke(profile_weekly_fn),
            description="Dispara profile-weekly cada semana",
        )

        # ---------------------------------------------------------------
        # API Gateway (HTTP API) — solo el endpoint del webhook
        # ---------------------------------------------------------------
        http_api = apigwv2.HttpApi(
            self,
            "WebhookApi",
            description="Endpoint del webhook de Telegram para AWS News Digest",
        )
        http_api.add_routes(
            path="/telegram-webhook",
            methods=[apigwv2.HttpMethod.POST],
            integration=apigwv2_integrations.HttpLambdaIntegration(
                "WebhookIntegration", telegram_webhook_fn
            ),
        )

        # ---------------------------------------------------------------
        # SNS + CloudWatch Alarm — alertas de coste
        # ---------------------------------------------------------------
        cost_alert_topic = sns.Topic(
            self, "CostAlertTopic", display_name="AWS News Digest — alertas de coste"
        )
        if alert_email:
            cost_alert_topic.add_subscription(sns_subscriptions.EmailSubscription(alert_email))

        cost_alarm = cloudwatch.Alarm(
            self,
            "CostAlarm",
            metric=cloudwatch.Metric(
                namespace="AwsNewsDigest",
                metric_name="EstimatedCostUsd",
                statistic="Sum",
                period=Duration.hours(24),
            ),
            threshold=float(cost_alert_threshold_usd),
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description="Coste diario estimado de Bedrock por encima del umbral configurado",
        )
        cost_alarm.add_alarm_action(cloudwatch_actions.SnsAction(cost_alert_topic))

        # ---------------------------------------------------------------
        # Outputs
        # ---------------------------------------------------------------
        cdk.CfnOutput(
            self,
            "TelegramWebhookUrl",
            value=f"{http_api.api_endpoint}/telegram-webhook",
            description="Registrar con setWebhook de Telegram",
        )
        cdk.CfnOutput(self, "TelegramParamName", value=TELEGRAM_PARAM_NAME)
        cdk.CfnOutput(self, "TableName", value=table.table_name)
        cdk.CfnOutput(self, "CostAlertTopicArn", value=cost_alert_topic.topic_arn)

    def _bedrock_invoke_statements(self, model_id: str) -> list[iam.PolicyStatement]:
        """Construye los statements IAM necesarios para invocar un modelo o
        inference profile de Bedrock. Los inference profiles cross-region
        (prefijo 'eu.'/'us.'/'apac.') requieren permiso también sobre los
        foundation models subyacentes en cada región a la que enrutan."""
        prefix = model_id.split(".", 1)[0]

        if prefix in INFERENCE_PROFILE_REGIONS:
            _, _, model_suffix = model_id.partition(".")
            profile_arn = f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/{model_id}"
            foundation_arns = [
                f"arn:aws:bedrock:{region}::foundation-model/{model_suffix}"
                for region in INFERENCE_PROFILE_REGIONS[prefix]
            ]
            return [
                iam.PolicyStatement(
                    actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                    resources=[profile_arn],
                ),
                iam.PolicyStatement(
                    actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                    resources=foundation_arns,
                ),
            ]

        foundation_arn = f"arn:aws:bedrock:{self.region}::foundation-model/{model_id}"
        return [
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=[foundation_arn],
            )
        ]
