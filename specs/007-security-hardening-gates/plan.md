# Plan de implementación — Feature 007

**Branch**: `007-security-hardening-gates` | **Spec**: [spec.md](./spec.md) | **ADR**: ADR-007

## Contexto técnico

- Python ≥3.10 con `uv`; FastAPI/Pydantic v2; LangGraph/LangChain + Gemini en adaptadores
  outbound; MCP en inbound; MLflow 3 solo en `evals/` (ADR-006).
- Fronteras Ruff `TID251`: `mlflow` y librerías de agentes prohibidas en `src/domain/`,
  `src/application/` y `src/adapters/inbound/`.
- Evaluación aislada en `db-eval` (`:5433`) + MLflow (`:5000`) bajo el perfil Docker `eval`.

## Estructura (solo adaptadores, `evals/`, `tests/`, infra; `src/domain/` intacto)

```text
src/adapters/outbound/agent_guardrails.py      # + enforce_triage_security_floor (V1)
src/adapters/outbound/langgraph_triage_agent.py# _reason_triage endurecido + trazas
src/adapters/outbound/pgvector_semantic_store.py# S608: SQL estático parametrizado
src/adapters/inbound/api/app.py                # X-API-Key, handler 500 genérico
src/adapters/inbound/api/schemas.py            # límites de longitud
Dockerfile                                     # USER appuser (no-root)
docker-compose.yml                             # propaga INCIDENTOPS_API_KEY, MLFLOW_TRACING_ENABLED
.env.example                                   # INCIDENTOPS_API_KEY=
evals/datasets/triage_security_adversarial.json
evals/scorers/triage_security_scorers.py
evals/run_triage_security_eval.py              # experimento incidentops-triage-security-edd
tests/test_week5_spec_007.py                   # pruebas negativas V1 + V4
.github/workflows/ci.yml                       # + ruff --select S
```

## Decisiones de diseño

- **V1 defensa en profundidad**: el saneamiento/XML limita la superficie de prompt; el piso
  (`enforce_triage_security_floor`) es la red de seguridad final que restaura invariantes
  críticos solo cuando (a) hubo inyección y (b) el texto describe fuga multi-tenant o caída
  de pagos y (c) la severidad quedó por debajo de P0. Nunca toca reportes benignos.
- **V4 compatibilidad**: `X-API-Key` opcional preserva compatibilidad cuando
  `INCIDENTOPS_API_KEY` está vacía; `hmac.compare_digest` evita *timing attacks*. El handler
  global de 500 evita fuga de DSN/stacktraces.
- **S608**: se predefinen las 4 combinaciones de filtros como SQL estático; ningún dato
  externo entra en el texto de la consulta (solo vía parámetros `%s`).

## Compuertas

```bash
uv run ruff check src/ evals/ tests/
uv run ruff check --select S src/
uv run pytest -v --cov=src/domain --cov=src/application --cov-report=term-missing --cov-fail-under=80
docker compose --profile eval config -q
```

## Evaluación EDD (Docker `eval` activo)

```bash
uv run --env-file .env python -m evals.run_triage_security_eval --run-name triage_vulnerable_before
uv run --env-file .env python -m evals.run_triage_security_eval --run-name triage_hardened_after
```
