# Tasks: Persistencia PostgreSQL y runtime en contenedores

**Input**: Design documents from `/specs/004-postgres-container-runtime/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`

**Tests**: Incluidas. La especificación exige pruebas de aceptación (FR-018, SC-009) y el usuario
solicitó `tests/test_spec_004_runtime_health.py`; las pruebas PostgreSQL son opt-in.

**Organization**: Tareas agrupadas por historia de usuario para permitir implementación y prueba
independientes.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Puede ejecutarse en paralelo (archivos distintos, sin dependencias pendientes).
- **[Story]**: Historia de usuario a la que pertenece la tarea (`US1`, `US2`, `US3`, `US4`).
- Cada tarea incluye rutas de archivo exactas.

## Path Conventions

- Proyecto único: `src/` y `tests/` en la raíz del repositorio.
- Contenedores: `Dockerfile`, `.dockerignore` y `docker-compose.yml` en la raíz.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Confirmar el entorno existente sin añadir dependencias nuevas.

- [ ] T001 Verificar que `psycopg[binary]`, `pytest`, `httpx` y Ruff están declarados en `pyproject.toml` y `uv.lock`, y ejecutar `uv sync` desde la raíz; no agregar dependencias.
- [ ] T002 [P] Crear `tests/test_spec_004_runtime_health.py` con docstring de módulo y dobles compartidos `RepositorioSaludFalso` para respuestas booleanas y `RepositorioSaludConError` para lanzar excepciones; usar rutas `tests/test_spec_004_runtime_health.py`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Contrato neutral de conectividad y caso de uso de salud que ambas interfaces consumen.

**⚠️ CRITICAL**: Ninguna historia puede completarse sin esta fase.

- [ ] T003 Añadir `RepositoryUnavailableError(RuntimeError)` en `src/application/ports.py` con docstring en español y documentar en `IncidentRepositoryPort.check_health()` que puede lanzarlo; no importar `psycopg` ni `sqlite3`.
- [ ] T004 Implementar `IncidentService.check_health()` en `src/application/services.py`: devolver `{"status": "ok", "database": "connected"}` o `{"status": "error", "database": "unavailable"}`, capturando solo `RepositoryUnavailableError`; citar `data-model.md` `HealthReport.status` y `HealthReport.database`.
- [ ] T005 [P] Ajustar `SQLiteIncidentRepository.check_health()` en `src/adapters/outbound/sqlite_repository.py` para envolver fallos de `SELECT 1` en `RepositoryUnavailableError` y conservar `True` en éxito.
- [ ] T006 [P] Añadir pruebas unitarias de `IncidentService.check_health()` en `tests/test_spec_004_runtime_health.py`: `True` → disponible, `False` → no disponible, `RepositoryUnavailableError` → no disponible y `RuntimeError` ajeno → propagado.

**Checkpoint**: El caso de uso de salud funciona con un repositorio real o doble y no conoce drivers.

---

## Phase 3: User Story 1 - Verificar la salud del servicio por HTTP (Priority: P1) 🎯 MVP

**Goal**: Exponer `GET /health` con 200 cuando hay conectividad y 503 cuando no la hay.

**Independent Test**: Construir `create_app(repository=...)` con SQLite o un doble; comprobar 200,
503 y propagación de errores ajenos sin depender de PostgreSQL ni Docker.

### Tests for User Story 1

- [ ] T007 [P] [US1] Escribir en `tests/test_spec_004_runtime_health.py` la prueba de `GET /health` exitoso con SQLite en memoria, verificando HTTP 200 y cuerpo exacto `{"status":"ok","database":"connected"}`.
- [ ] T008 [P] [US1] Escribir en `tests/test_spec_004_runtime_health.py` las pruebas de `GET /health` con doble que devuelve `False`, doble que lanza `RepositoryUnavailableError` (incluido timeout simulado), doble que cambia de disponible a no disponible entre dos llamadas y doble que lanza `RuntimeError`; verificar 503 para conectividad, actualización del estado y 500 para el error ajeno.

### Implementation for User Story 1

- [ ] T009 [P] [US1] Crear `HealthResponse` en `src/adapters/inbound/api/schemas.py` con `status: Literal["ok", "error"]` y `database: Literal["connected", "unavailable"]`; citar `data-model.md` `HealthResponse.status` y `HealthResponse.database`.
- [ ] T010 [US1] Modificar `src/adapters/inbound/api/app.py`: añadir parámetro opcional `repository` a `create_app()` y el endpoint `GET /health` que use `IncidentService.check_health()` y fije `Response.status_code` a 200 o 503.

**Checkpoint**: `GET /health` es funcional y probado de forma independiente con SQLite y dobles.

---

## Phase 4: User Story 2 - Verificar la salud desde la terminal (Priority: P2)

**Goal**: Exponer `health` en la CLI con el mismo JSON que HTTP, diagnóstico por stderr y exit 1.

**Independent Test**: Ejecutar `health` con SQLite y con dobles; comparar JSON, stderr y códigos de
salida sin usar Docker ni PostgreSQL.

### Tests for User Story 2

- [ ] T011 [P] [US2] Añadir a `tests/test_spec_004_runtime_health.py` las pruebas de CLI `health` con `CliRunner`: éxito con SQLite (JSON stdout, sin stderr, exit 0), fallo con doble `False` o `RepositoryUnavailableError` (JSON stdout, diagnóstico stderr, exit 1) y error ajeno no enmascarado.

### Implementation for User Story 2

- [ ] T012 [US2] Añadir el comando `health` en `src/adapters/inbound/cli.py` que construya `IncidentService(get_incident_repository())`, emita `json.dumps(resultado, ensure_ascii=False)` por stdout, diagnóstico humano por stderr y `typer.Exit(code=1)` cuando `database != "connected"`.

**Checkpoint**: CLI y REST comparten el mismo informe de salud y mantienen la paridad de códigos.

---

## Phase 5: User Story 3 - Seleccionar el motor de persistencia por configuración (Priority: P2)

**Goal**: Añadir `PostgresIncidentRepository`, seleccionarlo por `DATABASE_URL` y conservar SQLite
para desarrollo y pruebas.

**Independent Test**: Construir `create_repository()` con cada configuración; comprobar selección,
errores de configuración y contrato de los cinco métodos en SQLite y, si hay servidor, PostgreSQL.

### Tests for User Story 3

- [ ] T013 [P] [US3] Añadir a `tests/test_spec_004_runtime_health.py` las pruebas de `create_repository()`: `None` → SQLite en memoria, `sqlite:///:memory:` → SQLite, `postgresql://...` → PostgreSQL mediante `monkeypatch` de `PostgresIncidentRepository`, cadena vacía → `ValueError` y esquema no admitido → `ValueError`.
- [ ] T014 [P] [US3] Añadir a `tests/test_spec_004_runtime_health.py` la prueba de contrato parametrizada de `IncidentRepositoryPort` para SQLite y PostgreSQL opt-in mediante `TEST_POSTGRES_URL`; ejercitar los cinco métodos, upsert, filtro de duplicados, orden de activos, paridad temporal ISO 8601 y omisión limpia sin servidor.

### Implementation for User Story 3

- [ ] T015 [US3] Crear `src/adapters/outbound/postgres_repository.py` con `PostgresIncidentRepository`, conexión perezosa, `psycopg` y `dict_row`; implementar DDL idempotente, los índices `idx_incidents_dup_key` y `idx_incidents_component_status`, y la siembra de `sla_policies` desde `SLA_POLICY_TABLE` con `ON CONFLICT`; citar `data-model.md` `incidents.incident_id`, `incidents.title`, `incidents.raw_text`, `incidents.component`, `incidents.severity`, `incidents.recommended_team`, `incidents.status`, `incidents.created_at`, `incidents.resolved_at`, `incidents.duplicate_group_key`, `incident_duplicates.incident_id`, `incident_duplicates.duplicate_group_key`, `sla_policies.severity`, `sla_policies.max_resolution_minutes` y `sla_policies.operates_24x7`.
- [ ] T016 [US3] Implementar `save_incident()` y `_fila_a_incidente()` en `src/adapters/outbound/postgres_repository.py` con SQL `%s`, `INSERT ... ON CONFLICT (incident_id) DO UPDATE`, upsert en `incident_duplicates` y conversión `datetime.isoformat()`/`datetime.fromisoformat()`.
- [ ] T017 [US3] Implementar `get_incident()`, `find_open_duplicates()` y `list_active_incidents()` en `src/adapters/outbound/postgres_repository.py` con `%s`, filtros por estado, igualdad exacta de clave, orden determinista y `SELECT` sin ORM.
- [ ] T018 [US3] Implementar `check_health()` en `src/adapters/outbound/postgres_repository.py` con `SELECT 1 AS ok`, `dict_row["ok"]`, presupuesto total de 5 s, cierre en `finally` y traducción de fallos de conexión/timeout a `RepositoryUnavailableError`.
- [ ] T019 [US3] Implementar `create_repository(database_url)` y `get_incident_repository()` en `src/adapters/outbound/factory.py` según `data-model.md` `DATABASE_URL`: ausencia → `sqlite:///:memory:`, `sqlite:///` → SQLite, `postgresql://` → PostgreSQL, cadena vacía o esquema no admitido → `ValueError`.

**Citas de campos restringidos para US3**: `data-model.md` `incidents.incident_id`, `incidents.title`,
`incidents.raw_text`, `incidents.component`, `incidents.severity`, `incidents.recommended_team`,
`incidents.status`, `incidents.created_at`, `incidents.resolved_at`,
`incidents.duplicate_group_key`, `incident_duplicates.incident_id`,
`incident_duplicates.duplicate_group_key`, `sla_policies.severity`,
`sla_policies.max_resolution_minutes`, `sla_policies.operates_24x7` y `DATABASE_URL`.

**Checkpoint**: La misma aplicación selecciona SQLite o PostgreSQL sin cambios de código y ambos
adaptadores respetan el puerto.

---

## Phase 6: User Story 4 - Orquestar api y base de datos de forma reproducible (Priority: P2)

**Goal**: Definir una imagen y una orquestación de dos servicios con dependencia de salud.

**Independent Test**: Construir la imagen, levantar `db` y `api`, comprobar `pg_isready`,
`depends_on` con `service_healthy` y que el healthcheck de la API pasa por `/health`.

### Tests for User Story 4

- [ ] T020 [P] [US4] Añadir a `tests/test_spec_004_runtime_health.py` las aserciones de estructura sobre `Dockerfile`, `.dockerignore` y `docker-compose.yml`: `python:3.12-slim`, uso de `uv`, copia de `src/` y `data/`, servicios `db` y `api`, `postgres:16-alpine`, volumen, `pg_isready`, `condition: service_healthy` y `/health`.

### Implementation for User Story 4

- [ ] T021 [P] [US4] Crear `Dockerfile` sobre `python:3.12-slim`, instalar `uv`, copiar `pyproject.toml` y `uv.lock`, ejecutar `uv sync --frozen --no-dev --no-install-project`, copiar `src/` y `data/`, exponer el puerto 8000 y arrancar `uv run --no-sync uvicorn src.adapters.inbound.api.app:create_app --factory --host 0.0.0.0 --port 8000`.
- [ ] T022 [P] [US4] Crear `.dockerignore` excluyendo `.git`, `.venv`, `__pycache__`, cachés de pytest/Ruff, bases SQLite, `.env`, `specs/`, `docs/`, `tests/` y `.specify/`; no excluir `data/`.
- [ ] T023 [US4] Crear `docker-compose.yml` con `db` (`postgres:16-alpine`, variables `POSTGRES_DB`/`POSTGRES_USER`/`POSTGRES_PASSWORD`, volumen `incidentops_pgdata`, healthcheck `pg_isready`) y `api` (`build: .`, `DATABASE_URL` hacia `db`, `depends_on: db: condition: service_healthy`, puerto 8000 y healthcheck contra `/health` con `python -c` y `urllib`).

**Checkpoint**: El entorno Compose levanta `db` saludable antes que `api` y el healthcheck de la API
refleja la conectividad real.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Validación integral, compuertas de calidad y auditoría de fronteras.

- [ ] T024 [P] Ejecutar `uv run pytest -v` y corregir cualquier regresión en `tests/`, incluida la suite de H001–H004.
- [ ] T025 [P] Ejecutar `uv run ruff check src/` y corregir violaciones TID251/TID252 o de imports en `src/`.
- [ ] T026 [P] Ejecutar `uv run python -m src.domain.sla_calculator` y `uv run python -m src.domain.triage_rules`; exigir `RESULTADO: TODOS LOS CASOS PASAN`.
- [ ] T027 [P] Validar los escenarios locales de `specs/004-postgres-container-runtime/quickstart.md`: CLI `health`, HTTP `GET /health`, `DATABASE_URL=""` y configuración no admitida.
- [ ] T028 Validar el flujo de `docker-compose.yml`: `docker compose up --build`, `docker compose ps`, `/health` 200, `docker compose stop db` → 503 y `docker compose start db` → 200.
- [ ] T029 [P] Ejecutar la prueba de contrato PostgreSQL opt-in con `TEST_POSTGRES_URL` sobre `tests/test_spec_004_runtime_health.py`; registrar la omisión si no hay servidor.
- [ ] T030 [P] Auditar `src/domain/`, `src/application/` y `src/adapters/`: sin `psycopg`/`sqlite3` en dominio o aplicación, sin SQL en inbound, sin ORM, sin reglas de negocio duplicadas y sin cambios de comportamiento en H001–H003.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: Puede empezar de inmediato.
- **Foundational (Phase 2)**: Depende de Setup; bloquea las cuatro historias.
- **User Stories (Phase 3+)**: Dependen de Foundational.
  - US1, US2 y US3 pueden avanzar en paralelo.
  - US4 puede preparar archivos en paralelo, pero su validación de extremo a extremo depende de US1 (`/health`) y US3 (`DATABASE_URL`/PostgreSQL).
- **Polish (Phase 7)**: Depende de las historias que se deseen entregar.

### User Story Dependencies

- **US1 (P1)**: Depende de T003–T004; no depende de US2, US3 ni US4. Es el MVP.
- **US2 (P2)**: Depende de T003–T004; no depende de US1, US3 ni US4. Comparte el mismo informe.
- **US3 (P2)**: Depende de T003–T005; no depende de US1, US2 ni US4.
- **US4 (P2)**: Depende de US1 para el endpoint y de US3 para la configuración PostgreSQL; los archivos pueden crearse antes, pero la validación Compose requiere ambas.

### Within Each User Story

- Las pruebas se escriben antes de la implementación y deben fallar primero.
- T015–T018 son secuenciales porque modifican el mismo archivo `postgres_repository.py`.
- T019 requiere que exista `PostgresIncidentRepository`.
- T010 requiere T004 y T009.
- T012 requiere T004.
- T023 requiere T021 y T022 para construir la imagen.

### Parallel Opportunities

- T002 puede ejecutarse junto con T001.
- T005 y T006 pueden ejecutarse en paralelo después de T003.
- T007 y T008 pueden ejecutarse en paralelo; T009 también puede prepararse en paralelo.
- T011 y T012 pueden avanzar junto con US1 tras Foundational.
- T013 y T014 pueden ejecutarse en paralelo; T015–T019 son secuenciales dentro de US3.
- T020, T021 y T022 pueden ejecutarse en paralelo; T023 cierra US4.
- T024–T027 y T029–T030 pueden ejecutarse en paralelo si el entorno lo permite; T028 es la validación secuencial de Compose.

---

## Parallel Example: User Story 1

```bash
# Pruebas de US1 en paralelo:
Task: "Escribir prueba GET /health 200 en tests/test_spec_004_runtime_health.py"
Task: "Escribir pruebas GET /health 503/500 en tests/test_spec_004_runtime_health.py"

# Implementación paralela de archivos distintos:
Task: "Crear HealthResponse en src/adapters/inbound/api/schemas.py"
Task: "Añadir GET /health en src/adapters/inbound/api/app.py"
```

## Parallel Example: User Story 3

```bash
# Pruebas de fábrica y contrato en paralelo:
Task: "Probar create_repository en tests/test_spec_004_runtime_health.py"
Task: "Probar IncidentRepositoryPort para SQLite/PostgreSQL en tests/test_spec_004_runtime_health.py"

# Implementación secuencial del adaptador PostgreSQL:
Task: "Crear DDL e índices en src/adapters/outbound/postgres_repository.py"
Task: "Implementar save_incident y mapeo en src/adapters/outbound/postgres_repository.py"
Task: "Implementar lecturas en src/adapters/outbound/postgres_repository.py"
Task: "Implementar check_health en src/adapters/outbound/postgres_repository.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Completar Phase 1: Setup.
2. Completar Phase 2: Foundational.
3. Completar Phase 3: US1.
4. **STOP and VALIDATE**: probar `GET /health` de forma independiente con SQLite y dobles.
5. Desplegar o demostrar el chequeo HTTP antes de añadir PostgreSQL y Compose.

### Incremental Delivery

1. Setup + Foundational → caso de uso de salud listo.
2. US1 → HTTP `/health` (MVP).
3. US2 → paridad CLI `health`.
4. US3 → PostgreSQL y selección por `DATABASE_URL`.
5. US4 → runtime Compose con `db`/`api`.
6. Polish → suite completa, Ruff, dominio, quickstart y Compose.

### Parallel Team Strategy

1. El equipo completa Setup + Foundational.
2. Después del checkpoint:
   - Developer A: US1 (HTTP).
   - Developer B: US2 (CLI).
   - Developer C: US3 (PostgreSQL y fábrica).
3. Al cerrar US1 y US3, otro miembro puede asumir US4 (contenedores) y Polish.

---

## Notes

- Las pruebas PostgreSQL se omiten sin `TEST_POSTGRES_URL` o sin servidor; la suite local usa SQLite en memoria.
- No se permite SQL, `psycopg` ni `sqlite3` en dominio o aplicación; el SQL vive solo en `src/adapters/outbound/`.
- No se reimplementan reglas de triaje, severidad, equipo, duplicados o SLA en ningún adaptador.
- `data-model.md` es la fuente canónica de restricciones de campos; las tareas de implementación citan sus `Entidad.campo` correspondientes.
- Marcar cada tarea al completarla y no fusionar sin `uv run pytest -v` y `uv run ruff check src/` en verde.
