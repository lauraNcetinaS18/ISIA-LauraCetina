# Implementation Plan: Evaluación cuantitativa del agente de triaje

**Branch**: `006-triage-agent-evals` | **Date**: 2026-12-10 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/006-triage-agent-evals/spec.md`

## Summary

H006 añade una suite de evaluación **fuera de `src/`** que compara, sobre un conjunto dorado de
diez casos, el baseline determinista `RuleBasedTriageClassifier` frente al agente
`LangGraphTriageAgent`, usando MLflow 3. Se reutiliza la infraestructura de la Práctica Guiada de
Semana 4 (`evals/seed_corpus.py`, aislamiento `db-eval`, patrón de scorers y runner) y los
contratos públicos de `TriageClassifierPort` / `TriageResult`. La evaluación registra dos
corridas independientes (`triage_heuristic_baseline` y `triage_langgraph_agent`) en el experimento
`incidentops-triage-evals`, con tres scorers deterministas
(`severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy`) y un juez LLM
(`triage_rationale_quality` parametrizado por `GEMINI_JUDGE_MODEL`). El juez es opcional con
`--skip-judge`. No se modifica ningún archivo de `src/`; la estrategia `heuristic_baseline` se
configura al construir el clasificador desde `evals/`.

## Technical Context

**Language/Version**: Python >=3.10 gestionado con `uv` (ejecución siempre con `uv run`).

**Primary Dependencies**: `mlflow>=3.14.0` (ya declarada), `langgraph` y `langchain-google-genai`
(vía los adaptadores existentes), `pydantic>=2`, `psycopg[binary]`, `pytest`. H006 no añade
dependencias nuevas.

**Storage**: PostgreSQL + pgvector aislado en `db-eval` (`incidentops_eval`, `localhost:5433`) para
la recuperación semántica del agente y la siembra de contexto; backend de MLflow (SQLite del
servicio `mlflow`) para corridas, métricas, parámetros y traces. Nunca se toca `db`
(`incidentops`).

**Testing**: `uv run pytest -v` con pruebas 100% offline en `tests/test_week4_triage_evals.py`
(dobles de `IncidentSemanticSearchPort`, LLM falso y datos locales); sin red, Gemini, Docker ni
MLflow Server. Compuerta `uv run ruff check src/` sin cambios (no se toca `src/`).

**Target Platform**: Desarrollo local Windows/Linux con `uv`; corridas reales bajo el perfil Docker
`eval` de `docker-compose.yml` (`db-eval` + `mlflow`, `ghcr.io/mlflow/mlflow:v3.18.0`).

**Project Type**: Proyecto único con arquitectura hexagonal; la evaluación vive en `evals/`, fuera
del núcleo.

**Performance Goals**: N/A. Volumen fijo de 10 casos × 2 corridas; el objetivo es reproducibilidad y
comparabilidad, no throughput.

**Constraints**:
- `src/` **no se modifica**; toda normalización vive en `evals/`.
- Prohibido importar internos de `src/`; se consumen superficies públicas de los adaptadores.
- Aislamiento estricto: `EVAL_DATABASE_URL` debe terminar en `_eval` y no coincidir con
  `DATABASE_URL` (validado por `resolve_eval_database_url()`).
- MLflow solo en `evals/` y `tests/`; Ruff `TID251` lo prohíbe en `src/domain/`,
  `src/application/` y `src/adapters/inbound/` mediante `banned-api` en el `ruff.toml` de cada
  directorio (sin cambios).
- `--skip-judge` omite solo al juez (sin construir ni invocarlo); el agente puede seguir usando
  Gemini en la corrida real. `duplicate_group_key` es opcional (nulo permitido).
- Sin umbral de calidad: la evaluación es comparativa y detecta degradaciones.

**Scale/Scope**: 10 casos dorados (4 P0, 2 P1, 2 P2, 2 P3; cuatro equipos), 2 corridas,
3 scorers deterministas + 1 juez opcional.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Requisito constitucional | Evaluación | Evidencia |
|---|---|---|
| I. Núcleo determinista único en `src/domain/` | PASS | No se modifica `src/`; se reutiliza `classify_incident_report` a través de `RuleBasedTriageClassifier`. |
| I. Fallback determinista (ADR-005) | PASS | El baseline se ejecuta como referencia; `heuristic_fallback` se puntúa como incumplimiento, no como éxito. |
| II. Arquitectura Hexagonal estricta | PASS | `evals/` consume `TriageClassifierPort`, `LangGraphTriageAgent`, `RuleBasedTriageClassifier` y `PgVectorIncidentSemanticStore`; no importa internos de dominio/aplicación. |
| III. <code>uv</code> y compuertas de calidad | PASS | Todo se ejecuta con `uv run`; se mantiene `uv run pytest -v` y `uv run ruff check src/`. |
| III. BDD y pruebas por criterio | PASS | Escenarios en `spec.md`; cada uno con prueba offline en `tests/test_week4_triage_evals.py`. |
| IV. Evaluación solo en `evals/` | PASS | Archivos nuevos en `evals/` y `tests/`; cero cambios en `src/`. |
| IV. MLflow prohibido en el núcleo (TID251) | PASS | `banned-api "mlflow"` en `src/domain/ruff.toml`, `src/application/ruff.toml` y `src/adapters/inbound/ruff.toml`; `grep` confirma cero imports de `mlflow` en `src/` y `uv run ruff check src/` pasa. |
| IV. Perfil Docker `eval` con `db-eval` + MLflow | PASS | Se reutiliza `docker-compose.yml` (servicios `db-eval` y `mlflow`, perfil `eval`). |
| IV. Prohibido tocar la base operativa | PASS | `prepare_eval_environment()` y `resolve_eval_database_url()` rechazan URL operativa antes de conectar. |
| IV. Scorers deterministas + LLM-as-a-Judge obligatorios | PASS | Tres scorers deterministas + `triage_rationale_quality` vía `make_judge`; `--skip-judge` solo omite el juez. |
| IV. Pruebas de evaluación 100% offline | PASS | Dobles en memoria + LLM falso; construcción del juez sin invocarlo. |
| III. Código/docstrings/salida en español | PASS | Se preserva el estilo del repositorio. |
| Gobernanza: ADR previo | PASS | ADR-006 aceptado; constitución 2.3.0 vigente antes de implementar. |

**Resultado**: sin violaciones. `Complexity Tracking` queda vacío.

## Project Structure

### Documentation (this feature)

```text
specs/006-triage-agent-evals/
├── plan.md              # Este archivo
├── research.md          # Fase 0: decisiones e investigación
├── data-model.md        # Fase 1: entidades y validaciones
├── quickstart.md        # Fase 1: ejecución real y offline
├── contracts/
│   ├── triage_golden.schema.json   # Esquema del dataset dorado
│   └── eval-contracts.md           # Contratos de predict_fn, scorers, juez y runner
├── checklists/
│   └── requirements.md  # Ya generado (16/16)
└── tasks.md             # Fase 2 (/speckit.tasks, NO se crea aquí)
```

### Source Code (repository root)

Solo se añaden archivos en `evals/` y `tests/`; **ningún archivo de `src/` cambia**.

```text
evals/
├── datasets/
│   └── triage_golden.json          # NUEVO: 10 casos dorados (4/2/2/2, 4 equipos)
├── scorers/
│   ├── __init__.py                 # MODIFICADO: exporta los scorers de triaje
│   └── triage_scorers.py           # NUEVO: 3 scorers deterministas + juez
├── run_triage_eval.py              # NUEVO: runner de 2 corridas en MLflow 3
└── seed_corpus.py                  # REUTILIZADO sin cambios

tests/
└── test_week4_triage_evals.py      # NUEVO: pruebas offline

# Sin cambios:
src/                                # Intacto (Ruff TID251 vigente)
docker-compose.yml                  # Perfil eval reutilizado
```

**Structure Decision**: Proyecto único hexagonal. La evaluación se mantiene en `evals/`, consumiendo
solo superficies públicas de `src/adapters/outbound/`; `tests/` aloja las pruebas offline de la
suite. No se crean capas nuevas ni se modifica el núcleo.

## Grounding de código real (corrección de nombres)

> **Corrección importante**: el constructor real es `RuleBasedTriageClassifier(strategy=...)`, **no**
> `strategy_name=`. El parámetro declarado en
> `src/adapters/outbound/langgraph_triage_agent.py:34` es `strategy`. Para el baseline se debe usar
> `RuleBasedTriageClassifier(strategy="heuristic_baseline")`; así `TriageResult.strategy` reporta
> exactamente `heuristic_baseline` sin tocar `src/`.

Instanciación real (verificada en el código):

- **Baseline**: `RuleBasedTriageClassifier(strategy="heuristic_baseline")`
  (`__init__(self, strategy: str = STRATEGY_HEURISTIC)`).
- **Agente**: `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn))`
  (`__init__(self, semantic_store: IncidentSemanticSearchPort | None = None, llm_factory: Any | None = None)`).
  Para pruebas offline: `LangGraphTriageAgent(semantic_store=FakeSemanticStore(), llm_factory=lambda: FakeLLM(...))`.
- **Contrato común**: `TriageClassifierPort.classify(incident_id: str, raw_text: str) -> TriageResult`.
- **Instanciación del agente en runtime real**: si no hay `GEMINI_API_KEY` ni `llm_factory`, el
  agente cae a `heuristic_fallback`; el scorer de contrato lo marca como incumplimiento.

## Implementation Order

1. **Dataset** `evals/datasets/triage_golden.json`: 10 casos curados por impacto real
   (4 P0 / 2 P1 / 2 P2 / 2 P3, cuatro equipos), con `incident_id`, `title` y `raw_text` en
   `inputs`, y `severity`/`recommended_team`/`expected_agent_strategy` explícitos en
   `expectations`. `title` es descriptivo y se ignora al clasificar. No se derivan del baseline.
2. **Scorers** `evals/scorers/triage_scorers.py`: `severity_exact_match`, `team_exact_match`,
   `domain_contract_and_strategy` y `build_triage_rationale_judge()`; exportar en
   `evals/scorers/__init__.py`.
3. **Runner** `evals/run_triage_eval.py`: `load_triage_dataset()` (valida 10/4-2-2-2/4 equipos),
   inyección de `expected_strategy` por corrida, `make_baseline_predict_fn()`,
   `make_agent_predict_fn(eval_dsn)`, `build_scorers(skip_judge)`, dos corridas y resumen
   comparativo; `--skip-judge`; `MLFLOW_TRACKING_URI` obligatoria.
4. **Pruebas offline** `tests/test_week4_triage_evals.py`: dataset, scorers (yes/no), contrato,
   degradación, juez sin red, `--skip-judge` y aislamiento de URL.
5. **Compuertas**: `uv run pytest -v` y `uv run ruff check src/`.

## Risks and Mitigations

| Riesgo | Mitigación |
|---|---|
| Usar `strategy_name=` (nombre inexistente) | Se usa el parámetro real `strategy=`; documentado arriba y en `research.md`. |
| El agente degrada a `heuristic_fallback` sin credenciales | El scorer `domain_contract_and_strategy` lo marca `no`; el runner registra `GEMINI_MODEL` en params. |
| Fuga a la base operativa | `prepare_eval_environment()` + `resolve_eval_database_url()` rechazan URL no `_eval` o igual a `DATABASE_URL`. |
| Import de MLflow en el núcleo | MLflow solo en `evals/`/`tests/`; `uv run ruff check src/` como compuerta. |
| Distribución dorada inconsistente | `load_triage_dataset()` valida 10 casos, 4/2/2/2 y cuatro equipos antes de ejecutar. |
| Juez no disponible | `--skip-judge` ejecuta solo los deterministas; el juez se construye sin invocarse en pruebas. |
