# Research: Persistencia PostgreSQL y runtime en contenedores

**Feature**: `004-postgres-container-runtime` | **Fecha**: 2026-12-01

## R1 — Selección del adaptador por `DATABASE_URL`

- **Decision**: Implementar `create_repository(database_url: str | None)` en
  `src/adapters/outbound/factory.py`. `None` selecciona `sqlite:///:memory:`; una cadena vacía
  lanza `ValueError`; `postgresql://` construye `PostgresIncidentRepository`; `sqlite:///`
  construye `SQLiteIncidentRepository`; cualquier otro esquema lanza `ValueError` con un mensaje
  explícito. `get_incident_repository()` lee `os.getenv("DATABASE_URL")` y delega en
  `create_repository()`, conservando el punto de composición que ya usan REST y CLI.
- **Rationale**: FR-007 y FR-016 distinguen ausencia total, cadena vacía y esquema no admitido.
  `os.getenv` devuelve `None` solo cuando la variable no existe y `""` cuando existe vacía, lo que
  permite aplicar la decisión sin ambigüedad. La fábrica sigue siendo el único punto que conoce
  los adaptadores concretos.
- **Alternatives considered**: (a) `os.getenv("DATABASE_URL", "sqlite:///:memory:")` — descartado
  porque trata igual ausencia y cadena vacía; (b) aceptar `postgres://` como alias — descartado
  porque la especificación solo admite `postgresql://`; (c) seleccionar dentro de cada caso de uso
  — descartado porque duplicaría la decisión y rompería la inyección por constructor.

## R2 — Adaptador PostgreSQL con `psycopg` y `dict_row`

- **Decision**: Crear `PostgresIncidentRepository` en
  `src/adapters/outbound/postgres_repository.py`. Usar `psycopg.connect(dsn, row_factory=dict_row,
  connect_timeout=5)` con conexión perezosa: el constructor solo guarda el DSN y la conexión se
  crea en el primer uso; `_init_schema()` ejecuta DDL idempotente (`CREATE TABLE IF NOT EXISTS` y
  `CREATE INDEX IF NOT EXISTS`) y siembra `sla_policies` con
  `INSERT ... ON CONFLICT (severity) DO UPDATE SET ...`. `save_incident` usa
  `INSERT INTO incidents (...) VALUES (%s, ...) ON CONFLICT (incident_id) DO UPDATE SET ...` y
  mantiene `incident_duplicates` con el mismo patrón. Las lecturas usan `%s` y filas `dict`.
- **Rationale**: La conexión perezosa permite que la API arranque aunque PostgreSQL aún no esté
  disponible y que `/health` responda 503 en lugar de impedir el arranque. `dict_row` mantiene
  explícita la proyección y evita tuplas posicionales. El upsert reproduce el comportamiento de
  `INSERT OR REPLACE` de SQLite sin ORM y sin interpolación de cadenas. La siembra idempotente de
  políticas conserva el `JOIN` de `list_active_incidents`.
- **Alternatives considered**: (a) conexión eager en el constructor — descartada porque una base
  caída al arrancar impediría responder 503 y obligaría a un servidor real para probar la fábrica;
  (b) ORM o query builder — prohibido por ADR-004 y la constitución; (c) SQL con `f-strings` —
  prohibido por FR-009; (d) `INSERT ... ON CONFLICT DO NOTHING` — descartado porque no actualiza
  un incidente existente y rompería la semántica de `save_incident`.

## R3 — Salud real y traducción de errores sin filtrar el driver

- **Decision**: Definir `RepositoryUnavailableError(RuntimeError)` en
  `src/application/ports.py`. Cada adaptador envuelve únicamente los fallos de conectividad o
  timeout del driver (`psycopg.OperationalError`/`QueryCanceled` en PostgreSQL y
  `sqlite3.Error` de la consulta de salud en SQLite) en ese error neutral, conservando la causa con
  `raise ... from exc`. `IncidentService.check_health()` captura solo
  `RepositoryUnavailableError`, interpreta `False` del puerto como no disponible y devuelve
  `{"status": "ok", "database": "connected"}` o
  `{"status": "error", "database": "unavailable"}`. Cualquier otra excepción se propaga.
- **Rationale**: FR-005 exige no ocultar errores ajenos a la conectividad y la constitución prohíbe
  que `src/application/` importe `psycopg`. El error neutral es el único contrato que permite al
  servicio clasificar el fallo sin conocer el driver. REST y CLI comparten el mismo informe y no
  reimplementan la decisión.
- **Alternatives considered**: (a) capturar `Exception` en el servicio — descartado porque
  enmascara errores de programación como 503; (b) importar `psycopg` en aplicación — viola la
  frontera hexagonal; (c) hacer que el adaptador devuelva `False` para todo error — descartado
  porque oculta fallos no relacionados con conectividad; (d) lanzar `HTTPException` desde el
  servicio — acoplaría la aplicación a FastAPI.

## R4 — Timeout de salud de 5 segundos

- **Decision**: La conexión dedicada al chequeo PostgreSQL abre con `connect_timeout=5` y mide el
  tiempo transcurrido; antes de ejecutar `SELECT 1 AS ok` fija el `statement_timeout` al
  presupuesto restante mediante `set_config('statement_timeout', '<ms>', true)`. Así el intento de
  conexión y la consulta comparten un único presupuesto de 5 segundos, no dos. La conexión se
  cierra en `finally`. SQLite conserva su `SELECT 1` sobre la conexión local; `sqlite3` ya aplica
  un timeout de bloqueo de 5 segundos por defecto. Los dobles de prueba simulan el timeout
  lanzando `RepositoryUnavailableError`, sin esperas reales.
- **Rationale**: FR-004 y NFR-002 exigen un límite fijo y una señal apta para orquestación. Separar
  la conexión de salud de la conexión de trabajo evita que un `statement_timeout` global afecte
  operaciones normales y permite reflejar el estado actual del motor. Un presupuesto único evita
  que la suma de conexión y consulta supere los 5 segundos.
- **Alternatives considered**: (a) timeout configurable — fuera de alcance según la clarificación;
  (b) `statement_timeout` global en la conexión principal — descartado porque podría abortar
  operaciones legítimas; (c) `connect_timeout=5` más `statement_timeout=5000` — descartado porque
  el peor caso suma hasta 10 segundos; (d) confiar solo en el timeout del cliente HTTP — descartado
  porque no acota la consulta a la base.

## R5 — Runtime reproducible con Docker Compose

- **Decision**: Crear un `Dockerfile` sobre `python:3.12-slim` que instala `uv`, copia
  `pyproject.toml` y `uv.lock`, ejecuta `uv sync --frozen --no-dev --no-install-project`, copia
  `src/` y `data/`, expone el puerto 8000 y arranca Uvicorn con
  `src.adapters.inbound.api.app:create_app --factory`. Crear `.dockerignore` con `.git`, `.venv`,
  cachés, bases locales, `.env`, `specs/`, `docs/`, `tests/` y `.specify/`, sin excluir `data/`.
  Crear `docker-compose.yml` con `db` (`postgres:16-alpine`, variables de entorno, volumen
  `incidentops_pgdata`, healthcheck `pg_isready`) y `api` (build local, `DATABASE_URL` hacia `db`,
  `depends_on: db: condition: service_healthy`, puerto 8000 y healthcheck contra `/health` con
  `urllib` de la stdlib).
- **Rationale**: FR-011 a FR-015 y NFR-005/NFR-007 exigen una topología de dos servicios, una base
  dedicada, un volumen y una dependencia de salud. Copiar `data/` evita que el triaje falle al leer
  `data/sample_incidents.json` dentro de la imagen. Usar `urllib` evita instalar `curl` solo para
  el healthcheck. Las credenciales se suministran por entorno y no se hornean en la imagen.
- **Alternatives considered**: (a) healthcheck con `curl` — requiere un paquete adicional en la
  imagen; (b) healthcheck que solo comprueba el proceso — no verifica conectividad y contradice
  FR-004; (c) volumen SQLite compartido — descartado por ADR-004; (d) `depends_on` sin condición —
  permitiría que la API arranque antes que la base.

## R6 — Estrategia de pruebas

- **Decision**: `tests/test_spec_004_runtime_health.py` cubre: (1) `/health` 200 con SQLite;
  (2) `/health` 503 con un doble que devuelve `False`, otro que lanza
  `RepositoryUnavailableError` y otro que lanza un error no relacionado (debe propagarse como 500,
  no como 503); (3) contrato de repositorio parametrizado para SQLite y PostgreSQL, ejercitando
  los cinco métodos; (4) selección de fábrica con `monkeypatch` sobre
  `PostgresIncidentRepository` para no necesitar servidor, más casos de cadena vacía y esquema no
  admitido; (5) CLI `health` en éxito y fallo con `CliRunner`, verificando stdout, stderr y exit
  code; (6) estructura de `Dockerfile`, `.dockerignore` y `docker-compose.yml` con aserciones de
  texto. Las pruebas PostgreSQL usan `TEST_POSTGRES_URL` y se omiten si la variable no existe o el
  servidor no responde.
- **Rationale**: SC-009 exige una prueba por escenario y NFR-004 exige que la suite local no
  dependa de Docker ni de PostgreSQL. Los dobles permiten validar 503 y timeout sin esperas ni
  infraestructura. La prueba de contrato evita que ambos adaptadores diverjan en filtros, orden o
  reconstrucción de `Incident`.
- **Alternatives considered**: (a) levantar PostgreSQL en todas las pruebas — rompe la
  retroalimentación local y NFR-004; (b) probar solo el servicio — no cubre el mapeo HTTP/CLI ni
  la estructura de contenedores; (c) usar PyYAML para validar Compose — añade dependencia de
  desarrollo innecesaria; las aserciones de texto cubren la estructura requerida.

## R7 — Paridad de esquema, índices y marcas de tiempo

- **Decision**: PostgreSQL replica las tablas `incidents`, `incident_duplicates` y `sla_policies`
  con las mismas columnas y semántica que SQLite. `incidents` usa `TEXT` para todas las marcas y
  `duplicate_group_key`; `sla_policies.operates_24x7` se almacena como `INTEGER` para mantener la
  paridad. Se crean `idx_incidents_dup_key (duplicate_group_key, status)` y
  `idx_incidents_component_status (component, status)`. La escritura usa `datetime.isoformat()` y
  la lectura `datetime.fromisoformat()`; un `raw_text` NULL se reconstruye como `""`.
- **Rationale**: FR-008 y FR-010 exigen el mismo contrato observable y la misma representación
  temporal. Los dos índices cubren la búsqueda de duplicados y el filtro por componente del
  resumen, igual que el adaptador SQLite. Mantener `TEXT` evita diferencias de serialización y
  deja el cálculo de SLA en el dominio.
- **Alternatives considered**: (a) tipos `TIMESTAMP`/`TIMESTAMPTZ` nativos — descartado por la
  decisión de paridad y porque el SLA no debe depender del motor; (b) `BOOLEAN` para
  `operates_24x7` — funcional, pero introduce una diferencia de tipo evitable; (c) un índice
  adicional por `created_at` — no hay objetivo de rendimiento que lo justifique en H004.
