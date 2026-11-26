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

ANALYSIS_TOOL_NAME = "emit_analysis"

ANALYSIS_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "impact_level": {
            "type": "string",
            "enum": ["menor", "rompe_compatibilidad", "relevante"],
        },
        "reason": {"type": "string"},
        "summary_es": {"type": "string"},
    },
    "required": ["relevant", "impact_level", "reason", "summary_es"],
    "additionalProperties": False,
}


@dataclass
class AnalysisResult:
    relevant: bool
    impact_level: str
    reason: str
    summary_es: str
    input_tokens: int
    output_tokens: int


def _client():
    global _bedrock_runtime
    if _bedrock_runtime is None:
        _bedrock_runtime = boto3.client("bedrock-runtime", config=_BEDROCK_RETRY_CONFIG)
    return _bedrock_runtime


def analyze_entry(
    title: str,
    summary: str,
    link: str,
    source_name: str,
    profile_text: str,
    system_prompt_template: str,
    model_id: Optional[str] = None,
) -> AnalysisResult:
    system_prompt = system_prompt_template.format(profile=profile_text)
    user_text = (
        f"Fuente: {source_name}\n"
        f"Título: {title}\n"
        f"Enlace: {link}\n"
        f"Resumen/extracto original:\n{summary}"
    )

    response = _client().converse(
        modelId=model_id or config.BEDROCK_TEXT_MODEL_ID,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": user_text}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": ANALYSIS_TOOL_NAME,
                        "description": "Emite el análisis estructurado de relevancia de la entrada.",
                        "inputSchema": {"json": ANALYSIS_TOOL_SCHEMA},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": ANALYSIS_TOOL_NAME}},
        },
    )

    tool_input = _extract_tool_input(response)
    usage = response.get("usage", {})

    return AnalysisResult(
        relevant=bool(tool_input["relevant"]),
        impact_level=tool_input["impact_level"],
        reason=tool_input["reason"],
        summary_es=tool_input["summary_es"],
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
