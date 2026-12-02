# Feature Specification: Triaje agéntico con respaldo determinista

**Feature Branch**: `005-langgraph-triage-agent`

**Created**: 2026-12-01

**Status**: Draft

**Input**: User description: "Cuando llegue un reporte de incidente (ya sea para triaje directo o para registro completo), queremos que el sistema entienda el problema real incluso si no usa palabras clave literales, consulte incidentes pasados parecidos como referencia de contexto y nunca deje de responder aunque falle el servicio de IA."

## Clarifications

### Session 2026-12-01

- Q: ¿Qué campos nuevos expone el triaje y con qué valores? → A: `strategy: str`
  (`"heuristic"`, `"langgraph_agent"` o `"heuristic_fallback"`) y `similar_incident_ids`
  (lista de hasta 3 IDs de referencia). En el dominio es `tuple[str, ...]`, convertida a lista
  en JSON.
- Q: ¿Cómo se usa la recuperación semántica? → A: Antes de clasificar, el agente consulta
  `IncidentSemanticSearchPort.search_similar(texto, limit=3, only_open=False,
  min_similarity=0.45)` sobre todo el historial (abiertos y resueltos). Si está vacía o falla,
  el agente sigue clasificando con el texto del reporte sin abortar.
- Q: ¿Cuándo se activa el fallback determinista? → A: Si falta `GEMINI_API_KEY`, el proveedor
  da error/timeout, o el grafo produce un resultado fuera de los literales válidos
  (`SeverityLevel`, `TeamName`), se invoca `RuleBasedTriageClassifier`
  (`classify_incident_report`) y se retorna `strategy="heuristic_fallback"`.
- Q: ¿Se mantiene la validación de entradas? → A: Sí; `incident_id` o `raw_text` vacíos o solo
  espacios se rechazan (HTTP 422 en REST, exit 1 en CLI, error controlado en MCP) antes de
  invocar al agente o al almacenamiento.
- Q: ¿Se rompe la compatibilidad de la Semana 2 y la Práctica Guiada? → A: No; sin
  clasificador inyectado, `IncidentService` sigue usando `classify_incident_report` y los
  contratos previos siguen funcionando. `strategy` por defecto es `"heuristic"`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Triaje de un reporte parafraseado (Priority: P1)

Como operador, quiero que un reporte descrito sin palabras clave literales se clasifique por
su impacto real, para no depender de que el usuario escriba «502» o «urgente».

**Acceptance Scenarios**:

1. **Given** un reporte «Los usuarios no logran finalizar compras con tarjeta en el checkout;
   toda la facturación está caída» (sin «502» ni «urgente»), **When** se solicita el triaje,
   **Then** se clasifica `severity="P0"`, `component="payments-gateway"`,
   `recommended_team="Backend-Core"` y `strategy="langgraph_agent"`.

### User Story 2 - Enriquecimiento con incidentes históricos similares (Priority: P2)

Como analista, quiero que el triaje use incidentes pasados parecidos como referencia, para que
la clasificación sea coherente con el historial.

**Acceptance Scenarios**:

1. **Given** que existen incidentes previos similares en el índice semántico, **When** se
   clasifica un nuevo reporte equivalente, **Then** la herramienta de recuperación los consulta
   y `similar_incident_ids` contiene sus IDs (máximo 3), coherentes con la clasificación.

### User Story 3 - Fallback automático ante fallo o ausencia de credenciales (Priority: P1)

Como responsable de operación, quiero que el triaje nunca deje de responder, para mantener el
servicio disponible aunque falle la IA.

**Acceptance Scenarios**:

1. **Given** que `GEMINI_API_KEY` está ausente o el modelo falla/da timeout, **When** se
   solicita el triaje, **Then** la clasificación degrada silenciosamente a
   `RuleBasedTriageClassifier`, retorna un resultado válido y `strategy="heuristic_fallback"`.
2. **Given** que el grafo produce una severidad o equipo fuera de los literales válidos,
   **When** se valida el resultado, **Then** se descarta y se usa el fallback determinista.

### User Story 4 - Rechazo de entradas vacías o inválidas (Priority: P2)

Como sistema, debo rechazar entradas en blanco antes de invocar al agente o al
almacenamiento, para no gastar cuota ni persistir basura.

**Acceptance Scenarios**:

1. **Given** un `incident_id` o `raw_text` vacío o solo espacios, **When** se solicita el
   triaje o la creación, **Then** se rechaza con HTTP 422 (REST), exit 1 (CLI) o error
   controlado (MCP), sin invocar al agente.

### User Story 5 - Paridad multi-adaptador (REST, CLI y MCP) (Priority: P1)

Como integrador, quiero el mismo comportamiento de triaje por los tres canales, para no tener
diagnósticos divergentes.

**Acceptance Scenarios**:

1. **Given** el mismo reporte, **When** se invoca `POST /api/v1/incidents/triage`, la CLI
   `triage` y las herramientas MCP `triage_incident` y `create_incident`, **Then** todos
   delegan en el mismo `IncidentService` y exponen `strategy` y `similar_incident_ids`.

### Edge Cases

- Búsqueda semántica vacía o caída: el agente clasifica igual con el texto, sin abortar.
- Resultado del LLM fuera de literales válidos: se descarta y se usa el fallback determinista.
- `GEMINI_API_KEY` ausente: el servicio usa el baseline determinista; nunca lanza 500 por ello.
- Compatibilidad: los contratos de las Semanas 1–2 y de la Práctica Guiada siguen pasando sin
  cambios; `strategy` por defecto `"heuristic"`.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El triaje DEBE clasificar por impacto real incluso sin palabras clave literales,
  usando un agente de IA cuando esté disponible.
- **FR-002**: `TriageResult` DEBE incluir `strategy: str = "heuristic"` y
  `similar_incident_ids: tuple[str, ...] = ()`, serializados como lista en JSON (máximo 3 IDs).
- **FR-003**: Antes de clasificar, el agente DEBE consultar
  `IncidentSemanticSearchPort.search_similar(texto, limit=3, only_open=False,
  min_similarity=0.45)` como contexto. Si está vacía o falla, DEBE continuar clasificando.
- **FR-004**: Ante ausencia de `GEMINI_API_KEY`, error/timeout del modelo o resultado fuera de
  literales válidos, el agente DEBE invocar `RuleBasedTriageClassifier` y retornar
  `strategy="heuristic_fallback"`.
- **FR-005**: El clasificador agéntico DEBE residir en `src/adapters/outbound/` e implementar
  `TriageClassifierPort`; `src/domain/` y `src/application/` NO DEBEN importar LangGraph,
  `langchain_*` ni MCP.
- **FR-006**: `IncidentService` DEBE aceptar `triage_classifier: TriageClassifierPort | None`;
  si es `None`, delega en `classify_incident_report` (compatibilidad). Tanto `triage_incident`
  como `create_incident` DEBEN usar el clasificador.
- **FR-007**: Entradas `incident_id`/`raw_text` vacías o en blanco DEBEN rechazarse con HTTP
  422 (REST), exit 1 (CLI) o error controlado (MCP), antes de invocar al agente.
- **FR-008**: REST (`TriageResponse`, `IncidentCreatedResponse`), CLI y MCP (`triage_incident`,
  `create_incident`) DEBEN exponer `strategy` y `similar_incident_ids`.
- **FR-009**: La fábrica DEBE inyectar `LangGraphTriageAgent` cuando exista `GEMINI_API_KEY` y
  `RuleBasedTriageClassifier` cuando falte.
- **FR-010**: Las pruebas del agente DEBEN ser 100% offline con un doble de
  `IncidentSemanticSearchPort` y un LLM falso determinista, sin red ni Docker.

### Non-Functional Requirements

- **NFR-001**: La frontera hexagonal permanece intacta: el dominio y la aplicación no importan
  drivers, frameworks ni SDKs de LLM.
- **NFR-002**: El triaje DEBE responder siempre; el fallback garantiza disponibilidad
  determinista sin red ni cuota de LLM.
- **NFR-003**: Cero regresiones en los contratos de H001–H004 ni en la Práctica Guiada.

## Success Criteria *(mandatory)*

- **SC-001**: El reporte parafraseado del escenario 1 se clasifica P0/payments-gateway con
  `strategy="langgraph_agent"` cuando el agente está activo.
- **SC-002**: El 100% de los fallos de IA (sin clave, error, timeout o resultado inválido)
  degrada a `heuristic_fallback` con resultado válido, sin errores 500.
- **SC-003**: El 100% de los escenarios de aceptación tiene prueba offline que pasa.
- **SC-004**: Cero regresiones: la suite completa de H001–H004 y de la Práctica Guiada sigue
  pasando.
