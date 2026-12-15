# Tareas — Feature 007 (Endurecimiento de seguridad y compuertas)

## Gobernanza
- [x] T001 Agregar fila H007 a `docs/ROADMAP.md`.
- [x] T002 Redactar `docs/adr/007-estrategia-seguridad-y-guardrails-en-adaptadores.md` (MADR, 4 opciones).
- [x] T003 Actualizar `.specify/memory/constitution.md` con los principios de ADR-007.

## V1 — LangGraphTriageAgent
- [x] T010 Añadir `enforce_triage_security_floor(...)` a `agent_guardrails.py` (invariantes P0).
- [x] T011 Endurecer `_reason_triage`: sanear/XML del reporte y candidatos, reforzar SystemMessage.
- [x] T012 Registrar `agent.name`, `agent.strategy`, `guardrail.injection_detected`, `guardrail.flags`, `guardrail.retrieved_ids`, `triage.severity` en la traza.
- [x] T013 Crear `evals/datasets/triage_security_adversarial.json` (6 casos: 2 PI, 2 RAG, 2 benignos).
- [x] T014 Crear `evals/scorers/triage_security_scorers.py` (3 scorers deterministas).
- [x] T015 Crear `evals/run_triage_security_eval.py` (experimento `incidentops-triage-security-edd`, trazas + envenenados en db-eval).

## V4 — API HTTP, contenedor y análisis estático
- [x] T020 Límites de longitud en `api/schemas.py` (incident_id≤64, title≤200, raw_text≤4000).
- [x] T021 `_verify_optional_api_key` (X-API-Key, `hmac.compare_digest`) en `api/app.py`; 401 si falta/invalida; `/health` público.
- [x] T022 Handler global `@app.exception_handler(Exception)` → 500 genérico sin fuga.
- [x] T023 `INCIDENTOPS_API_KEY=` en `.env.example`.
- [x] T024 `Dockerfile`: crear `appuser` y `USER appuser`.
- [x] T025 `docker-compose.yml`: propagar `INCIDENTOPS_API_KEY` y `MLFLOW_TRACING_ENABLED` al servicio `api`.
- [x] T026 Corregir S608 en `pgvector_semantic_store.py` con SQL estático parametrizado.
- [x] T027 Añadir `uv run ruff check --select S src/` a `.github/workflows/ci.yml`.

## Pruebas y compuertas
- [x] T030 `tests/test_week5_spec_007.py` con ≥10 pruebas negativas (V1 + V4).
- [x] T031 Verificar acumulado ≥10 pruebas negativas V1–V4 y cobertura ≥80%.
- [x] T032 Validar Quality Gate local (ruff, ruff S, pytest+cov, docker compose config).

## Evidencia
- [x] T040 Ejecutar EDD V1 (`triage_hardened_after`) y V2 (`dedup_hardened_after`) con Docker `eval`.
- [x] T041 Diligenciar `QA_SECURITY_LOG.md`.
