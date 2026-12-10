# Contratos de evaluación de triaje

**Feature**: `006-triage-agent-evals` | **Fecha**: 2026-12-10

Contratos observables de la capa `evals/`. No modifican contratos de `src/`.

## 1. Dataset dorado (`evals/datasets/triage_golden.json`)

Esquema: [`triage_golden.schema.json`](./triage_golden.schema.json).

- Exactamente 10 casos; distribución `severity` 4 P0 / 2 P1 / 2 P2 / 2 P3; cuatro equipos.
- `inputs = { incident_id, title, raw_text }` (`title` es descriptivo y se ignora al invocar
  `TriageClassifierPort.classify(incident_id, raw_text)`).
- `expectations = { incident_id, severity, recommended_team, expected_agent_strategy, notes? }`;
  `expected_agent_strategy` es `"langgraph_agent"`.
- Sin `incident_id`/`case_id` duplicados. Un dataset inválido aborta antes de ejecutar corridas.

## 2. `predict_fn` (salida de cada corrida)

Firma esperada por `mlflow.genai.evaluate`:

```python
predict_fn(incident_id: str, raw_text: str, title: str | None = None) -> dict
```

`title` se acepta por compatibilidad con la estructura del dataset y se ignora al invocar
`classify(incident_id, raw_text)`.

Devuelve una observación serializada de `TriageResult`:

```python
{
  "incident_id": str,
  "severity": "P0" | "P1" | "P2" | "P3",
  "component": str,
  "recommended_team": "Backend-Core" | "Platform-SRE" | "Data-DBA" | "Security-IAM",
  "rationale": str,
  "strategy": str,
  "duplicate_group_key": str | None,
  "similar_incident_ids": list[str],   # longitud <= 3
}
```

Constructores reales (verificados en `src/adapters/outbound/langgraph_triage_agent.py`):

- Baseline: `RuleBasedTriageClassifier(strategy="heuristic_baseline")`
  → `strategy == "heuristic_baseline"`.
- Agente: `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn))`
  → `strategy == "langgraph_agent"`; si no hay LLM, `heuristic_fallback` (degradación).
- Offline: `LangGraphTriageAgent(semantic_store=FakeSemanticStore(), llm_factory=lambda: FakeLLM(...))`.

## 3. Scorers deterministas

Todos con firma `(outputs: dict, expectations: dict) -> Feedback` (valor `"yes"`/`"no"`).

| Nombre | `yes` cuando |
|---|---|
| `severity_exact_match` | `outputs["severity"] == expectations["severity"]`. |
| `team_exact_match` | `outputs["recommended_team"] == expectations["recommended_team"]`. |
| `domain_contract_and_strategy` | Cumple literales, `rationale` explicativo (>= 20 caracteres), `strategy == expectations["expected_strategy"]` (o `expected_agent_strategy` si no se inyectó), `incident_id` preservado, `duplicate_group_key` nulo o con forma `<component>:<symptom_category>` si está presente, y `similar_incident_ids` <= 3. `heuristic_fallback` ⇒ `no`. |

`expected_strategy` lo inyecta el runner por corrida: `heuristic_baseline` para el baseline
(sobrescribe `expected_agent_strategy`) y `langgraph_agent` para el agente (valor del archivo), por
lo que el mismo dataset sirve para ambas.

## 4. Juez LLM

```python
build_triage_rationale_judge(judge_model: str | None = None)
```

- Nombre: `triage_rationale_quality`.
- Modelo: `f"gemini:/{judge_model or GEMINI_JUDGE_MODEL or 'gemini-2.5-flash'}"`.
- `feedback_value_type=Literal["yes", "no"]`, `generate_rationale_first=True`.
- Instrucciones sobre `{{ inputs }}`, `{{ outputs }}`, `{{ expectations }}`: fundamentación,
  ausencia de alucinaciones y coherencia.
- Se construye sin invocarse en pruebas offline.

## 5. Runner (`evals/run_triage_eval.py`)

- Variables: `MLFLOW_TRACKING_URI` (obligatoria), `EVAL_DATABASE_URL` (obligatoria, termina en
  `_eval`), `GEMINI_API_KEY` (agente/juez reales), `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`,
  `GEMINI_JUDGE_MODEL`.
- CLI: `--skip-judge` (omite el juez en **ambas** corridas sin construir ni invocarlo; no desactiva
  el modelo del agente en la corrida real; las pruebas offline usan un LLM falso).
- `MLFLOW_TRACKING_URI` es obligatoria; se valida antes de cualquier corrida (si falta, error).
- Aislamiento: `prepare_eval_environment()` + `resolve_eval_database_url()` antes de cualquier
  lectura/escritura; URL operativa ⇒ error.
- Experimento: `incidentops-triage-evals`.
- Corridas: `triage_heuristic_baseline` y `triage_langgraph_agent`, cada una con `run_name`,
  params y métricas.
- Scorers por corrida: los tres deterministas; el juez se añade salvo `--skip-judge`.
- Sin umbral de calidad: la salida es un resumen comparativo de métricas.
