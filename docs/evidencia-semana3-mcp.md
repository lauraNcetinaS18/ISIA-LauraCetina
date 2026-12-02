# Evidencia — Semana 3: Adaptador MCP, pgvector y agente LangGraph de duplicados

Ejecución en vivo del Bloque 2.4 de la práctica guiada, usando exclusivamente las
herramientas MCP del servidor `incidentops` desde OpenCode, con el modelo del host en
Gemini (Free Tier). Entorno: PostgreSQL + `pgvector/pgvector:pg16` en Docker Compose,
embeddings `gemini-embedding-001` (768 dimensiones) y verificador LLM Gemini.

- **Fecha de ejecución**: 2026-12-01 (timestamps `19:37` en las respuestas).
- **DATABASE_URL**: `postgresql://incidentops:…@localhost:5432/incidentops`.
- **Detector activo**: `LangGraphDuplicateDetector` (agente), no la heurística.
- **Store semántico**: `PgVectorIncidentSemanticStore`.

## Prompt ejecutado en OpenCode

```text
Usa exclusivamente las herramientas MCP de `incidentops`. Ejecuta los 4 pasos en orden y
muéstrame la respuesta JSON COMPLETA de cada uno:

1. create_incident con incident_id="INC-00003201", title="Error 502 en pasarela de pagos",
   raw_text="URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."
2. create_incident con incident_id="INC-00003202", title="Fallo al finalizar compra en checkout",
   raw_text="Los clientes reportan que no pueden completar compras con tarjeta en la tienda web desde hace 10 minutos."
3. create_incident con incident_id="INC-00003203", title="Saturación de tokens JWT en Redis",
   raw_text="El gateway de pagos responde normal, pero el caché Redis de sesiones está rechazando tokens JWT por memoria llena."
4. search_similar_incidents con query="no pasan los pagos con tarjeta en checkout"
```

> Nota: los identificadores de la guía (`INC-3201`…) se ajustaron al patrón de dominio
> `INC-[0-9a-f]{8}` exigido desde la Semana 2, de ahí `INC-00003201`…`INC-00003203`.

## Respuestas completas de las herramientas MCP

### 1. `create_incident` → INC-00003201

```json
{
  "incident_id": "INC-00003201",
  "title": "Error 502 en pasarela de pagos",
  "component": "payments-gateway",
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "rationale": "Impacto evaluado antes que palabras clave -> severidad=P0, componente=payments-gateway, equipo=Backend-Core, grupo_duplicados=payments-gateway:http-502-outage.",
  "duplicate_group_key": "payments-gateway:http-502-outage",
  "status": "OPEN",
  "created_at": "2026-12-01T19:37:04.385995",
  "is_duplicate": false,
  "duplicate_of": []
}
```

### 2. `create_incident` → INC-00003202

```json
{
  "incident_id": "INC-00003202",
  "title": "Fallo al finalizar compra en checkout",
  "component": "payments-gateway",
  "severity": "P3",
  "recommended_team": "Backend-Core",
  "rationale": "Impacto evaluado antes que palabras clave -> severidad=P3, componente=payments-gateway, equipo=Backend-Core, grupo_duplicados=payments-gateway:other.",
  "duplicate_group_key": "payments-gateway:other",
  "status": "OPEN",
  "created_at": "2026-12-01T19:37:05.324897",
  "is_duplicate": true,
  "duplicate_of": [
    "INC-00003201"
  ]
}
```

### 3. `create_incident` → INC-00003203

```json
{
  "incident_id": "INC-00003203",
  "title": "Saturación de tokens JWT en Redis",
  "component": "payments-gateway",
  "severity": "P3",
  "recommended_team": "Backend-Core",
  "rationale": "Impacto evaluado antes que palabras clave -> severidad=P3, componente=payments-gateway, equipo=Backend-Core, grupo_duplicados=payments-gateway:other.",
  "duplicate_group_key": "payments-gateway:other",
  "status": "OPEN",
  "created_at": "2026-12-01T19:37:07.101032",
  "is_duplicate": false,
  "duplicate_of": []
}
```

### 4. `search_similar_incidents(query="no pasan los pagos con tarjeta en checkout")`

```json
{
  "query": "no pasan los pagos con tarjeta en checkout",
  "count": 3,
  "matches": [
    {
      "incident_id": "INC-00003202",
      "title": "Fallo al finalizar compra en checkout",
      "component": "payments-gateway",
      "status": "OPEN",
      "similarity_score": 0.83755,
      "snippet": "Los clientes reportan que no pueden completar compras con tarjeta en la tienda web desde hace 10 minutos."
    },
    {
      "incident_id": "INC-00003201",
      "title": "Error 502 en pasarela de pagos",
      "component": "payments-gateway",
      "status": "OPEN",
      "similarity_score": 0.73878,
      "snippet": "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."
    },
    {
      "incident_id": "INC-00003203",
      "title": "Saturación de tokens JWT en Redis",
      "component": "payments-gateway",
      "status": "OPEN",
      "similarity_score": 0.645443,
      "snippet": "El gateway de pagos responde normal, pero el caché Redis de sesiones está rechazando tokens JWT por memoria llena."
    }
  ]
}
```

## Análisis de los tres comportamientos demostrados

1. **Detección del falso negativo de la heurística (INC-00003202).** El segundo incidente
   obtuvo `duplicate_group_key = payments-gateway:other`, distinta de la del primero
   (`payments-gateway:http-502-outage`). La heurística por igualdad de clave nunca los
   habría emparejado, porque el texto no menciona "502" ni "pasarela". Aun así salió
   `is_duplicate: true` con `duplicate_of: ["INC-00003201"]`: el agente LangGraph recuperó
   el candidato por similitud semántica y el verificador LLM confirmó que comparten causa
   raíz (fallo de pagos con tarjeta en el checkout). Este es el falso negativo que el
   Bloque 1.3 dejaba sin resolver.

2. **Rechazo del falso positivo semántico (INC-00003203).** El incidente de Redis/JWT tiene
   similitud coseno 0.645 con la consulta y comparte el componente aparente
   `payments-gateway`, pero salió `is_duplicate: false`. El verificador LLM determinó que su
   causa raíz (memoria de Redis rechazando tokens de sesión) es distinta de un fallo de
   cobros. Un umbral de similitud puro lo habría marcado como duplicado por error.

3. **Búsqueda semántica real con pgvector (paso 4).** `search_similar_incidents` devolvió los
   tres incidentes ordenados por `similarity_score` descendente (0.838 checkout, 0.739 el
   502, 0.645 Redis), calculado con embeddings `gemini-embedding-001` e índice HNSW coseno.
   El orden confirma que el motor vectorial distingue los dos incidentes de pagos del de
   Redis.

## Límite observado (enganche para el trabajo autónomo)

Los tres incidentes recibieron `component = payments-gateway`, `recommended_team =
Backend-Core` y `duplicate_group_key = payments-gateway:other` o `:http-502-outage` según
reglas literales `if/elif` de `src/domain/triage_rules.py`. La detección de duplicados ya es
semántica, pero la **clasificación** (severidad, componente, equipo) sigue siendo heurística
léxica. Por eso INC-00003202 e INC-00003203, siendo problemas distintos, comparten
`payments-gateway:other`. Mejorar ese motor de clasificación es el objetivo del trabajo
autónomo de la Semana 3.

## Verificación offline asociada

- `uv run ruff check src/` → `All checks passed!`
- `uv run pytest` → `76 passed` (incluye `tests/test_week3_mcp_and_dedup_agent.py`, con
  store semántico y LLM falsos deterministas, sin Docker ni red).
