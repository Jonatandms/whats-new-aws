# Cómo construí mi propio "asistente de noticias AWS" serverless (y por qué no usa ni una sola API key)

Cada mañana me gustaría llegar al trabajo sabiendo qué ha cambiado en el ecosistema AWS
el día anterior — sin perder media hora saltando entre el blog de arquitectura, el
"What's New", dev.to y Hacker News. Antes resolvía esto con un script local + cron +
la API de OpenAI. Funcionaba, pero tenía tres problemas: dependía de mi portátil
encendido, guardaba una API key en texto plano, y no aprendía nada de lo que a mí
realmente me interesaba.

Así que lo rehice desde cero, 100% serverless en AWS, y de paso lo convertí en un
proyecto para practicar algo que últimamente me interesa mucho: diseñar sistemas
donde el LLM es *un componente de infraestructura más*, no una llamada suelta a una
API externa.

El resultado es **AWS News Digest**: recopila novedades técnicas cada día, las filtra
y resume en español con Amazon Bedrock, y me las manda por Telegram. Si le doy 👍/👎
a un item, ese feedback alimenta un perfil de preferencias que se reescribe solo cada
semana.

## La arquitectura

![Arquitectura AWS News Digest](aws-news-digest-architecture.png)

Todo vive en una única stack de AWS CDK (Python), sin servidores que mantener:

- **3 funciones Lambda**, cada una con una responsabilidad clara:
  - `digest-daily` — el pipeline completo: ingesta de feeds RSS, dedup, relevancia,
    resumen y entrega.
  - `telegram-webhook` — recibe los callbacks de los botones 👍/👎/💬.
  - `profile-weekly` — reescribe el perfil de preferencias a partir del feedback
    acumulado.
- **Amazon EventBridge Scheduler** dispara `digest-daily` cada mañana a las 7:00
  (Europe/Madrid) y `profile-weekly` una vez por semana. Sin servidores, sin colas
  que gestionar, sin cron en ningún sitio.
- **DynamoDB, single-table design**, compartida por las tres Lambdas. Una sola tabla
  guarda el dedup por fuente, el kill-switch de configuración, el histórico de
  digests, el feedback y el perfil aprendido — todo con claves `pk`/`sk` bien
  pensadas y TTL donde tiene sentido (dedup) y sin TTL donde no (feedback, que es la
  fuente de verdad para el aprendizaje).
- **Amazon Bedrock**, con dos modelos distintos para dos trabajos distintos: **Titan
  Embeddings** para el dedup semántico (agrupar por similaridad coseno anuncios que
  vienen de fuentes distintas pero hablan de lo mismo) y **Claude vía Converse API**
  para juzgar relevancia y generar el resumen en español, con *structured output*
  (`relevant`, `impact_level`, `summary_es`) para que la salida sea siempre parseable.
- **API Gateway (HTTP API)** expone un único endpoint público — el webhook de
  Telegram — con el resto de la superficie de ataque reducida a cero.
- **SSM Parameter Store (SecureString)** guarda el token del bot y un secret propio
  que valida cada request al webhook.
- **CloudWatch + SNS** vigilan el coste: cada ejecución publica tokens consumidos y
  coste estimado; si un día se dispara por encima del umbral configurado, salta una
  alarma que avisa por email y por el propio bot de Telegram.

## Las tres decisiones que más me gustan

**1. Cero API keys externas.** El acceso al LLM es un permiso IAM del rol de Lambda
sobre Bedrock (`bedrock:InvokeModel`), no un secret que rota, expira o se puede
filtrar en un commit. Es la diferencia entre "gestionar un secreto" y "gestionar una
política". Si mañana quiero cambiar de modelo, cambio un valor de contexto en
`cdk.json` y ajusto el ARN permitido — no hay ninguna key que regenerar.

**2. Aprende, pero no acumula infinito.** El perfil de preferencias no es una lista
de tags que crece sin parar: cada semana, `profile-weekly` lee el feedback de los
últimos 7 días y le pide al LLM que *reescriba* el perfil completo como un párrafo
compacto. Es un resumen que se resume a sí mismo, no un log. Eso evita el problema
clásico de "el contexto crece hasta que ya no cabe" y mantiene el criterio de
relevancia legible y auditable en todo momento.

**3. Falla en silencio, por fuente y por día.** Cada fuente RSS vive en su propio
`try/except` — si Ars Technica cambia su feed y rompe el parseo, el resto del digest
sigue llegando y solo se pierde esa fuente (visible en los logs de CloudWatch). Y si
un día no hay nada relevante que contar, el sistema no me manda un mensaje vacío para
cumplir el expediente: registra un digest vacío internamente y calla. El "modo
silencio" parece un detalle menor, pero es lo que hace que confíe en el bot en vez de
silenciarlo yo a los tres días.

## Lo que me costó más

CloudFormation no puede crear parámetros `SecureString` — es una limitación
documentada de `AWS::SSM::Parameter`. La stack de CDK solo concede el permiso IAM
sobre el *nombre* del parámetro; el valor real (token del bot + secret del webhook)
se crea a mano, una única vez, con `aws ssm put-parameter`. Fue el único paso manual
que no pude eliminar del despliegue, y en retrospectiva tiene sentido: un secreto de
verdad no debería vivir en un template versionado, ni siquiera cifrado.

## Qué sigue

El backlog tiene dos cosas apuntadas: agrupar items por relevancia para alimentar
otro proyecto personal más adelante, y decidir una retención definitiva para el
histórico de digests (ahora mismo no tiene TTL, así que crece para siempre — bien
para auditar qué se envió, pero no gratis eternamente).

Si te ha resultado útil el enfoque, todo el código es de un proyecto personal
(Python 3.12 + AWS CDK), y el diagrama de arquitectura de esta entrada está generado
directamente a partir del stack real, no a mano.
