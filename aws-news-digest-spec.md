# AWS News Digest — Spec técnico

## 1. Objetivo

Automatización serverless que cada día recopila novedades de AWS y tecnología general
relevantes para el perfil del usuario (governance AWS multi-cuenta, arquitecturas
serverless, Python, CDK, Lambda, DynamoDB), las resume en español y las envía por
Telegram. Aprende de feedback (👍/👎 + motivo) para afinar la relevancia con el tiempo.

Sustituye a un script local anterior (cron + OpenAI API) por una solución 100% cloud.

## 2. Stack

- **Lenguaje:** Python 3.12+
- **IaC:** AWS CDK (una sola stack)
- **Cómputo:** AWS Lambda
- **Orquestación:** Amazon EventBridge Scheduler
- **Almacenamiento:** DynamoDB (single-table design)
- **Entrega:** Bot de Telegram (Bot API)
- **LLM:** API de OpenAI (u otro proveedor), con Structured Outputs (`json_schema`, `strict: true`)
- **Embeddings (dedup semántico):** `text-embedding-3-small` o equivalente

## 3. Fuentes de datos

### AWS oficial
| Fuente | Feed RSS |
|---|---|
| What's New | `https://aws.amazon.com/about-aws/whats-new/recent/feed/` |
| Architecture Blog | `https://aws.amazon.com/blogs/architecture/feed/` |
| Compute Blog | `https://aws.amazon.com/blogs/compute/feed/` |
| Database Blog | `https://aws.amazon.com/blogs/database/feed/` |
| DevOps Blog | `https://aws.amazon.com/blogs/devops/feed/` |
| Security Blog | `https://aws.amazon.com/blogs/security/feed/` |

### Comunidad / tech general
| Fuente | Feed RSS |
|---|---|
| dev.to (tag aws) | `https://dev.to/feed/tag/aws` |
| dev.to (tag serverless) | `https://dev.to/feed/tag/serverless` |
| Hacker News (filtrado) | `https://hnrss.org/newest?points=200` |
| The New Stack | feed propio, verificar al implementar |
| Ars Technica | feed propio, verificar al implementar |

**Descartado:** Medium (paywall en contenido member-only, feed solo da extracto).
Real Python / Python Weekly (frecuencia de publicación muy baja para un digest diario).

## 4. Modelo de datos — DynamoDB (single table)

| PK | SK | Uso | Notas |
|---|---|---|---|
| `SOURCE#<slug>` | `ENTRY#<hash>` | Dedup de entradas ya vistas por fuente | TTL 30-45 días. Hash sobre `guid`/`link` del feed |
| `CONFIG#sources` | `<slug>` | Kill switch por fuente (enabled/disabled) | Sin TTL |
| `DIGEST#<fecha>` | `META` | Histórico de digests enviados | Consultable, sin TTL o TTL largo |
| `FEEDBACK#<fecha>` | `ENTRY#<hash>` | Feedback 👍/👎 + motivo opcional | Sin TTL, es la fuente para el perfil |
| `PROFILE` | `current` | Perfil de preferencias aprendido (texto resumen) | Se reescribe semanalmente |

## 5. Lambdas

### 5.1 `digest-daily` (trigger: EventBridge diario, ej. 7:00)

Pipeline completo en una sola función:

1. Lee `CONFIG#sources` → filtra fuentes deshabilitadas (kill switch)
2. Itera fuentes, cada una en su propio `try/except` (un feed roto no tumba el resto)
3. Por cada entrada nueva, consulta dedup (`get_item`) antes de procesar
4. **Dedup semántico entre fuentes**: embeddings + similaridad coseno, agrupa entradas
   que hablan del mismo anuncio/tema aunque vengan de fuentes distintas
5. Llama al LLM por cada entrada única:
   - Contexto: criterios estáticos de relevancia + `PROFILE#current`
   - Structured output (schema abajo): `relevant`, `impact_level`, `summary_es`
6. Aplica **límite diario configurable** (top N por relevancia/impacto)
7. Si no hay items relevantes → **modo silencio**: no llama a Telegram, corta aquí
8. Si hay items → formatea mensaje(s) para Telegram (trocear si > 4096 chars),
   cada item con inline keyboard `[👍] [👎] [💬 por qué]`
9. Envía a Telegram (Bot API)
10. Guarda digest final en `DIGEST#<fecha>`
11. Marca entradas procesadas en `SOURCE#<slug>` (dedup)
12. Publica métrica custom de coste (tokens consumidos) a CloudWatch

**Schema structured output del LLM:**
```json
{
  "type": "object",
  "properties": {
    "relevant": {"type": "boolean"},
    "impact_level": {"type": "string", "enum": ["menor", "rompe_compatibilidad", "relevante"]},
    "reason": {"type": "string"},
    "summary_es": {"type": "string"}
  },
  "required": ["relevant", "impact_level", "reason", "summary_es"],
  "additionalProperties": false
}
```

### 5.2 `telegram-webhook` (trigger: API Gateway)

1. Valida el secret token de Telegram
2. Si es `callback_query` (pulsación de botón 👍/👎): guarda en `FEEDBACK#<fecha>`
3. Si es 💬 (pedir motivo): responde solicitando texto libre, y asocia el siguiente
   mensaje de texto del usuario a ese item
4. Responde al callback (`answerCallbackQuery`) para que Telegram no muestre "cargando"

### 5.3 `profile-weekly` (trigger: EventBridge semanal)

1. Lee todo `FEEDBACK#<fecha>` de la última semana
2. Pasa los ejemplos al LLM con un prompt de "actualiza este perfil de preferencias"
3. Reescribe `PROFILE#current` como un párrafo compacto (no lista que crece sin límite)

## 6. Criterios de relevancia (system prompt base)

```
Es relevante si trata sobre: AWS (cualquier servicio), gobernanza multi-cuenta,
arquitecturas serverless, Python, AWS CDK, Lambda, DynamoDB, o prácticas de
ingeniería cloud en general.

NO es relevante: marketing, casos de éxito sin contenido técnico, anuncios de
eventos, contenido en otros lenguajes/frameworks sin relación con cloud.
```
Añadir 2-3 few-shot examples (relevante/no relevante) para reducir varianza de criterio.
El perfil de preferencias (`PROFILE#current`) se inyecta como contexto adicional.

## 7. Fiabilidad y observabilidad

- Retry/backoff aislado por fuente (try/except individual en `digest-daily`)
- CloudWatch Alarm sobre métrica de coste (tokens) → SNS → aviso también por Telegram
- Histórico de digests consultable vía `DIGEST#<fecha>`

## 8. Infraestructura CDK (recursos por stack)

- 3 Lambdas: `digest-daily`, `telegram-webhook`, `profile-weekly`
- 1 tabla DynamoDB (single-table)
- 1 EventBridge rule diaria + 1 semanal
- 1 API Gateway (solo endpoint del webhook)
- 1 SNS topic (alertas de coste)
- Secrets Manager: token del bot de Telegram, API key del LLM

## 9. Pendiente / backlog

- Agrupar items por relevancia para proyectos propios (ej. idea-agent) — a definir,
  posiblemente ligado a un futuro proyecto
- Verificar feeds exactos de The New Stack y Ars Technica al implementar
- Definir retención exacta del histórico de digests (TTL o indefinido)

## 10. Siguientes pasos de implementación

1. Registrar bot en BotFather → obtener token, guardarlo en Secrets Manager
2. Estructura de proyecto CDK (stack + carpeta por Lambda)
3. Implementar `digest-daily` (ingesta → dedup → filtro/resumen → entrega)
4. Registrar webhook de Telegram apuntando al API Gateway
5. Implementar `telegram-webhook`
6. Implementar `profile-weekly`
7. Deploy y pruebas end-to-end
