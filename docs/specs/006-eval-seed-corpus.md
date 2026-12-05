# Especificación Funcional — Hito 006: Corpus reproducible de evaluación (db-eval)

## Objetivo
Proveer un módulo `evals/seed_corpus.py` que prepare un corpus determinista en la base aislada de evaluación (`db-eval`) para pruebas del detector de duplicados, sin tocar código de `src/` ni la base operativa.

## Alcance
- Incluye: validación segura de `EVAL_DATABASE_URL`, limpieza de tablas de evaluación, siembra de 8 incidentes canónicos e indexación semántica en pgvector, CLI ejecutable.
- Excluye: cambios en `src/`, cambios de esquema de negocio, evaluación MLflow, uso de `DATABASE_URL` como destino, modificación de `db`/`api`.

## Dependencias / contexto
- Datos fuente: `data/sample_incidents.json` (solo lectura).
- Contratos reusados (sin modificar): `create_repository` (`src.adapters.outbound.factory`), `PgVectorIncidentSemanticStore` (`src.adapters.outbound.pgvector_semantic_store`), `IncidentRepositoryPort`/`IncidentSemanticSearchPort` (`src.application.ports`), `Incident` (`src.domain.models`).
- Infra: `docker-compose.yml` servicio `db-eval` (`postgresql://...@localhost:5433/incidentops_eval`) bajo profile `eval`.

## Diseño del módulo

### `evals/__init__.py`
- Paquete vacío.

### `evals/seed_corpus.py`
Constantes:
- `CANONICAL_IDS = ("INC-1001","INC-1002","INC-1003","INC-1004","INC-1005","INC-1007","INC-1009","INC-1010")` (orden estable).
- `EXCLUDED_DUPLICATE_QUERY_IDS = {"INC-1006","INC-1008"}` (reservados para consultas de duplicación; nunca sembrados).
- `SAMPLE_PATH = Path(__file__).resolve().parents[1] / "data" / "sample_incidents.json"`.
- `CANONICAL_METADATA` por id (fuente de verdad): `title`, `component`, `severity`, `recommended_team`, `duplicate_group_key`, `status="OPEN"`.
  - INC-1001 payments-gateway / P0 / Backend-Core / `payments-gateway:http-502-outage`
  - INC-1002 auth-login / P2 / Security-IAM / `auth-login:account-locked`
  - INC-1003 reporting-api / P2 / Platform-SRE / `reporting-api:latency-high`
  - INC-1004 ui-reports / P3 / Backend-Core / `ui-reports:cosmetic-ui`
  - INC-1005 postgresql-primary / P1 / Data-DBA / `postgresql-primary:connections-saturation`
  - INC-1007 reports-pdf / P1 / Security-IAM / `reports-pdf:data-exposure`
  - INC-1009 reporting-api / P2 / Platform-SRE / `reporting-api:latency-high`
  - INC-1010 staging-edge / P3 / Platform-SRE / `staging-edge:certificate-expiry`

#### `resolve_eval_database_url() -> str`
- Lee `EVAL_DATABASE_URL`; error explícito si falta/vacía.
- Exige esquema PostgreSQL (`postgresql`/`postgres`); rechaza cualquier otro (incl. `sqlite`).
- Exige que el nombre de BD termine en `_eval`.
- Guarda anti-confusión: si `DATABASE_URL` está definida y apunta al mismo destino (misma URL normalizada o mismo host/puerto/nombre) o es idéntica, falla con error explícito indicando que `db-eval` debe ser aislada.
- Retorna el DSN validado.

#### `reset_eval_tables(eval_dsn: str) -> None`
- Opera solo sobre el DSN previamente validado por `resolve_eval_database_url()` (revalida/usa el valor validado; nunca usa `DATABASE_URL`).
- Conecta con `psycopg`.
- Si existen, trunca `incident_embeddings` e `incidents` en `db-eval` (`TRUNCATE ... RESTART IDENTITY CASCADE`), garantizando corrida reproducible.
- No crea datos en `db` normal; no ejecuta contra otro DSN.

#### `seed_eval_corpus(repository, semantic_store=None, sample_path=...) -> list[str]`
- Inyectable (dobles en memoria en pruebas offline).
- Carga `sample_incidents.json`; toma `raw_text`/`created_at` del registro por id.
- Siembra exactamente los 8 `CANONICAL_IDS` en orden; excluye explícitamente `INC-1006`/`INC-1008`; falla si falta un id canónico.
- Construye `Incident` con metadatos canónicos limpios (`status="OPEN"`, `duplicate_group_key` canónico).
- Persiste con `repository.save_incident(incident, duplicate_group_key=incident.duplicate_group_key)`.
- Si `semantic_store` no es `None`, indexa con `semantic_store.index_incident(incident_id, title, raw_text, component, status="OPEN")`.
- Retorna la lista de los 8 IDs sembrados.

#### `prepare_eval_environment() -> list[str]`
- `eval_dsn = resolve_eval_database_url()`.
- `repository = create_repository(eval_dsn)` y `semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)` (aseguran esquema en db-eval).
- `reset_eval_tables(eval_dsn)` (limpia estado previo para reproducibilidad).
- Retorna `seed_eval_corpus(repository, semantic_store=semantic_store)`.

#### `main()`
- Valida presencia de `GEMINI_API_KEY` y `EVAL_DATABASE_URL` (mensaje claro y salida no-cero si faltan/invalidas).
- Ejecuta `prepare_eval_environment()`.
- Imprime los 8 IDs indexados en `db-eval`.
- Entry point: `python -m evals.seed_corpus` (`uv run --env-file .env python -m evals.seed_corpus`).

## Criterios de aceptación (BDD)

### ESCENARIO 1 — Guarda de seguridad de DSN
**Given** `EVAL_DATABASE_URL` ausente/vacía, no-PostgreSQL, sin sufijo `_eval`, o igual/al mismo destino que `DATABASE_URL`.
**When** se invoca `resolve_eval_database_url()` o `main()`.
**Then** falla con error explícito y no se conecta/limpia ninguna base.

### ESCENARIO 2 — Limpieza solo en db-eval
**Given** `EVAL_DATABASE_URL` válida apuntando a `incidentops_eval` y tablas existentes con datos previos.
**When** se ejecuta `reset_eval_tables(eval_dsn)`.
**Then** `incident_embeddings` e `incidents` quedan vacías en `db-eval`; `db` (DATABASE_URL) no se modifica.

### ESCENARIO 3 — Siembra canónica reproducible
**Given** `data/sample_incidents.json` con INC-1001..1010.
**When** se ejecuta `seed_eval_corpus(...)` (o `prepare_eval_environment()`).
**Then** se persisten/indexan exactamente INC-1001,1002,1003,1004,1005,1007,1009,1010 con metadatos canónicos y `status="OPEN"`; INC-1006 e INC-1008 no se insertan.

### ESCENARIO 4 — Inyección para pruebas offline
**Given** un repositorio y un store semántico dobles en memoria y `semantic_store=None` soportado.
**When** se llama `seed_eval_corpus(repository, semantic_store=doble|None)`.
**Then** no requiere Postgres/Gemini real; retorna los 8 IDs y registra las llamadas esperadas.

### ESCENARIO 5 — Ejecución CLI
**Given** `.env` con `GEMINI_API_KEY` y `EVAL_DATABASE_URL` válidos y `db-eval` levantada.
**When** se ejecuta `uv run --env-file .env python -m evals.seed_corpus`.
**Then** termina en éxito e imprime los 8 IDs indexados en `db-eval`.

## Verificación propuesta
- `uv run --env-file .env python -m evals.seed_corpus` (con db-eval arriba) imprime 8 IDs.
- Repetir el comando: misma salida/estado (idempotente por reset + siembra).
- Prueba offline (nueva, fuera de `src/`): dobles de repo/store; asserts de IDs, exclusión 1006/1008 y no-conexión.
- No ejecutar contra `DATABASE_URL` operativa; la guarda lo impide.
