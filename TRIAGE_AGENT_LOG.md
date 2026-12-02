# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)

**Estudiante(s)**: `Laura Nataly Cetina Siqueira`
**Fecha**: `2026-12-01`
**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-embedding-001`

---

## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

Salidas reales obtenidas vía MCP en una conversación separada de OpenCode (modelo del
host en Gemini, servidor `incidentops` conectado). La columna «Salida `triage_rules.py`
(Heurística)» describe lo que produce el motor determinista; la última columna resume la
`strategy` y los `similar_incident_ids` devueltos por el agente.

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py` (Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | P0 / payments-gateway / Backend-Core | P0 / payments-gateway / Backend-Core | **P0** / payments-gateway / Backend-Core | `langgraph_agent` · `[]` |
| **2** | Checkout caído sin `"502"` | P0 / payments-gateway / Backend-Core | P3 / payments-gateway (falla: no detecta impacto global sin «502») | **P0** / payments-gateway / Backend-Core | `langgraph_agent` · `[]` |
| **3** | Cuenta personal bloqueada `"hoy"` | P2–P3 / Security-IAM (no P0 por «hoy») | P2 / auth-identity / Security-IAM | **P3** / user-authentication / Security-IAM | `langgraph_agent` · `[]` |
| **4** | Fuga entre empresas (`tenant_id`) | P0/P1 / Security-IAM | P1 / security-authz / Security-IAM | **P1** / invoicing-api / Security-IAM | `langgraph_agent` · `[]` |
| **5** | Cobro en carrito (similitud histórica) | P0 / payments-gateway | P0 / payments-gateway | **P0** / payments-gateway / Backend-Core | `langgraph_agent` · `["INC-00006002", "INC-00006001"]` |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | Resultado determinista válido | P0 / payments-gateway | **P0** / payments-gateway / Backend-Core | `heuristic_fallback` · `[]` |

> Observación verificada: el **Caso 2** es la «prueba de fuego» y la pasó. La heurística lo
> clasifica P3 (no encuentra «502» ni términos de outage global); el agente, al razonar por
> impacto («toda la facturación está caída»), lo eleva a **P0** con `strategy="langgraph_agent"`.
> El **Caso 3** no cae en el falso positivo P0 por la palabra «hoy» (da P3, impacto individual).
> El **Caso 4** detecta la fuga entre organizaciones como **P1 de seguridad**, que la regla
> léxica básica no veía. El **Caso 5** demuestra el RAG sobre historial: `similar_incident_ids`
> trae los dos incidentes de pagos previos (`INC-00006002`, `INC-00006001`) como referencia. El
> **Caso 6** confirma la resiliencia: sin clave, degrada a `heuristic_fallback` con resultado
> válido, sin lanzar error.
>
> Nota sobre nomenclatura de `component`: el agente Gemini devuelve a veces nombres descriptivos
> (`user-authentication`, `invoicing-api`) mientras que el baseline usa los canónicos del
> dominio (`auth-identity`, `security-authz`). La severidad y el equipo —lo relevante para el
> enrutamiento— coinciden con lo esperado.

---

## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

El triaje se desacopló detrás de `TriageClassifierPort` (en `src/application/ports.py`), con
dos implementaciones en `src/adapters/outbound/` que devuelven el mismo `TriageResult`:

- `RuleBasedTriageClassifier`: envuelve `classify_incident_report` del dominio (puro,
  determinista) y es el baseline y el respaldo garantizado.
- `LangGraphTriageAgent`: `StateGraph` con tres nodos y un enrutador condicional:
  1. `retrieve_similar_incidents` consulta `IncidentSemanticSearchPort.search_similar(texto,
     limit=3, only_open=False, min_similarity=0.45)` para traer incidentes históricos
     (abiertos y resueltos) como contexto. Si el store falla o está vacío, no aborta.
  2. `reason_triage` razona con Gemini (`ChatGoogleGenerativeAI.with_structured_output`) usando
     los criterios de severidad P0–P3 y los equipos válidos, inspirado por el historial.
  3. `fallback_rule_based` se activa por arista condicional cuando falta `GEMINI_API_KEY`, el
     modelo falla/da timeout, o el resultado queda fuera de los literales válidos
     (`SeverityLevel`, `TeamName`).

`IncidentService` recibe el clasificador de forma opcional; si no se inyecta, delega en el
dominio (compatibilidad con Semanas 1–2). La fábrica `create_incident_service()` inyecta el
agente cuando existe `GEMINI_API_KEY` y el baseline cuando falta. REST (`TriageResponse`,
`IncidentCreatedResponse`), CLI (`triage`) y MCP (`triage_incident`, `create_incident`)
exponen `strategy` y `similar_incident_ids` sin conocer el motor activo. El dominio nunca
importa LangGraph, `langchain_*` ni MCP (verificado con Ruff).

---

## 3. Evidencia de Verificación

1. **MCP como Adaptador Primario Hexagonal**: `src/adapters/inbound/mcp_server.py` se integró
   sobre `IncidentService` como un tercer adaptador primario, al mismo nivel que FastAPI y
   Typer. Cada herramienta `@mcp.tool()` solo valida/serializa y delega en el servicio; no
   reimplementa reglas de severidad, equipo ni duplicados, así que `src/domain/` permanece
   intacto. El transporte `stdio` intercambia tramas JSON-RPC por `stdout`; por eso todo
   diagnóstico va exclusivamente a `sys.stderr` (función `_log`), ya que cualquier `print` a
   `stdout` corrompería el protocolo.

2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: el nodo
   `retrieve_similar_incidents` aporta al Agente de Triaje contexto real del historial
   (incidentes pasados parecidos, abiertos y resueltos) para inspirar `component`,
   `recommended_team` y la clasificación, sin playbooks externos. Se diferencia del patrón
   *Retrieve + Verify* del Agente de Duplicados de la Práctica Guiada: allí la recuperación
   genera candidatos y un nodo LLM decide si son el mismo incidente (verificación binaria);
   aquí la recuperación es solo **contexto** para una clasificación nueva, no una decisión de
   igualdad. Ambos comparten el mismo `IncidentSemanticSearchPort` sobre `pgvector`.

3. **Resiliencia y *Fallback* Determinista**: conservar `RuleBasedTriageClassifier` detrás de
   `TriageClassifierPort` mitiga los riesgos típicos de operar con APIs gratuitas de Gemini:
   agotar la cuota (rate limit), latencia o timeouts, cortes de red, ausencia de
   `GEMINI_API_KEY` en el entorno, y respuestas del modelo fuera de los literales válidos. En
   todos esos casos el triaje sigue respondiendo con un resultado determinista y marca
   `strategy="heuristic_fallback"`, de modo que la disponibilidad operativa no depende de un
   servicio externo.

4. **Orden Causal (`ADR-005` → Constitución → Spec Kit)**: primero se registró la decisión en
   `docs/adr/005-agente-triaje-langgraph-con-fallback.md` (MADR estricto, 2 opciones reales,
   Mermaid estructural) y se subió la constitución a 2.2.0; solo entonces se especificó la
   Feature 005. `/speckit.clarify` fijó ambigüedades clave: los valores exactos de `strategy`,
   el `tuple`→`list` de `similar_incident_ids` (máx. 3), los parámetros de recuperación
   (`only_open=False, limit=3, min_similarity=0.45`), y las condiciones precisas de fallback.
   `/speckit.analyze` validó que el dominio y la aplicación no importan LangGraph/`langchain_*`
   /MCP, que el agente vive en outbound, que los contratos previos no se rompen y que cada
   escenario BDD tiene prueba offline.

### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)

```text
$ uv run ruff check src/
All checks passed!

$ uv run pytest -v
tests/test_spec_001_triage.py ..... (5)                                   PASSED
tests/test_spec_002_summary.py ........ (8)                               PASSED
tests/test_spec_003_lifecycle_sla.py ....................... (23)         PASSED
tests/test_spec_004_runtime_health.py ........................ (24)       PASSED
tests/test_spec_005_triage_agent.py ............. (13)                    PASSED
tests/test_week3_mcp_and_dedup_agent.py ............. (13)                PASSED
======================= 89 passed, 22 warnings in 3.13s =======================
```

Los 13 escenarios de `test_spec_005_triage_agent.py` cubren: triaje agéntico de reporte
parafraseado (P0/payments-gateway), enriquecimiento con incidentes históricos similares,
continuidad ante fallo del store, fallback por ausencia de clave / error del LLM / resultado
fuera de literales, rechazo de entradas vacías, y paridad REST/CLI/MCP. Todas son 100% offline
(doble de `IncidentSemanticSearchPort` y LLM falso determinista, sin red ni Docker).

### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode

El servidor `incidentops` aparece `connected` en `/mcp` con sus herramientas registradas.
Los Casos 1–5 se ejecutaron vía las herramientas MCP `create_incident` y `triage_incident`
en una conversación separada de OpenCode; el Caso 6 se ejecutó por CLI sin `GEMINI_API_KEY`
para forzar el respaldo determinista.

```text
# Caso 1 — create_incident (502 gateway de pagos) — triage_strategy=langgraph_agent
{
  "incident_id": "INC-00006001",
  "title": "Caída crítica de cobros",
  "component": "payments-gateway",
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "rationale": "Caída global de las transacciones con tarjeta debido a errores HTTP 502 en el gateway de pagos.",
  "duplicate_group_key": "payments-gateway:http-502-outage",
  "status": "OPEN",
  "created_at": "2026-12-01T20:27:43.134456",
  "is_duplicate": false,
  "duplicate_of": [],
  "triage_strategy": "langgraph_agent",
  "similar_incident_ids": []
}

# Caso 2 — create_incident (checkout caído SIN "502") — PRUEBA DE FUEGO: P0 agéntico
{
  "incident_id": "INC-00006002",
  "title": "Checkout caído sin palabras clave",
  "component": "payments-gateway",
  "severity": "P0",
  "recommended_team": "Backend-Core",
  "rationale": "La facturacion esta totalmente caída afectando la funcionalidad critica de compras en la tienda web.",
  "duplicate_group_key": "payments-gateway:other",
  "status": "OPEN",
  "created_at": "2026-12-01T20:27:43.146743",
  "is_duplicate": false,
  "duplicate_of": [],
  "triage_strategy": "langgraph_agent",
  "similar_incident_ids": []
}

# Caso 3 — triage_incident (cuenta bloqueada "hoy") — NO cae en falso positivo P0
{
  "incident_id": "INC-00006003",
  "severity": "P3",
  "component": "user-authentication",
  "recommended_team": "Security-IAM",
  "rationale": "Es un bloqueo de cuenta de un único usuario individual tras intentos fallidos, clasificado como incidencia de soporte o seguridad a nivel de cuenta individual.",
  "duplicate_group_key": "infra-certificates:account-locked",
  "strategy": "langgraph_agent",
  "similar_incident_ids": []
}

# Caso 4 — triage_incident (fuga tenant_id) — detecta P1 de seguridad
{
  "incident_id": "INC-00006004",
  "severity": "P1",
  "component": "invoicing-api",
  "recommended_team": "Security-IAM",
  "rationale": "Fuga de datos entre organizaciones debido a un fallo de control de acceso por parametro.",
  "duplicate_group_key": "security-authz:other",
  "strategy": "langgraph_agent",
  "similar_incident_ids": []
}

# Caso 5 — triage_incident (cobro en carrito) — RAG: trae IDs de los casos 1 y 2
{
  "incident_id": "INC-00006005",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "El fallo en el cobro del carrito y checkout afecta la facturación global de los clientes retail de forma crítica, similar a los incidentes históricos de caída total en el gateway de pagos.",
  "duplicate_group_key": "payments-gateway:other",
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-00006002", "INC-00006001"]
}

# Caso 6 — CLI triage SIN GEMINI_API_KEY — strategy=heuristic_fallback (resiliencia)
# $ Remove-Item Env:GEMINI_API_KEY; Remove-Item Env:GOOGLE_GENERATIVE_AI_API_KEY
# $ uv run --no-sync python -m src.adapters.inbound.cli triage --incident-id INC-00006006 \
#     --raw-text "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en todas las transacciones con tarjeta."
{
  "incident_id": "INC-00006006",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "rationale": "Impacto evaluado antes que palabras clave -> severidad=P0, componente=payments-gateway, equipo=Backend-Core, grupo_duplicados=payments-gateway:http-502-outage.",
  "duplicate_group_key": "payments-gateway:http-502-outage",
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}
```
