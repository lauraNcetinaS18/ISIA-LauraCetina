# Tasks: Triaje agéntico con respaldo determinista

**Input**: Design documents from `/specs/005-langgraph-triage-agent/`

**Tests**: Incluidas y 100% offline (dobles de `IncidentSemanticSearchPort` y LLM falso).

Estado: todas completadas (`[x]`) y verificadas con `uv run ruff check src/` y
`uv run pytest -v`.

## Phase 1: Dominio y puerto

- [x] T001 Extender `TriageResult` en `src/domain/models.py` con
  `strategy: str = "heuristic"` y `similar_incident_ids: tuple[str, ...] = ()`, conservando
  defaults para compatibilidad con Semanas 1–2.
- [x] T002 Definir `TriageClassifierPort` en `src/application/ports.py`
  (`classify(incident_id: str, raw_text: str) -> TriageResult`), `@runtime_checkable`.

## Phase 2: Adaptador de clasificación

- [x] T003 Crear `src/adapters/outbound/langgraph_triage_agent.py` con
  `RuleBasedTriageClassifier` que envuelve `classify_incident_report` y marca
  `strategy="heuristic"` o `"heuristic_fallback"`.
- [x] T004 Implementar `LangGraphTriageAgent` con `StateGraph`: nodos
  `retrieve_similar_incidents` (consulta `IncidentSemanticSearchPort.search_similar`,
  `only_open=False`, `limit=3`, `min_similarity=0.45`), `reason_triage`
  (`ChatGoogleGenerativeAI.with_structured_output`) y `fallback_rule_based`, con aristas
  condicionales.
- [x] T005 Validar el resultado del LLM contra `SeverityLevel`/`TeamName`; si es inválido,
  ausente la clave o hay error/timeout, caer a `RuleBasedTriageClassifier` con
  `strategy="heuristic_fallback"`.

## Phase 3: Aplicación y fábrica

- [x] T006 Inyectar `triage_classifier: TriageClassifierPort | None = None` en
  `IncidentService.__init__`; usarlo en `triage_incident` y `create_incident`; si es `None`,
  delegar en `classify_incident_report`.
- [x] T007 Actualizar `create_incident_service()` en `factory.py` para inyectar
  `LangGraphTriageAgent` cuando exista `GEMINI_API_KEY` y `RuleBasedTriageClassifier` cuando
  falte.

## Phase 4: Adaptadores primarios

- [x] T008 Extender `TriageResponse` e `IncidentCreatedResponse` en `api/schemas.py` y el
  mapeo en `api/app.py` con `strategy`/`triage_strategy` y `similar_incident_ids`.
- [x] T009 Actualizar `cli.py` (`triage`, `create`) para emitir los campos nuevos.
- [x] T010 Actualizar `mcp_server.py` (`triage_incident`, `create_incident`) con los campos
  nuevos y docstrings verbosos que documenten `strategy`, `similar_incident_ids`, la memoria
  semántica y el fallback.

## Phase 5: Pruebas y compuertas

- [x] T011 Crear `tests/test_spec_005_triage_agent.py` con los 5 escenarios BDD offline y
  paridad directa sobre `mcp_server.py`.
- [x] T012 Ejecutar `uv run ruff check src/` (cero imports de LangGraph/`langchain_*`/MCP en
  domain/application) y `uv run pytest -v` al 100%.
