# Quickstart: verificación de `004-postgres-container-runtime`

**Feature**: `004-postgres-container-runtime` | **Especificación**: [spec.md](./spec.md) |
**Plan**: [plan.md](./plan.md)

## Prerrequisitos

- Python 3.10+ y `uv`; dependencias resueltas con `uv sync`.
- Docker y Docker Compose v2 para la verificación del runtime.
- Ejecutar desde la raíz del repositorio y dentro de `uv run` para los comandos Python.
- Para las pruebas PostgreSQL opt-in, un servidor accesible mediante `TEST_POSTGRES_URL`.

## Verificación local sin Docker

```bash
uv sync
uv run pytest -v
uv run ruff check src/
uv run python -m src.domain.sla_calculator
uv run python -m src.domain.triage_rules
```

Esperado:

- Toda la suite pasa, incluida `tests/test_spec_004_runtime_health.py`.
- Las pruebas PostgreSQL se omiten si `TEST_POSTGRES_URL` no está definida.
- Ruff sin violaciones TID251/TID252.
- `RESULTADO: TODOS LOS CASOS PASAN` en las verificaciones deterministas del dominio.

## Salud por CLI con SQLite

Sin `DATABASE_URL`, la aplicación usa `sqlite:///:memory:`:

```bash
uv run python -m src.adapters.inbound.cli health
```

Esperado: `{"status": "ok", "database": "connected"}` por `stdout` y código de salida `0`.

Con una base no disponible simulada por el doble de prueba, el resultado esperado es
`{"status": "error", "database": "unavailable"}` por `stdout`, un diagnóstico por `stderr` y código
de salida `1`; el detalle está en [contracts/cli-health.md](./contracts/cli-health.md).

Configuración inválida:

```bash
DATABASE_URL="" uv run python -m src.adapters.inbound.cli health
```

Esperado: error de configuración explícito y arranque detenido; no se selecciona SQLite de forma
silenciosa.

## Salud por HTTP con SQLite

```bash
uv run uvicorn src.adapters.inbound.api.app:create_app --factory --port 8000
```

En otra terminal:

```bash
curl -i http://127.0.0.1:8000/health
```

Esperado:

```http
HTTP/1.1 200 OK
Content-Type: application/json
```

```json
{"status": "ok", "database": "connected"}
```

El contrato completo está en [contracts/http-health.md](./contracts/http-health.md).

## Pruebas PostgreSQL opt-in

Con un PostgreSQL accesible, por ejemplo el servicio `db` de Compose:

```bash
export TEST_POSTGRES_URL="postgresql://incidentops:dev-password@127.0.0.1:5432/incidentops"
uv run pytest -v tests/test_spec_004_runtime_health.py
```

Esperado: la prueba de contrato de `IncidentRepositoryPort` se ejecuta para PostgreSQL además de
SQLite y pasa. Si la variable no existe o el servidor no responde, la prueba se omite sin fallo; la
suite principal sigue usando SQLite en memoria. El contrato está en
[contracts/repository-port.md](./contracts/repository-port.md).

## Runtime con Docker Compose

Definir las variables de entorno de desarrollo (no se almacenan en la imagen ni en el repositorio):

```bash
export POSTGRES_DB="incidentops"
export POSTGRES_USER="incidentops"
export POSTGRES_PASSWORD="dev-password"
```

Levantar el entorno:

```bash
docker compose up --build -d
docker compose ps
```

Esperado:

- `db` usa `postgres:16-alpine`, tiene el volumen `incidentops_pgdata` y su healthcheck
  `pg_isready` pasa.
- `api` espera a `db` con `depends_on: condition: service_healthy`.
- El healthcheck de `api` consulta `/health` y pasa.
- `curl http://127.0.0.1:8000/health` devuelve 200 con `{"status":"ok","database":"connected"}`.

Comprobar la base directamente:

```bash
docker compose exec db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

## Escenario de fallo y recuperación

Con el entorno levantado:

```bash
docker compose stop db
curl -i http://127.0.0.1:8000/health
docker compose exec api uv run python -m src.adapters.inbound.cli health
```

Esperado:

- `/health` responde HTTP 503 con `{"status":"error","database":"unavailable"}`.
- La CLI emite el mismo JSON por `stdout`, el diagnóstico por `stderr` y termina con código `1`.
- No se devuelve un estado saludable en caché ni un error 500 por conectividad.

Al reiniciar la base, el chequeo vuelve a consultar el motor y refleja el estado actual:

```bash
docker compose start db
curl -i http://127.0.0.1:8000/health
```

## Limpieza

```bash
docker compose down -v
```

El volumen persistente conserva los datos entre reinicios del servicio de base de datos; `-v` lo
elimina para partir de un entorno limpio.

## Salida de esta fase

Este quickstart valida el diseño. La implementación y la división en tareas se generan después con
`/speckit.tasks`. En esta fase no se ha modificado código fuente, `Dockerfile`, `.dockerignore` ni
`docker-compose.yml`.
