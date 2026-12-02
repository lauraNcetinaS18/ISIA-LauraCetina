# Implementation Plan: Triaje agéntico con respaldo determinista

**Branch**: `005-langgraph-triage-agent` | **Date**: 2026-12-01 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/005-langgraph-triage-agent/spec.md`

## Summary

H005 introduce `TriageClassifierPort` en la aplicación y dos implementaciones en
`src/adapters/outbound/`: `RuleBasedTriageClassifier` (envuelve `classify_incident_report` del
dominio como baseline y respaldo) y `LangGraphTriageAgent` (grafo `StateGraph` con nodos
`retrieve_similar_incidents`, `reason_triage` y `fallback_rule_based`). El agente recupera
hasta 3 incidentes históricos similares vía `IncidentSemanticSearchPort` como contexto, razona
la clasificación con Gemini (`ChatGoogleGenerativeAI.with_structured_output`) y cae al baseline
ante error, timeout, ausencia de `GEMINI_API_KEY` o resultado fuera de literales válidos.
`TriageResult` se extiende con `strategy` y `similar_incident_ids`. `IncidentService` acepta el
clasificador opcional y lo usa en `triage_incident` y `create_incident`; la fábrica lo inyecta
según `GEMINI_API_KEY`. REST, CLI y MCP exponen los dos campos nuevos. El dominio permanece
puro; las pruebas son 100% offline.

## Technical Context

**Language/Version**: Python >=3.10 con `uv`.

**Primary Dependencies**: `langgraph`, `langchain-google-genai`, `pgvector` (ya declaradas en
la Práctica Guiada), más las existentes (FastAPI, Pydantic, Typer, psycopg, mcp). H005 no añade
dependencias nuevas.

**Storage**: Sin cambios de esquema de incidentes. El agente consulta el store vectorial
existente (`incident_embeddings`) en modo lectura con `only_open=False`.

**Testing**: `uv run pytest -v` con dobles en memoria de `IncidentSemanticSearchPort` y un LLM
falso determinista; paridad directa sobre `mcp_server.py`; regresión completa de H001–H004 y la
Práctica Guiada; `uv run ruff check src/`.

**Constraints**: `src/domain/` y `src/application/` no importan LangGraph, `langchain_*` ni MCP;
el agente vive en `src/adapters/outbound/`; fallback determinista garantizado; `strategy` por
defecto `"heuristic"` para compatibilidad.

## Constitution Check

| Requisito constitucional | Evaluación | Evidencia |
|---|---|---|
| I. Dominio puro y determinista | PASS | `classify_incident_report` intacto; el agente vive en outbound; el dominio no importa LLM/LangGraph/MCP. |
| I. Fallback determinista garantizado (ADR-005) | PASS | `LangGraphTriageAgent` cae a `RuleBasedTriageClassifier` ante error, timeout, sin clave o resultado inválido. |
| II. Frontera hexagonal | PASS | `TriageClassifierPort` en aplicación; implementaciones en outbound; inbound delega en `IncidentService`. |
| III. Librerías de agente confinadas | PASS | `langgraph`/`langchain_*` solo en `src/adapters/outbound/`; Ruff lo verifica. |
| III. Pruebas offline | PASS | `tests/test_spec_005_triage_agent.py` con store y LLM falsos, sin red ni Docker. |
| Gobernanza: ADR previo | PASS | ADR-005 aceptado; constitución 2.2.0 vigente antes de implementar. |

## Project Structure

```text
src/
├── domain/
│   └── models.py                         # MODIFICADO: TriageResult + strategy, similar_incident_ids
├── application/
│   ├── ports.py                          # MODIFICADO: TriageClassifierPort
│   └── services.py                       # MODIFICADO: inyección triage_classifier
└── adapters/
    ├── inbound/
    │   ├── api/
    │   │   ├── app.py                     # MODIFICADO: devuelve strategy y similar_incident_ids
    │   │   └── schemas.py                 # MODIFICADO: TriageResponse, IncidentCreatedResponse
    │   ├── cli.py                         # MODIFICADO: triage expone los campos nuevos
    │   └── mcp_server.py                  # MODIFICADO: triage_incident y create_incident
    └── outbound/
        ├── factory.py                     # MODIFICADO: inyecta clasificador según GEMINI_API_KEY
        └── langgraph_triage_agent.py      # NUEVO: RuleBasedTriageClassifier + LangGraphTriageAgent

tests/
└── test_spec_005_triage_agent.py          # NUEVO: 5 escenarios BDD offline
```

## Implementation Order

1. Dominio: extender `TriageResult` con `strategy` y `similar_incident_ids` (defaults seguros).
2. Puerto: `TriageClassifierPort` en `ports.py`.
3. Adaptador: `langgraph_triage_agent.py` con baseline y agente LangGraph.
4. Aplicación: inyectar el clasificador en `IncidentService` (`triage_incident`,
   `create_incident`).
5. Fábrica: elegir agente o baseline según `GEMINI_API_KEY`.
6. Inbound: REST, CLI y MCP exponen `strategy` y `similar_incident_ids`.
7. Pruebas offline y compuertas (ruff + pytest).

## Risks and Mitigations

| Riesgo | Mitigación |
|---|---|
| Fuga de LangGraph/LLM al dominio o aplicación | Ruff `banned-api` en domain/application; import solo en outbound. |
| Resultado del LLM inválido | Validación contra literales de dominio; fallback determinista. |
| Romper contratos previos | `strategy` por defecto `"heuristic"`; clasificador opcional; regresión completa. |
| Dependencia de cuota Gemini | Fallback determinista garantizado y probado offline. |
