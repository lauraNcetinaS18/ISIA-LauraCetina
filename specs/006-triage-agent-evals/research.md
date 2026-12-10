# Fase 0 — Investigación y decisiones técnicas

**Feature**: `006-triage-agent-evals` | **Fecha**: 2026-12-10

Este documento resuelve las incógnitas técnicas del plan inspeccionando el código real de
Semana 3/4 y la infraestructura existente. No se inventan clases, métodos ni contratos.

## D1. Instanciación real del baseline (corrección de nombre)

- **Decisión**: usar `RuleBasedTriageClassifier(strategy="heuristic_baseline")`.
- **Evidencia**: `src/adapters/outbound/langgraph_triage_agent.py:34` declara
  `def __init__(self, strategy: str = STRATEGY_HEURISTIC) -> None`. `classify()` copia
  `strategy=self._strategy` en el `TriageResult` (`:37-50`).
- **Corrección**: la instrucción original mencionaba `strategy_name="heuristic_baseline"`; ese
  parámetro **no existe**. Usar `strategy=` es lo único que produce
  `TriageResult.strategy == "heuristic_baseline"` sin modificar `src/`.
- **Rationale**: la constitución (Principio IV) exige que toda normalización viva en `evals/`; este
  parámetro ya existe y no cambia el comportamiento determinista, solo la etiqueta de estrategia.

## D2. Instanciación real del agente

- **Decisión**: `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn))`.
- **Evidencia**: `src/adapters/outbound/langgraph_triage_agent.py:90-98` declara
  `__init__(self, semantic_store: IncidentSemanticSearchPort | None = None, llm_factory: Any | None = None)`.
  El grafo recupera contexto con `semantic_store.search_similar(...)` y razona con
  `llm_factory`/`GEMINI_API_KEY`; si no hay LLM, cae a `heuristic_fallback` (`:147-193`).
- **Pruebas offline**: `LangGraphTriageAgent(semantic_store=FakeSemanticStore(), llm_factory=lambda: FakeLLM(decision))`,
  donde `FakeLLM.invoke(prompt)` devuelve un objeto/dict con `severity`, `component`,
  `recommended_team`, `rationale`. Así `strategy == "langgraph_agent"` sin red.
- **Runtime real**: inyectar `PgVectorIncidentSemanticStore(dsn=eval_dsn)`; requiere
  `GEMINI_API_KEY` para no degradar a `heuristic_fallback`.

## D3. Contrato común de clasificación

- **Decisión**: ambos predict_fn invocan `classify(incident_id, raw_text)` vía `TriageClassifierPort`.
- **Evidencia**: `src/application/ports.py:118-132` define
  `TriageClassifierPort.classify(self, incident_id: str, raw_text: str) -> TriageResult`;
  coinciden `RuleBasedTriageClassifier.classify` y `LangGraphTriageAgent.classify`.
- **Consecuencia**: los `inputs` del dataset dorado son `{incident_id, title, raw_text}`; `title`
  es descriptivo y no se pasa a `classify`, mientras que `predict_fn` lo acepta como argumento
  opcional y lo ignora.

## D4. Salida serializable para MLflow

- **Decisión**: convertir `TriageResult` a `dict` con `severity`, `recommended_team`, `component`,
  `rationale`, `strategy`, `incident_id`, `duplicate_group_key`, `similar_incident_ids`.
- **Evidencia**: `TriageResult` (`src/domain/models.py`) contiene esos campos; `similar_incident_ids`
  es tupla y se serializa a lista (patrón de `evals/run_dedup_eval.py:69-81`).
- **Rationale**: permite que los scorers comparen `outputs` contra `expectations` sin acoplarse a
  dataclasses.

## D5. Estrategia esperada por corrida sin duplicar el dataset

- **Decisión**: cada caso declara `expectations.expected_agent_strategy = "langgraph_agent"`; el
  runner carga el dataset una vez e inyecta `expected_strategy` en una copia de `expectations` por
  corrida: `heuristic_baseline` para el baseline (sobrescribe el valor del archivo) y
  `langgraph_agent` para el agente (usa el valor del archivo).
- **Evidencia**: `evals/run_dedup_eval.py` usa una única `data` para dos corridas y guardaba la
  estrategia esperada en `expectations` (`dedup_golden.json` → `expected_agent_strategy`). Aquí la
  estrategia del baseline cambia por corrida, por lo que se inyecta por ejecución.
- **Rationale**: mantiene un solo `triage_golden.json` con la convención de datasets anteriores y
  evita duplicar expectativas.

## D6. Reutilización del corpus aislado

- **Decisión**: llamar `prepare_eval_environment()` una vez antes de las dos corridas.
- **Evidencia**: `evals/seed_corpus.py:263-273` valida `EVAL_DATABASE_URL`, crea repositorio y
  `PgVectorIncidentSemanticStore`, limpia y siembra los 8 canónicos (`CANONICAL_IDS`, excluye
  `INC-1006`/`INC-1008`).
- **Consecuencia**: los 8 incidentes sembrados sirven de contexto semántico; los 10 casos dorados
  son consultas independientes. `resolve_eval_database_url()` rechaza URL operativa (`:114-157`).

## D7. Patrón de scorers y juez

- **Decisión**: replicar `evals/scorers/dedup_scorers.py`: decorador `@scorer`, `Feedback` de
  `mlflow.entities`, `make_judge` de `mlflow.genai.judges`.
- **Evidencia**: `dedup_scorers.py:18-50` (scorer yes/no), `:103-126` (juez con
  `feedback_value_type=Literal["yes","no"]`, `generate_rationale_first=True`,
  `model=f"gemini:/{model_name}"`).
- **Juez**: `build_triage_rationale_judge(judge_model=None)` → nombre `triage_rationale_quality`,
  modelo `GEMINI_JUDGE_MODEL` (default `gemini-2.5-flash`); evalúa fundamentación, ausencia de
  alucinaciones y coherencia usando `{{ inputs }}`, `{{ outputs }}`, `{{ expectations }}`.

## D8. Pruebas offline

- **Decisión**: pruebas en `tests/test_week4_triage_evals.py` sin red/Docker/MLflow Server.
- **Evidencia**: `tests/conftest.py:12-26` elimina credenciales Gemini (autouse); el patrón de
  dobles está en `tests/test_week4_dedup_evals.py` (`FakeRepo`, `FakeSemanticStore`, construcción
  del juez sin invocar).
- **Rationale**: cumple Principio IV y NFR-004 sin costo ni dependencias externas.

## D9. Distribución del conjunto dorado

- **Decisión**: 10 casos con expectativas curadas por impacto real: 4 P0, 2 P1, 2 P2, 2 P3, cubriendo
  los cuatro equipos; sin derivar del baseline.
- **Evidencia**: `uv run python -m src.domain.triage_rules` sobre los 10 incidentes de muestra
  produce baseline 2/2/4/2 (P0 1001/1006; P1 1005/1007; P2 1002/1003/1008/1009; P3 1004/1010).
- **Consecuencia**: la distribución dorada 4/2/2/2 difiere del baseline en varios casos; esa
  diferencia es intencional (el objetivo es exponer desacuerdos por impacto real). La curación debe
  justificar cada etiqueta por impacto, no copiar la salida del baseline. El validador del runner
  exige la distribución y la cobertura de equipos, pero no fija etiquetas por `incident_id`.

## D10. Sin cambios en `src/`

- **Decisión**: no modificar `src/`; toda la lógica nueva y cualquier normalización viven en `evals/`.
- **Evidencia**: constitución 2.3.0, Principio IV y Restricciones técnicas; Ruff `TID251` prohíbe
  MLflow en `src/domain/`, `src/application/`, `src/adapters/inbound/`.
- **Verificación**: `uv run ruff check src/` sin cambios y `uv run pytest -v`.
