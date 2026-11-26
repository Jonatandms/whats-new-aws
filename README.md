# AWS News Digest

Automatización serverless (CDK + Lambda + DynamoDB + Amazon Bedrock + Telegram)
que recopila novedades de AWS y tecnología general, las resume en español y
las envía por Telegram cada día. Aprende de feedback (👍/👎 + motivo) para
afinar la relevancia con el tiempo. Ver [aws-news-digest-spec.md](aws-news-digest-spec.md)
para el diseño detallado.

## Stack

Python 3.12 · AWS CDK · Lambda · DynamoDB (single-table) · Amazon Bedrock
(Claude vía Converse API + Titan Embeddings) · EventBridge Scheduler ·
API Gateway (HTTP API) · SNS/CloudWatch Alarm · SSM Parameter Store (SecureString).

No usa ninguna API key externa: el acceso al LLM es vía permisos IAM del rol
de Lambda sobre Bedrock, no un secret.

## Setup local

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements-dev.txt
pytest tests/                 # tests unitarios, sin llamadas AWS
cdk synth                     # valida que la infraestructura sintetiza
```

`cdk synth` funciona sin credenciales AWS (stack env-agnóstica). El bundling
de las Lambdas/layer usa Docker (necesario para instalar dependencias en un
entorno compatible con Amazon Linux) — asegúrate de tener Docker Desktop
corriendo antes de `cdk synth`/`cdk deploy`.

## Deploy (pasos manuales, en orden)

1. **Bot de Telegram**: habla con [@BotFather](https://t.me/BotFather),
   crea el bot y guarda el `token`. Genera también un `webhook_secret`
   aleatorio propio (p. ej. `openssl rand -hex 32`) — lo validará
   `telegram-webhook` en cada request.
2. **Tu user id de Telegram**: pídeselo a [@userinfobot](https://t.me/userinfobot).
   Ponlo en `cdk.json` → `context.telegram_user_id` (restringe quién puede
   usar el bot; el webhook es un endpoint público).
3. **Habilitar acceso a los modelos Bedrock** elegidos
   (`context.bedrock_text_model_id`, `context.bedrock_embed_model_id`) en la
   consola de Bedrock → *Model access*, en `eu-west-1` (y en las regiones a
   las que enruta el inference profile si usas uno `eu.*`: eu-west-1,
   eu-west-3, eu-central-1). Sin esto, `InvokeModel` falla aunque el IAM sea
   correcto.
4. `cdk bootstrap` (una sola vez por cuenta/región) y `cdk deploy`.
5. Crear el parámetro con las credenciales reales. CloudFormation no puede
   crear parámetros `SecureString` (limitación de `AWS::SSM::Parameter`), así
   que CDK solo concede permisos IAM sobre el nombre — el parámetro en sí se
   crea a mano, una vez, con la CLI:
   ```bash
   aws ssm put-parameter \
     --name "/news-digest/telegram" \
     --type SecureString \
     --value '{"bot_token":"<token de BotFather>","webhook_secret":"<tu secret aleatorio>"}' \
     --overwrite
   ```
6. Registrar el webhook con la URL del output `TelegramWebhookUrl`:
   ```bash
   curl "https://api.telegram.org/bot<token>/setWebhook" \
     -d "url=<TelegramWebhookUrl>" \
     -d "secret_token=<webhook_secret>"
   ```
7. Escríbele al bot cualquier mensaje desde tu cuenta — `telegram-webhook`
   capturará automáticamente tu `chat_id` la primera vez (fila
   `CONFIG#telegram/chat`). A partir de ahí `digest-daily` ya puede enviarte
   mensajes.
8. Espera al siguiente disparo programado (7:00 Europe/Madrid por defecto)
   o invoca `digest-daily` manualmente para probar:
   ```bash
   aws lambda invoke --function-name digest-daily /dev/stdout
   ```

## Despliegue continuo (GitHub Actions)

`.github/workflows/deploy.yml` ejecuta los tests en cada push y PR, y en
cada push a `main` hace `cdk deploy AwsNewsDigestStack`. Se autentica en AWS
por OIDC: no hay claves de AWS guardadas en GitHub.

Configuración (una sola vez):

1. Desplegar el rol que asume GitHub:

   ```bash
   cdk deploy GithubDeployRoleStack
   ```

   Si la cuenta ya tiene un proveedor OIDC para
   `token.actions.githubusercontent.com` (solo puede haber uno), pon su ARN
   en `github_oidc_provider_arn` de `cdk.json` antes de desplegar
   (`aws iam list-open-id-connect-providers`).
2. En el repo de GitHub, *Settings → Secrets and variables → Actions →
   Variables*, crear `AWS_DEPLOY_ROLE_ARN` (output `DeployRoleArn` del paso
   anterior) y `AWS_REGION` (p.ej. `eu-west-1`).
3. Opcional: en *Settings → Environments → production*, activar *Required
   reviewers* para aprobar cada despliegue a mano.

El parámetro SSM `/news-digest/telegram` sigue creándose a mano (paso de
Deploy de arriba); el pipeline no lo toca.

## Configuración (contexto CDK, `cdk.json` o `-c clave=valor`)

| Clave | Uso |
|---|---|
| `bedrock_text_model_id` | Modelo (o inference profile) para relevancia/resumen |
| `bedrock_embed_model_id` | Modelo de embeddings para el dedup semántico |
| `telegram_user_id` | Único user id de Telegram autorizado a usar el bot |
| `daily_item_limit` | Máximo de items enviados por digest |
| `dedup_ttl_days` | Ventana de dedup por fuente (días) |
| `max_entry_age_days` | Se ignoran entradas de feed más antiguas (días). Debe ser menor que `dedup_ttl_days`, o al caducar el dedup se reenviarían entradas que siguen en el feed |
| `digest_hour`/`digest_minute` | Hora del digest diario (huso `schedule_timezone`) |
| `profile_week_day`/`profile_hour`/`profile_minute` | Hora de la reescritura semanal del perfil |
| `cost_alert_threshold_usd` | Umbral diario de coste estimado que dispara el aviso ⚠️ en Telegram y la alarma CloudWatch |
| `alert_email` | Email opcional suscrito al SNS topic de alertas de coste |

## Operación

- **Kill switch por fuente**: escribe un item `pk=CONFIG#sources`,
  `sk=<slug>`, `enabled=false` en la tabla para desactivar una fuente sin
  redeploy (slugs en `layers/common/digest_common/config.py`).
- **Formato del digest**: un único mensaje con los items numerados y una
  fila de botones `N 👍 / N 👎 / N 💬` por item (se parte en varios mensajes
  solo si supera los 4096 caracteres de Telegram). La cabecera indica
  cuántos relevantes hubo en total si se superó `daily_item_limit`.
- **Modo silencio**: si un día no hay items relevantes, no se manda nada a
  Telegram ni se escribe `DIGEST#<fecha>`.
- **Coste**: `digest-daily` publica `TokensConsumed` y `EstimatedCostUsd`
  (namespace `AwsNewsDigest`) en CloudWatch en cada ejecución.

## Tests

`pip install -r requirements-dev.txt && pytest tests/` cubre similaridad
coseno/clustering, hashing, teclados/`callback_data` de Telegram, formateo y
troceo del digest, limpieza/filtro de antigüedad de feeds y el flujo de
`digest-daily` con dependencias falsas — todo sin tocar AWS. No hay tests
de integración contra AWS real en este repo.
