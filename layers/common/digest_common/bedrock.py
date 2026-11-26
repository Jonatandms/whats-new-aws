"""Cliente Bedrock: Converse API con tool forzado para structured output,
e InvokeModel para embeddings (Titan Text Embeddings)."""
import json
from dataclasses import dataclass
from typing import Any, Optional

import boto3
from botocore.config import Config

from . import config

_bedrock_runtime = None

# Modo "adaptive": el SDK aplica rate-limiting del lado cliente y más
# reintentos con backoff ante ThrottlingException — necesario porque los
# inference profiles on-demand recién habilitados parten de una cuota de
# TPS/RPM baja que un digest con muchos items nuevos (p.ej. la primera
# ejecución, sin nada aún en el dedup) puede agotar fácilmente.
_BEDROCK_RETRY_CONFIG = Config(retries={"max_attempts": 10, "mode": "adaptive"})

ANALYSIS_TOOL_NAME = "emit_analyses"
IMPACT_LEVELS = ["menor", "rompe_compatibilidad", "relevante"]
# Por entrada dentro del lote: con 10 entradas por llamada, el contexto queda
# en ~4-5K tokens de entrada.
MAX_BATCH_SUMMARY_CHARS = 1500
MAX_OUTPUT_TOKENS = 4096

ANALYSIS_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "analyses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer", "minimum": 1, "maximum": 10},
                    "impact_level": {"type": "string", "enum": IMPACT_LEVELS},
                    "reason": {"type": "string"},
                    "summary_es": {"type": "string"},
                },
                "required": ["id", "score", "impact_level", "reason", "summary_es"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["analyses"],
    "additionalProperties": False,
}


@dataclass
class Analysis:
    score: int
    impact_level: str
    reason: str
    summary_es: str


@dataclass
class BatchResult:
    # Solo los ids que el modelo devolvió bien formados; los que falten se
    # tratan como fallidos (se reintentan en la próxima ejecución).
    analyses: dict[str, Analysis]
    input_tokens: int
    output_tokens: int


@dataclass
class BatchEntry:
    id: str
    title: str
    summary: str
    link: str
    source_name: str


def _client():
    global _bedrock_runtime
    if _bedrock_runtime is None:
        _bedrock_runtime = boto3.client("bedrock-runtime", config=_BEDROCK_RETRY_CONFIG)
    return _bedrock_runtime


def build_batch_prompt(entries: list[BatchEntry]) -> str:
    parts = [f"Analiza estas {len(entries)} entradas y devuelve un análisis por cada id.\n"]
    for e in entries:
        parts.append(
            f"<entrada id=\"{e.id}\">\n"
            f"Fuente: {e.source_name}\n"
            f"Título: {e.title}\n"
            f"Enlace: {e.link}\n"
            f"Extracto: {e.summary[:MAX_BATCH_SUMMARY_CHARS]}\n"
            f"</entrada>"
        )
    return "\n".join(parts)


def parse_analyses(tool_input: dict[str, Any], expected_ids: set[str]) -> dict[str, Analysis]:
    """Valida la salida del modelo. Descarta ids desconocidos/duplicados y
    análisis mal formados en vez de fallar el lote entero."""
    result: dict[str, Analysis] = {}
    for raw in tool_input.get("analyses", []) or []:
        try:
            item_id = str(raw["id"])
            score = int(raw["score"])
            impact = raw["impact_level"]
            if item_id not in expected_ids or item_id in result or impact not in IMPACT_LEVELS:
                continue
            result[item_id] = Analysis(
                score=min(max(score, 1), 10),
                impact_level=impact,
                reason=str(raw.get("reason", "")),
                summary_es=str(raw["summary_es"]).strip(),
            )
        except (KeyError, TypeError, ValueError):
            continue
    return result


def analyze_batch(
    entries: list[BatchEntry],
    profile_text: str,
    system_prompt_template: str,
    model_id: Optional[str] = None,
) -> BatchResult:
    """Analiza varias entradas en una sola llamada (menos coste fijo de
    system prompt por entrada y muchas menos llamadas que con una por entrada)."""
    system_prompt = system_prompt_template.format(profile=profile_text)

    response = _client().converse(
        modelId=model_id or config.BEDROCK_TEXT_MODEL_ID,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": build_batch_prompt(entries)}]}],
        inferenceConfig={"maxTokens": MAX_OUTPUT_TOKENS, "temperature": 0},
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": ANALYSIS_TOOL_NAME,
                        "description": "Emite el análisis de relevancia de cada entrada del lote.",
                        "inputSchema": {"json": ANALYSIS_TOOL_SCHEMA},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": ANALYSIS_TOOL_NAME}},
        },
    )

    usage = response.get("usage", {})
    return BatchResult(
        analyses=parse_analyses(_extract_tool_input(response), {e.id for e in entries}),
        input_tokens=int(usage.get("inputTokens", 0)),
        output_tokens=int(usage.get("outputTokens", 0)),
    )


def _extract_tool_input(response: dict[str, Any]) -> dict[str, Any]:
    content_blocks = response["output"]["message"]["content"]
    for block in content_blocks:
        if "toolUse" in block:
            return block["toolUse"]["input"]
    raise RuntimeError("La respuesta de Bedrock no incluyó un bloque toolUse")


def rewrite_profile(
    current_profile: str,
    feedback_text: str,
    system_prompt_template: str,
    model_id: Optional[str] = None,
) -> tuple[str, int, int]:
    prompt = system_prompt_template.format(profile=current_profile, feedback=feedback_text)

    response = _client().converse(
        modelId=model_id or config.BEDROCK_TEXT_MODEL_ID,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
    )

    content_blocks = response["output"]["message"]["content"]
    text = "".join(block.get("text", "") for block in content_blocks).strip()
    usage = response.get("usage", {})
    return text, int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))


def get_embedding(text: str, model_id: Optional[str] = None) -> list[float]:
    body = json.dumps({"inputText": text[:8000], "dimensions": 512, "normalize": True})
    response = _client().invoke_model(
        modelId=model_id or config.BEDROCK_EMBED_MODEL_ID,
        body=body,
        contentType="application/json",
        accept="application/json",
    )
    payload = json.loads(response["body"].read())
    return payload["embedding"]


def estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens / 1000 * config.PRICE_PER_1K_INPUT_TOKENS_USD
        + output_tokens / 1000 * config.PRICE_PER_1K_OUTPUT_TOKENS_USD
    )
