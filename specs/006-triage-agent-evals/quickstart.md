# Quickstart — Evaluación del agente de triaje

**Feature**: `006-triage-agent-evals` | **Fecha**: 2026-12-10

Guía de ejecución de la suite de evaluación. Requiere `uv` (todos los comandos se ejecutan con
`uv run`). Los comandos asumen la raíz del repositorio como directorio de trabajo.

## 1. Variables de entorno

Copia `.env.example` a `.env` (nunca hagas commit de `.env`) y completa:

```dotenv
DATABASE_URL=postgresql://incidentops:incidentops@localhost:5432/incidentops
EVAL_DATABASE_URL=postgresql://incidentops:incidentops@localhost:5433/incidentops_eval
GEMINI_API_KEY=tu_clave_de_google_ai_studio
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=gemini-embedding-001
GEMINI_JUDGE_MODEL=gemini-2.5-flash
MLFLOW_TRACKING_URI=http://localhost:5000
```

`EVAL_DATABASE_URL` **debe** terminar en `_eval` y **no** puede coincidir ni apuntar al mismo destino
que `DATABASE_URL`; `resolve_eval_database_url()` lo rechaza antes de conectar.

## 2. Infraestructura de evaluación (perfil Docker `eval`)

```powershell
docker compose --profile eval up -d db-eval mlflow
```

- `db-eval`: PostgreSQL + pgvector aislado en `localhost:5433` (base `incidentops_eval`).
- `mlflow`: servidor MLflow 3 en `http://localhost:5000`.
- El perfil `eval` no forma parte del runtime operativo por defecto.

## 3. Sembrar el corpus aislado (opcional)

`evals/run_triage_eval.py` invoca `prepare_eval_environment()` automáticamente; para sembrar/limpiar
manualmente:

```powershell
uv run --env-file .env python -m evals.seed_corpus
```

Siembra los 8 incidentes canónicos (`CANONICAL_IDS`, sin `INC-1006`/`INC-1008`) en `db-eval` como
contexto semántico. No toca `db`.

## 4. Ejecutar la evaluación

```powershell
# Con juez LLM (requiere GEMINI_API_KEY y MLflow arriba)
uv run --env-file .env python -m evals.run_triage_eval

# Solo scorers deterministas, sin juez, en ambas corridas
uv run --env-file .env python -m evals.run_triage_eval --skip-judge
```

Resultado esperado en `incidentops-triage-evals`:

- `triage_heuristic_baseline` (estrategia `heuristic_baseline`).
- `triage_langgraph_agent` (estrategia `langgraph_agent`; `heuristic_fallback` cuenta como
  degradación).
- Métricas: `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy` y, con juez,
  `triage_rationale_quality`. Sin umbral de calidad: la salida es comparativa.

## 5. Consultar resultados

- UI de MLflow: `http://localhost:5000` → experimento `incidentops-triage-evals`.
- Cada corrida expone `run_name`, params (`dataset_size`, `expected_strategy`,
  `expected_agent_strategy`, modelos Gemini, `skip_judge`, ...) y métricas comparables.

## 6. Pruebas offline y compuertas (sin red ni Docker)

```powershell
uv run pytest -v   # en Windows, si falla el trampolín: uv run python -m pytest -v
uv run ruff check src/
```

`tests/test_week4_triage_evals.py` valida dataset, scorers, degradación, juez (construcción sin
invocación), `--skip-judge` y aislamiento de URL, usando dobles en memoria y un LLM falso.
