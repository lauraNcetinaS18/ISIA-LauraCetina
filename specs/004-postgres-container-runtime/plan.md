# Implementation Plan: Persistencia PostgreSQL y runtime en contenedores

**Branch**: `004-postgres-container-runtime` | **Date**: 2026-12-01 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/004-postgres-container-runtime/spec.md`

## Summary

H004 conserva la arquitectura hexagonal de ADR-003 y añade un segundo adaptador outbound
PostgreSQL seleccionado por `DATABASE_URL`, sin mover reglas de dominio ni permitir que la
aplicación conozca el motor. `PostgresIncidentRepository` implementa exactamente
`IncidentRepositoryPort` con `psycopg`, `dict_row`, SQL parametrizado `%s` y upserts
`INSERT ... ON CONFLICT DO UPDATE`. `create_repository(database_url)` centraliza la selección:
`postgresql://` para PostgreSQL, `sqlite:///` para SQLite, ausencia total para
`sqlite:///:memory:` y error explícito para cadena vacía o esquema no admitido.

`IncidentService.check_health()` reutiliza el puerto existente: interpreta `False` o
`RepositoryUnavailableError` como base no disponible y deja propagar los errores ajenos a la
conectividad. `GET /health` y el comando CLI `health` serializan el mismo informe, responden 200/0
o 503/1 y mantienen JSON por stdout y diagnóstico por stderr. El runtime se define con
`Dockerfile`, `.dockerignore` y `docker-compose.yml`: servicios `api` y `db`,
`postgres:16-alpine`, volumen persistente, `pg_isready` y `depends_on` con `service_healthy`.
La verificación se concentra en `tests/test_spec_004_runtime_health.py`, con dobles de prueba para
los fallos y pruebas PostgreSQL opt-in.

## Technical Context

**Language/Version**: Python >=3.10 en desarrollo y pruebas; imagen de contenedor
`python:3.12-slim`. Ejecución siempre mediante `uv run`.

**Primary Dependencies**: FastAPI, Pydantic v2, Typer, Uvicorn, `psycopg[binary]` (ya declarado en
`pyproject.toml` y `uv.lock`), `sqlite3` de la stdlib y `tiktoken`. Desarrollo: `pytest`, `httpx` y
Ruff, también ya declarados. H004 no añade dependencias nuevas.

**Storage**: Persistencia dual SQLite3/PostgreSQL seleccionada por `DATABASE_URL`. SQLite sigue
siendo el motor local y de pruebas; PostgreSQL es el motor dedicado de producción. Sin ORM, con
SQL parametrizado confinado a los adaptadores y marcas de tiempo ISO 8601 almacenadas en `TEXT` en
ambos motores.

**Testing**: `uv run pytest -v` con `TestClient` para REST y `CliRunner` para CLI; dobles de prueba
para 503, excepción de conectividad y timeout simulado; contrato de repositorio parametrizado para
SQLite y PostgreSQL; pruebas PostgreSQL opt-in mediante `TEST_POSTGRES_URL`, omitidas si no hay
servidor; aserciones de estructura sobre `Dockerfile`, `.dockerignore` y `docker-compose.yml`;
regresión completa de H001–H003 y `uv run ruff check src/`.

**Target Platform**: Linux en Docker Compose para el runtime de producción; local/CI en Windows,
Linux o macOS para desarrollo y pruebas.

**Project Type**: Servicio HTTP + CLI sobre un núcleo de dominio puro, con arquitectura hexagonal
(ADR-003).

**Performance Goals**: El chequeo de salud debe completarse en un máximo de 5 segundos y no
reutilizar resultados previos. Las consultas de duplicados usan
`idx_incidents_dup_key (duplicate_group_key, status)`; el resumen conserva el orden determinista
`created_at ASC, incident_id ASC`. No se introduce un objetivo numérico nuevo ni un N+1 adicional;
el cálculo de SLA sigue siendo O(D) en el dominio.

**Constraints**: `src/domain/` no cambia y no importa frameworks, drivers ni adaptadores;
`src/application/` no importa `psycopg` ni tipos de driver; inbound delega en `IncidentService` y
obtiene el repositorio de la fábrica; outbound es el único lugar con SQL y drivers; SQL siempre
parametrizado; sin ORM; credenciales por entorno; código, docstrings y salidas en español.

**Scale/Scope**: 2 adaptadores outbound, 2 canales inbound, 1 endpoint nuevo (`GET /health`), 1
comando nuevo (`health`), 2 servicios Compose, 3 tablas con paridad de esquema y 2 índices
principales; 18 requisitos funcionales, 11 no funcionales y 4 historias de usuario.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Requisito constitucional | Evaluación | Evidencia en el diseño |
|---|---|---|
| I. Núcleo determinista único en `src/domain/` | PASS | No se modifica ningún módulo de dominio; triaje, severidad, equipos, duplicados y SLA siguen en `models.py`, `triage_rules.py` y `sla_calculator.py`. El nuevo adaptador solo persiste y reconstruye `Incident`. |
| I. Reglas de negocio no reimplementadas | PASS | `PostgresIncidentRepository` no clasifica ni calcula SLA; `IncidentService` sigue siendo el único orquestador y la salud solo consulta `check_health()` del puerto. |
| II. Aplicación sin frameworks ni persistencia concreta | PASS | `ports.py` solo añade `RepositoryUnavailableError(RuntimeError)`; `services.py` no importa `psycopg`, `sqlite3` ni adaptadores. La fábrica inyecta el repositorio desde inbound. |
| II. Inbound delega en `IncidentService` | PASS | `GET /health` y `health` llaman a `IncidentService.check_health()`; no contienen consultas SQL ni reglas de dominio. `create_app()` admite un puerto opcional solo para pruebas. |
| II. Outbound implementa `IncidentRepositoryPort` y se selecciona por `DATABASE_URL` | PASS | SQLite y PostgreSQL implementan los cinco métodos; `create_repository()` es el único punto de selección y `get_incident_repository()` conserva la lectura de entorno. |
| III. Persistencia dual conforme a ADR-004, sin ORM | PASS | Se añade PostgreSQL con `psycopg[binary]`, SQL manual y `%s`; no se incorpora SQLAlchemy ni un tercer motor. |
| III. Calidad con `uv`, BDD y Ruff | PASS | Se planifica `tests/test_spec_004_runtime_health.py`, la suite completa con `uv run pytest -v` y `uv run ruff check src/`; cada escenario de aceptación tiene prueba asociada. |
| Restricciones: timestamps ISO 8601 en `TEXT` | PASS | Ambos adaptadores escriben `datetime.isoformat()` y reconstruyen con `datetime.fromisoformat()`; el SLA permanece en Python. |
| Restricciones: salud de conectividad real | PASS | PostgreSQL ejecuta `SELECT 1 AS ok` sobre una conexión real con timeout de 5 s; SQLite ejecuta `SELECT 1`; la API distingue 200 de 503. |
| Restricciones: Compose `api`/`db`, `postgres:16-alpine` | PASS | `docker-compose.yml` define exactamente dos servicios, volumen persistente, `pg_isready` y `depends_on` con `service_healthy`. |
| Gobernanza: ADR previo para motor | PASS | ADR-004 aceptado y constitución 2.1.0 vigente; no se requiere enmienda ni ADR adicional. |
| Clarificaciones abiertas | PASS | `spec.md` registra las cinco decisiones de la sesión 2026-12-01 y el checklist está 16/16; no quedan `NEEDS CLARIFICATION`. |

Re-evaluación posterior a Phase 1: **PASS sin excepciones**. El diseño mantiene las flechas hacia
el dominio, confina el SQL y los drivers a `src/adapters/outbound/`, no modifica reglas
deterministas y no introduce un tercer motor ni un ORM.

## Project Structure

### Documentation (this feature)

```text
specs/004-postgres-container-runtime/
├── plan.md                    # Este archivo (/speckit.plan)
├── research.md                # Decisiones técnicas de Phase 0
├── data-model.md              # Entidades, configuración y esquema PostgreSQL
├── quickstart.md              # Verificación local y con Compose
├── contracts/
│   ├── http-health.md         # Contrato de GET /health
│   ├── cli-health.md          # Contrato del comando health
│   └── repository-port.md     # Contrato IncidentRepositoryPort y error neutral
├── checklists/
│   └── requirements.md        # Checklist de especificación (16/16)
└── tasks.md                   # Generado por /speckit.tasks
```

### Source Code (repository root)

```text
src/
├── domain/
│   ├── models.py                      # sin cambios
│   ├── triage_rules.py                # sin cambios
│   ├── sla_calculator.py              # sin cambios
│   └── ruff.toml                      # sin cambios
├── application/
│   ├── ports.py                       # MODIFICADO: RepositoryUnavailableError
│   ├── services.py                    # MODIFICADO: IncidentService.check_health()
│   └── ruff.toml                      # sin cambios
└── adapters/
    ├── inbound/
    │   ├── api/
    │   │   ├── app.py                 # MODIFICADO: GET /health y create_app(repository=None)
    │   │   └── schemas.py             # MODIFICADO: HealthResponse
    │   ├── cli.py                     # MODIFICADO: comando health
    │   └── ruff.toml                  # sin cambios
    └── outbound/
        ├── factory.py                 # MODIFICADO: create_repository() y wrapper de entorno
        ├── sqlite_repository.py       # MODIFICADO: traducción de errores de salud
        └── postgres_repository.py     # NUEVO: PostgresIncidentRepository

tests/
├── conftest.py                        # existente; fixtures reutilizables
├── test_spec_001_triage.py            # sin cambios funcionales
├── test_spec_002_summary.py           # sin cambios funcionales
├── test_spec_003_lifecycle_sla.py     # sin cambios funcionales
└── test_spec_004_runtime_health.py    # NUEVO: salud, contrato de adaptadores, fábrica, CLI y Docker

Dockerfile                              # NUEVO
.dockerignore                           # NUEVO
docker-compose.yml                      # NUEVO
```

**Structure Decision**: Se conserva la topología hexagonal de ADR-003. No se crean paquetes ni
proyectos nuevos. `src/adapters/outbound/postgres_repository.py` es el único módulo que importa
`psycopg`; `src/application/ports.py` define el error neutral de conectividad para que la
aplicación no dependa del driver. `src/incident_repository.py` sigue siendo el benchmark
pedagógico y no participa en H004.

## Implementation Order

1. **Contrato y aplicación**: añadir `RepositoryUnavailableError` al puerto e implementar
   `IncidentService.check_health()` devolviendo `{"status", "database"}`; no importar drivers.
2. **Adaptador PostgreSQL**: crear `PostgresIncidentRepository` con conexión perezosa, DDL
   idempotente, upserts, índices, lectura con `dict_row` y salud con `SELECT 1 AS ok`.
3. **Fábrica**: implementar `create_repository(database_url)` y mantener
   `get_incident_repository()` como lectura de `DATABASE_URL`.
4. **Inbound**: añadir `HealthResponse`, `GET /health` con 200/503 y el comando CLI `health` con
   JSON stdout, diagnóstico stderr y exit 0/1.
5. **Contenedores**: crear `Dockerfile`, `.dockerignore` y `docker-compose.yml` con `db` y `api`,
   volumen, `pg_isready`, `service_healthy` y healthcheck de `/health`.
6. **Pruebas y compuertas**: agregar `tests/test_spec_004_runtime_health.py`, ejecutar la suite
   completa, Ruff y las verificaciones deterministas de dominio.

## Risks and Mitigations

| Riesgo | Mitigación |
|---|---|
| Divergencia entre dialectos SQLite y PostgreSQL | DDL y proyecciones equivalentes en `data-model.md`; prueba de contrato parametrizada sobre ambos adaptadores. |
| Fuga de `psycopg` hacia aplicación o dominio | `RepositoryUnavailableError` en `ports.py`; import de `psycopg` solo en `postgres_repository.py`; Ruff en CI. |
| API que no puede responder 503 si la base está caída al arrancar | Conexión PostgreSQL perezosa y salud sobre conexión dedicada; la API arranca y reporta 503 hasta que la base responda. |
| Healthcheck bloqueado | Presupuesto total de 5 s: `connect_timeout=5` y `statement_timeout` igual al tiempo restante en la conexión de salud; el cuerpo de error se emite al agotarse. |
| Credenciales en imagen o repositorio | Compose recibe usuario, contraseña y base por entorno; `.dockerignore` excluye `.env`; no se copian secretos al contexto. |
| Datos de triaje ausentes en la imagen | El `Dockerfile` copia `data/` junto con `src/`; `.dockerignore` no excluye `data/`. |

## Complexity Tracking

No hay violaciones constitucionales que justificar. La única indirección nueva,
`RepositoryUnavailableError` en `src/application/ports.py`, es necesaria para traducir fallos de
conectividad sin que la aplicación importe `psycopg` ni enmascare errores ajenos a la conexión.
