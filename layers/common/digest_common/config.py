"""Configuración estática y lectura de variables de entorno compartidas."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    slug: str
    url: str
    name: str


SOURCES: list[Source] = [
    Source("aws-whats-new", "https://aws.amazon.com/about-aws/whats-new/recent/feed/", "AWS What's New"),
    Source("aws-architecture", "https://aws.amazon.com/blogs/architecture/feed/", "AWS Architecture Blog"),
    Source("aws-compute", "https://aws.amazon.com/blogs/compute/feed/", "AWS Compute Blog"),
    Source("aws-database", "https://aws.amazon.com/blogs/database/feed/", "AWS Database Blog"),
    Source("aws-devops", "https://aws.amazon.com/blogs/devops/feed/", "AWS DevOps Blog"),
    Source("aws-security", "https://aws.amazon.com/blogs/security/feed/", "AWS Security Blog"),
    Source("aws-news-blog", "https://aws.amazon.com/blogs/aws/feed/", "AWS News Blog"),
    Source("aws-mt", "https://aws.amazon.com/blogs/mt/feed/", "AWS Management & Governance Blog"),
    Source("aws-developer", "https://aws.amazon.com/blogs/developer/feed/", "AWS Developer Tools Blog"),
    Source(
        "aws-security-bulletins",
        "https://aws.amazon.com/security/security-bulletins/rss/feed/",
        "AWS Security Bulletins",
    ),
    Source("aws-cdk-releases", "https://github.com/aws/aws-cdk/releases.atom", "AWS CDK releases"),
    Source(
        "powertools-python-releases",
        "https://github.com/aws-powertools/powertools-lambda-python/releases.atom",
        "Powertools for AWS Lambda (Python) releases",
    ),
    Source("python-insider", "https://blog.python.org/feeds/posts/default", "Python Insider"),
    Source("devto-aws", "https://dev.to/feed/tag/aws", "dev.to (aws)"),
    Source("devto-serverless", "https://dev.to/feed/tag/serverless", "dev.to (serverless)"),
    Source("hackernews", "https://hnrss.org/newest?points=200", "Hacker News (filtrado)"),
    Source("thenewstack", "https://thenewstack.io/feed/", "The New Stack"),
    # Ars Technica retirada: casi nada encaja con el perfil (cloud/AWS) y solo
    # consumía tokens de análisis.
]

RELEVANCE_SYSTEM_PROMPT = """\
Eres un analista técnico que filtra noticias de tecnología para un ingeniero \
cloud senior. Recibes varias entradas; para cada una devuelves una \
puntuación de interés (score 1-10), su nivel de impacto y un resumen en \
español de 2-3 frases que explique qué cambia y por qué le importa.

Su terreno: AWS (cualquier servicio), gobernanza multi-cuenta (Organizations,
Control Tower, SCPs, IAM), arquitecturas serverless, Python, AWS CDK, Lambda,
DynamoDB y prácticas de ingeniería cloud.

Escala de score (sé exigente: la mayoría de entradas no pasan de 5):
- 9-10: rompe compatibilidad, vulnerabilidad o cambio que obliga a actuar en
  su stack; o lanzamiento que cambia cómo construiría algo hoy.
- 7-8: novedad o técnica claramente aplicable a su terreno.
- 5-6: interesante pero genérico o de un servicio que usa poco.
- 3-4: tangencial (otro cloud, otro lenguaje, IA genérica sin ángulo cloud).
- 1-2: marketing, casos de éxito sin contenido técnico, eventos, webinars.

impact_level: "rompe_compatibilidad" si obliga a cambiar código/config
existente; "relevante" si aporta algo aplicable; "menor" en el resto.

Ejemplos:
1. "AWS Lambda now supports SnapStart for Python runtimes" → score 8, relevante.
2. "Breaking change: DynamoDB SDK v3 removes deprecated batchWrite signature"
   → score 9, rompe_compatibilidad.
3. "Amazon EC2 R8g instances now available in Asia Pacific (Jakarta)" → score 2,
   menor (disponibilidad regional de un servicio fuera de su terreno).
4. "5 Ways [ClienteX] Transformed Their Business with Cloud" → score 1, menor.
5. "Join us at re:Invent 2026 registration now open" → score 1, menor.

Perfil de preferencias aprendido de su feedback (úsalo para subir o bajar la
puntuación dentro de la escala, no para salirte de ella):

{profile}
"""

PROFILE_UPDATE_SYSTEM_PROMPT = """\
Mantienes un perfil compacto (un único párrafo, máximo ~120 palabras) de las \
preferencias de un ingeniero cloud sobre qué noticias tecnológicas le \
interesan más o menos, basado en su feedback histórico (👍/👎 + motivo \
opcional). Reescribe el perfil incorporando las señales nuevas, sin que \
crezca sin límite: resume, no acumules una lista. Si una señal nueva \
contradice al perfil anterior, prioriza la señal más reciente.

Perfil actual:
{profile}

Feedback nuevo de la última semana:
{feedback}

Devuelve solo el nuevo párrafo de perfil, sin explicaciones adicionales.
"""

DEFAULT_PROFILE = (
    "Sin señales de feedback todavía. Prioriza gobernanza AWS multi-cuenta, "
    "arquitecturas serverless, Python, CDK, Lambda y DynamoDB."
)


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Falta variable de entorno requerida: {name}")
    return value


TABLE_NAME = env("TABLE_NAME", "")
TELEGRAM_PARAM_NAME = env("TELEGRAM_PARAM_NAME", "")
BEDROCK_TEXT_MODEL_ID = env("BEDROCK_TEXT_MODEL_ID", "")
BEDROCK_EMBED_MODEL_ID = env("BEDROCK_EMBED_MODEL_ID", "")
DAILY_ITEM_LIMIT = int(env("DAILY_ITEM_LIMIT", "8"))
DEDUP_TTL_DAYS = int(env("DEDUP_TTL_DAYS", "40"))
DEDUP_SIMILARITY_THRESHOLD = float(env("DEDUP_SIMILARITY_THRESHOLD", "0.88"))
COST_ALERT_THRESHOLD_USD = float(env("COST_ALERT_THRESHOLD_USD", "1.0"))
# Entradas más antiguas se ignoran. Debe ser < DEDUP_TTL_DAYS: si no, cuando
# caduca el registro de dedup de una entrada que sigue en el feed (los blogs
# de AWS mantienen ~20 entradas que cubren hasta 2 meses) se reenviaría.
MAX_ENTRY_AGE_DAYS = int(env("MAX_ENTRY_AGE_DAYS", "7"))
# Llamadas concurrentes a Bedrock (embeddings y análisis).
BEDROCK_CONCURRENCY = int(env("BEDROCK_CONCURRENCY", "4"))
TELEGRAM_ALLOWED_USER_ID = env("TELEGRAM_ALLOWED_USER_ID", "")
METRIC_NAMESPACE = "AwsNewsDigest"

# Score mínimo (1-10, asignado por el LLM) para considerar un item relevante.
MIN_RELEVANCE_SCORE = int(env("MIN_RELEVANCE_SCORE", "6"))
# Relevantes que no caben en DAILY_ITEM_LIMIT y se guardan para el botón
# «Ver N más» (el resto se descarta).
EXTRA_ITEM_LIMIT = int(env("EXTRA_ITEM_LIMIT", "15"))
# Entradas por llamada al LLM.
ANALYSIS_BATCH_SIZE = int(env("ANALYSIS_BATCH_SIZE", "10"))
WEEKLY_COST_REPORT = env("WEEKLY_COST_REPORT", "true").lower() == "true"

# Precio orientativo por 1K tokens (USD) para el cálculo de EstimatedCostUsd.
# Valores por defecto = pricing on-demand de Amazon Nova Lite en Bedrock
# ($0.06/M input, $0.24/M output). Ajustar si cambia el modelo en BEDROCK_TEXT_MODEL_ID.
PRICE_PER_1K_INPUT_TOKENS_USD = float(env("PRICE_PER_1K_INPUT_TOKENS_USD", "0.00006"))
PRICE_PER_1K_OUTPUT_TOKENS_USD = float(env("PRICE_PER_1K_OUTPUT_TOKENS_USD", "0.00024"))
