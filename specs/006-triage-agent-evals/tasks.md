---
description: "Task list — Evaluación cuantitativa del agente de triaje"
---

# Tasks: Evaluación cuantitativa del agente de triaje

**Input**: Documentos de diseño en `/specs/006-triage-agent-evals/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`

**Tests**: **Obligatorias** — FR-011 y NFR-004 exigen pruebas automatizadas 100% offline.

**Organization**: Tareas agrupadas por historia de usuario para implementación y verificación independientes.

## Format: `[ID] [P?] [Story] Descripción`

- **[P]**: paralelizable (archivo distinto, sin dependencia de tarea incompleta)
- **[Story]**: historia de usuario (US1…US6); ausente en Setup, Foundational y Polish
- Cada tarea incluye ruta de archivo exacta y referencia a requisitos (`FR-###`, `SC-###`, `US#`) y, cuando aplica, a `data-model.md` / `contracts/`.

## Path Conventions

- Evaluación en `evals/` (datasets, scorers, runner); pruebas en `tests/`.
- **No se modifica `src/`** (constitución, Principio IV; Ruff `TID251`).

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: confirmar prerrequisitos y crear esqueletos compartidos.

- [ ] T001 Verificar prerrequisitos de evaluación: que `docker-compose.yml` defina `db-eval` y `mlflow` bajo el perfil `eval`; que `.env.example` declare `EVAL_DATABASE_URL`, `MLFLOW_TRACKING_URI`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`, `GEMINI_JUDGE_MODEL`; y que `evals/seed_corpus.py` exponga `prepare_eval_environment()` y `resolve_eval_database_url()`. Verificar con `docker compose --profile eval config` y lectura de `.env.example` / `evals/seed_corpus.py` (FR-010, NFR-007).
- [ ] T002 [P] Crear esqueleto del módulo de scorers en `evals/scorers/triage_scorers.py` con imports (`scorer`, `Feedback`, `make_judge`), constantes de dominio (`SEVERITIES`, `TEAMS`, `DUPLICATE_KEY_REGEX = r"^[a-z0-9-]+:[a-z0-9-]+$"`, `MIN_RATIONALE_CHARS = 20`) y helper `_feedback(yes: bool, rationale: str) -> Feedback`. Sin lógica de scorers aún (FR-004…FR-007).
- [ ] T003 [P] Crear esqueleto del runner en `evals/run_triage_eval.py` con `DATASET_PATH = Path("evals/datasets/triage_golden.json")`, `EXPERIMENT_NAME = "incidentops-triage-evals"`, `BASELINE_RUN_NAME = "triage_heuristic_baseline"`, `AGENT_RUN_NAME = "triage_langgraph_agent"`, imports y `def main() -> None` como stub. Depende de T001 (FR-008).

**Checkpoint**: estructura lista; aún sin lógica funcional.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: conjunto dorado y su validador, compartidos por todas las historias.

**⚠️ CRITICAL**: ninguna historia puede completarse sin dataset válido.

- [ ] T004 [P] Crear el conjunto dorado `evals/datasets/triage_golden.json` con exactamente 10 casos curados por impacto real (4 P0, 2 P1, 2 P2, 2 P3; cubrir los 4 equipos), **sin derivar del baseline** (sobre la muestra, el baseline da 2/2/4/2; ver `research.md` D9). Usar campos de `data-model.md`: `Caso dorado.case_id` (`TRIAGE-NN`), `Caso dorado.category`, `Caso dorado.inputs.incident_id`, `Caso dorado.inputs.title`, `Caso dorado.inputs.raw_text`, `Caso dorado.expectations.incident_id`, `Caso dorado.expectations.severity`, `Caso dorado.expectations.recommended_team`, `Caso dorado.expectations.expected_agent_strategy` (`langgraph_agent`), `Caso dorado.expectations.notes`. Tomar textos de `data/sample_incidents.json` (solo lectura) y de los Casos 2/4/5 de Semana 3 (`TRIAGE_AGENT_LOG.md`). Depende de T001 (FR-001, SC-001).
- [ ] T005 Implementar `load_triage_dataset()` en `evals/run_triage_eval.py` con validaciones de `data-model.md` (`Caso dorado` invariantes): exactamente 10 filas; distribución 4 P0 / 2 P1 / 2 P2 / 2 P3; cobertura de los 4 equipos; `Caso dorado.case_id` e `Caso dorado.inputs.incident_id` únicos; todos los campos obligatorios no vacíos (incluidos `inputs.title` y `expectations.expected_agent_strategy == "langgraph_agent"`); `Caso dorado.expectations.incident_id == Caso dorado.inputs.incident_id`. Abortar con mensaje claro antes de ejecutar. Depende de T003, T004 (FR-001, SC-001, ESCENARIO 1).
- [ ] T006 [P] Prueba offline del dataset en `tests/test_week4_triage_evals.py`: cargar con `load_triage_dataset()`, validar 10 casos, distribución 4/2/2/2, 4 equipos, unicidad, `expected_agent_strategy` y rechazo de datasets inválidos (vacío, 9 filas, distribución errónea, `incident_id` duplicado). Sin red/Docker/MLflow. Depende de T005 (FR-001, FR-011, SC-001).

**Checkpoint**: dataset cargado y validado; base lista para puntuar.

---

## Phase 3: User Story 1 - Comparar exactitud de severidad y equipo (Priority: P1) 🎯 MVP

**Goal**: dos corridas comparables (`triage_heuristic_baseline` y `triage_langgraph_agent`) con métricas de severidad y equipo sobre los mismos 10 casos.

**Independent Test**: ejecutar la suite y verificar que cada corrida reporta `severity_exact_match` y `team_exact_match` sobre los 10 casos.

- [ ] T007 [US1] Implementar `_triage_result_to_output(result: TriageResult) -> dict` en `evals/run_triage_eval.py`, serializando los campos de `data-model.md` (`Observación de triaje.incident_id`, `.severity`, `.component`, `.recommended_team`, `.rationale`, `.strategy`, `.duplicate_group_key`, `.similar_incident_ids` como lista). Depende de T003 (FR-003).
- [ ] T008 [US1] Implementar `make_baseline_predict_fn()` en `evals/run_triage_eval.py` usando `RuleBasedTriageClassifier(strategy="heuristic_baseline")` (parámetro real `strategy`, **no** `strategy_name`) y `_triage_result_to_output`; la firma es `predict_fn(incident_id, raw_text, title=None)` y `title` se ignora. Depende de T007 (FR-002, SC-002).
- [ ] T009 [US1] Implementar `make_agent_predict_fn(eval_dsn: str)` en `evals/run_triage_eval.py` usando `LangGraphTriageAgent(semantic_store=PgVectorIncidentSemanticStore(dsn=eval_dsn))` y `_triage_result_to_output`; la firma es `predict_fn(incident_id, raw_text, title=None)` y `title` se ignora. Depende de T007 (FR-003, SC-002).
- [ ] T010 [US1] Implementar `severity_exact_match(outputs, expectations) -> Feedback` en `evals/scorers/triage_scorers.py`: `yes` solo si `outputs["severity"] == expectations["severity"]`; `Feedback` binario de `data-model.md` (`Puntuación`). Depende de T002 (FR-004, US1).
- [ ] T011 [US1] Implementar `team_exact_match(outputs, expectations) -> Feedback` en `evals/scorers/triage_scorers.py`: `yes` solo si `outputs["recommended_team"] == expectations["recommended_team"]`. Mismo archivo que T010 (secuencial). Depende de T010 (FR-005, US1).
- [ ] T012 [US1] Exportar `severity_exact_match` y `team_exact_match` en `evals/scorers/__init__.py`. Depende de T010, T011 (FR-004, FR-005).
- [ ] T013 [US1] Implementar la orquestación de dos corridas en `main()` de `evals/run_triage_eval.py`: validar `MLFLOW_TRACKING_URI` (obligatoria; abortar si falta), cargar dataset, inyectar `expected_strategy` en copia de `expectations` por corrida (`heuristic_baseline` para el baseline, sobrescribiendo el valor; `expected_agent_strategy` del archivo para el agente), arrancar `prepare_eval_environment()`, fijar `EXPERIMENT_NAME`, y ejecutar `mlflow.genai.evaluate` dos veces con `BASELINE_RUN_NAME`/`AGENT_RUN_NAME` y los scorers de severidad y equipo. Depende de T005, T008, T009, T012 (FR-008, SC-002, SC-007, US1).
- [ ] T014 [US1] Pruebas offline en `tests/test_week4_triage_evals.py`: `severity_exact_match`/`team_exact_match` aciertan y fallan; `make_baseline_predict_fn()` produce `strategy == "heuristic_baseline"` y acepta `title`; `make_agent_predict_fn()` con `FakeSemanticStore` + `FakeLLM` produce `strategy == "langgraph_agent"` y dict con todos los campos, aceptando `title`. Sin créditos ni red. Depende de T008–T013 (FR-004, FR-005, FR-011, SC-002).

**Checkpoint**: MVP funcional — exactitud de severidad y equipo comparable.

---

## Phase 4: User Story 2 - Verificar contrato y estrategia del agente (Priority: P1)

**Goal**: el scorer `domain_contract_and_strategy` valida literales, justificación, estrategia, `incident_id`, `duplicate_group_key` y similitud.

**Independent Test**: ejecutar la corrida del agente y comprobar, caso por caso, cumplimiento de contrato y estrategia esperada.

- [ ] T015 [US2] Implementar `domain_contract_and_strategy(outputs, expectations) -> Feedback` en `evals/scorers/triage_scorers.py` con **todas** las reglas de `data-model.md` (`Observación de triaje.severity`, `.recommended_team`, `.rationale`, `.strategy`, `.incident_id`, `.duplicate_group_key`, `.similar_incident_ids`): literales válidos, `rationale` no vacío y ≥ 20 caracteres, `strategy == expectations["expected_strategy"]` (o `expectations.get("expected_agent_strategy")` si no se inyectó), `incident_id` preservado, `duplicate_group_key` nulo **o** conforme a `DUPLICATE_KEY_REGEX` si está presente, ≤ 3 similares; `heuristic_fallback` ⇒ `no`. Depende de T002 (FR-006, SC-003).
- [ ] T016 [US2] Exportar `domain_contract_and_strategy` en `evals/scorers/__init__.py`. Depende de T015 (FR-006).
- [ ] T017 [US2] Conectar el scorer de contrato en ambas corridas dentro de `main()` de `evals/run_triage_eval.py`. Depende de T013, T015, T016 (FR-006, SC-003).
- [ ] T018 [US2] Pruebas offline en `tests/test_week4_triage_evals.py`: `yes` para salida válida; `no` para literal inválido, `rationale` corto/vacío, `strategy` distinto, `heuristic_fallback`, `incident_id` alterado, `duplicate_group_key` inválida y > 3 similares. Depende de T015 (FR-006, FR-011, SC-003).

**Checkpoint**: contrato y estrategia verificados independientemente.

---

## Phase 5: User Story 5 - Garantizar el aislamiento de la base operativa (Priority: P1)

**Goal**: ambas corridas usan solo `db-eval` (`incidentops_eval`); una URL operativa se rechaza antes de conectar.

**Independent Test**: ejecutar la evaluación y verificar que toda conexión apunta a la base de evaluación y que una URL operativa es rechazada antes de escribir.

- [ ] T019 [US5] Asegurar y propagar el aislamiento en `main()` de `evals/run_triage_eval.py`: obtener el DSN con `resolve_eval_database_url()` (ya invocado por `prepare_eval_environment()`) **antes** de cualquier conexión, confirmar que una URL operativa se rechaza (nombre sin sufijo `_eval`, esquema no PostgreSQL o mismo destino que `DATABASE_URL`) y propagar el DSN aislado a `make_agent_predict_fn()`. Depende de T013 (FR-010, NFR-003, SC-005, ESCENARIO 9).
- [ ] T020 [US5] Pruebas offline en `tests/test_week4_triage_evals.py` con `monkeypatch`: `EVAL_DATABASE_URL` operativa ⇒ error antes de conectar; ausente ⇒ error; válida `_eval` ⇒ `prepare_eval_environment()` invocado con DSN aislado. Depende de T019 (FR-010, FR-011, SC-005).

**Checkpoint**: aislamiento verificado; cero acceso a la base operativa.

---

## Phase 6: User Story 3 - Evaluar la calidad de la justificación técnica (Priority: P2)

**Goal**: juez `triage_rationale_quality` binario con explicación, aplicado a ambas corridas, configurable por `GEMINI_JUDGE_MODEL`.

**Independent Test**: ejecutar la corrida con juez y verificar `yes`/`no` con explicación por caso.

- [ ] T021 [US3] Implementar `build_triage_rationale_judge(judge_model: str | None = None)` en `evals/scorers/triage_scorers.py` con `make_judge`: nombre `triage_rationale_quality`, modelo `f"gemini:/{judge_model or GEMINI_JUDGE_MODEL or 'gemini-2.5-flash'}"`, `feedback_value_type=Literal["yes","no"]`, `generate_rationale_first=True`, instrucciones sobre `{{ inputs }}`, `{{ outputs }}`, `{{ expectations }}` (fundamentación, ausencia de alucinaciones, coherencia); produce `Puntuación` binaria de `data-model.md` (`Puntuación`/`triage_rationale_quality`). Depende de T002 (FR-007, SC-004).
- [ ] T022 [US3] Exportar `build_triage_rationale_judge` en `evals/scorers/__init__.py`. Depende de T021 (FR-007).
- [ ] T023 [US3] Añadir el juez a ambas corridas en `main()` de `evals/run_triage_eval.py` (salvo `--skip-judge`) y registrar el parámetro `gemini_judge_model`; si el juez está habilitado y falla (modelo no disponible) abortar con mensaje claro sin tocar la base operativa. Depende de T013, T021, T022 (FR-007, SC-004).
- [ ] T024 [US3] Prueba offline en `tests/test_week4_triage_evals.py`: `build_triage_rationale_judge()` se construye **sin invocarse**, con nombre, modelo (`GEMINI_JUDGE_MODEL`/default) y tipo binario correctos, e instrucciones que referencian inputs/outputs/expectations. Depende de T021 (FR-007, FR-011, SC-004).

**Checkpoint**: juez opcional y auditable, construible offline.

---

## Phase 7: User Story 4 - Ejecutar evaluaciones deterministas sin juez (Priority: P2)

**Goal**: `--skip-judge` ejecuta solo los tres scorers deterministas en ambas corridas.

**Independent Test**: ejecutar sin juez y comprobar que solo se producen severidad, equipo y contrato.

- [ ] T025 [US4] Implementar `--skip-judge` en el CLI de `evals/run_triage_eval.py` y el helper `build_scorers(skip_judge: bool, judge_model: str | None)`: con `True` devuelve solo los tres deterministas **sin construir ni invocar al juez**; con `False` añade el juez. Aclaración: `--skip-judge` no desactiva el modelo del agente en la corrida real; las pruebas offline usan un LLM falso, por lo que no hay llamadas a Gemini. Depende de T023 (FR-009, SC-004).
- [ ] T026 [US4] Prueba offline en `tests/test_week4_triage_evals.py`: `build_scorers(skip_judge=True)` devuelve exactamente 3 scorers deterministas y no construye juez; `build_scorers(skip_judge=False)` devuelve 4. Depende de T025 (FR-009, FR-011, SC-004).

**Checkpoint**: iteración determinista sin proveedor externo.

---

## Phase 8: User Story 6 - Consultar y comparar resultados registrados (Priority: P3)

**Goal**: ambas corridas quedan identificables y comparables en `incidentops-triage-evals` por métricas y parámetros.

**Independent Test**: abrir el experimento y verificar dos corridas identificables y comparables.

- [ ] T027 [US6] En `evals/run_triage_eval.py`, registrar por corrida `run_name`, params (`dataset_size`, `dataset_path`, `expected_strategy`, `expected_agent_strategy`, `skip_judge`, `gemini_model`, `gemini_embedding_model`, `gemini_judge_model`), artefactos (salidas por caso) e imprimir un resumen comparativo de métricas por corrida (`data-model.md`: `Corrida de evaluación`, `Experimento de evaluación`). Depende de T013, T025 (FR-008, FR-012, SC-007).
- [ ] T028 [US6] Prueba offline y documentación de comparabilidad: en `tests/test_week4_triage_evals.py`, con un doble/monkeypatch de `mlflow` (sin servidor), verificar que se registran dos corridas (`triage_heuristic_baseline`/`triage_langgraph_agent`) con sus params y métricas; actualizar `specs/006-triage-agent-evals/quickstart.md` con el experimento y las dos corridas si los comandos reales difieren. Depende de T027 (FR-011, FR-012, SC-007, ESCENARIO 10).

**Checkpoint**: resultados consultables y comparables.

---

## Phase 9: Polish & Cross-Cutting Concerns

**Purpose**: compuertas de calidad y ejecución real end-to-end.

- [ ] T029 Ejecutar `uv run ruff check src/` y confirmar 0 errores (sin cambios en `src/`; `TID251` limpio) (constitución II/IV).
- [ ] T030 Ejecutar `uv run pytest -v` y confirmar que toda la suite offline pasa sin red, Gemini, Docker ni MLflow Server (si el trampolín de consola falla en Windows, usar `uv run python -m pytest -v`) (FR-011, SC-006, NFR-004).
- [ ] T031 Ejecutar la evaluación determinista real: `docker compose --profile eval up -d db-eval mlflow`; `uv run --env-file .env python -m evals.seed_corpus`; `uv run --env-file .env python -m evals.run_triage_eval --skip-judge`. Verificar en MLflow (`http://localhost:5000`) las corridas `triage_heuristic_baseline` y `triage_langgraph_agent` con severidad, equipo y contrato, y sin puntuación de juez (FR-008, FR-009, FR-012, SC-002, SC-003, SC-007).
- [ ] T032 Ejecutar la evaluación real con juez: `uv run --env-file .env python -m evals.run_triage_eval`. Verificar `triage_rationale_quality` (`yes`/`no` con explicación) en ambas corridas y registrar `gemini_judge_model` (FR-007, SC-004).
- [ ] T033 Revisar las corridas en MLflow y registrar observaciones (diferencias baseline vs agente, degradaciones `heuristic_fallback`, métricas comparables) en las notas de la corrida o en el resumen de consola; confirmar cero lecturas/escrituras a la base operativa (FR-010, SC-005, SC-007, SC-008).
- [ ] T034 Documentar en `specs/006-triage-agent-evals/quickstart.md` la cadencia de auditoría humana del juez y el registro de comparación/recalibración (NFR-005, constitución IV).

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: sin dependencias; comienza de inmediato.
- **Foundational (Phase 2)**: depende de Setup; **bloquea** todas las historias (dataset + validador).
- **User Stories (Phase 3–8)**: dependen de Foundational.
- **Polish (Phase 9)**: depende de las historias deseadas completas.

### User Story Dependencies (reales, por archivos compartidos)

- **US1 (P1, Phase 3)**: base del pipeline; sin dependencias de otras historias.
- **US2 (P1, Phase 4)**: depende de US1 (runner `main()` y `expected_strategy`).
- **US5 (P1, Phase 5)**: depende de US1 (punto de entrada del runner).
- **US3 (P2, Phase 6)**: depende de US1 (conexión del juez en el runner).
- **US4 (P2, Phase 7)**: depende de US3 (`build_scorers` incluye el juez).
- **US6 (P3, Phase 8)**: depende de US1 y US4 (params/summary y `skip_judge`).

> `evals/scorers/triage_scorers.py` y `evals/run_triage_eval.py` son archivos únicos; las tareas
> que los editan **no** son paralelizables entre sí aunque pertenezcan a historias distintas.

### Within Each Story

- Tests (si aplica) → implementación → verificación del checkpoint.
- Serializador → predict_fns → scorers → wiring en runner → pruebas.

### Parallel Opportunities

- Tras T001: **T002, T003, T004** en paralelo (archivos distintos).
- Dentro de US1: T010 (scorer) puede avanzar en paralelo con T008/T009 (runner) tras T007.
- Las tareas de prueba comparten `tests/test_week4_triage_evals.py` → secuenciales entre sí.
- US2/US5/US3/US4/US6 se ejecutan en serie por prioridad (P1→P1→P1→P2→P2→P3) y por compartir runner/scorers.

### Parallel Example (Setup)

```text
# Tras T001, lanzar en paralelo:
Task: "Crear evals/scorers/triage_scorers.py (T002)"
Task: "Crear evals/run_triage_eval.py esqueleto (T003)"
Task: "Crear evals/datasets/triage_golden.json (T004)"
```

---

## Implementation Strategy

### MVP First (User Story 1)

1. Setup (T001–T003).
2. Foundational (T004–T006).
3. US1 (T007–T014).
4. **STOP y VALIDAR**: dos corridas con severidad y equipo comparables.
5. Luego US2 → US5 → US3 → US4 → US6.

### Incremental Delivery

- Tras US1: exactitud de severidad/equipo.
- +US2: contrato y estrategia.
- +US5: aislamiento verificado.
- +US3/+US4: juez opcional y modo determinista.
- +US6: comparabilidad en MLflow.
- Polish: Ruff, pytest y evaluación real.

---

## Notes

- No se modifica `src/`; toda normalización vive en `evals/` (constitución, Principio IV).
- `inputs.title` es descriptivo: `predict_fn(incident_id, raw_text, title=None)` lo acepta y lo ignora; `classify` solo recibe `(incident_id, raw_text)`.
- `expectations.expected_agent_strategy` es `langgraph_agent`; el runner inyecta `expected_strategy` por corrida (`heuristic_baseline` para el baseline) para reutilizar un solo dataset.
- Usar el parámetro real `strategy=` en `RuleBasedTriageClassifier` (`strategy_name=` no existe).
- `heuristic_fallback` se puntúa como incumplimiento, nunca como éxito.
- `duplicate_group_key` puede ser nulo; si está presente debe cumplir `<component>:<symptom_category>`.
- `--skip-judge` omite al juez (sin construir ni invocar); no elimina las llamadas del agente en la corrida real.
- Código, docstrings y salida de consola en español (NFR-006).
- Marcar cada tarea con `[x]` al completarla y verificar su criterio antes de avanzar.
