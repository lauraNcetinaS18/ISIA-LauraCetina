# Modelo de datos: Persistencia PostgreSQL y runtime en contenedores

**Feature**: `004-postgres-container-runtime` | **Especificación**: [spec.md](./spec.md) |
**Plan**: [plan.md](./plan.md)

## Entidades y contratos

### `HealthReport`

Resultado del caso de uso de salud. No es una entidad de dominio: es el contrato compartido por
REST y CLI.

| Campo | Tipo | Valores | Regla |
|---|---|---|---|
| `status` | `Literal["ok", "error"]` | `ok`, `error` | `ok` solo si la consulta real de salud tuvo éxito. |
| `database` | `Literal["connected", "unavailable"]` | `connected`, `unavailable` | `connected` corresponde a `status="ok"`; `unavailable` a `status="error"`. |

El cuerpo HTTP es exactamente `{"status": "ok", "database": "connected"}` en éxito y
`{"status": "error", "database": "unavailable"}` en fallo. La CLI emite el mismo objeto JSON.

### `RepositoryUnavailableError` (`src/application/ports.py`, nuevo)

Excepción neutral que indica un fallo de conectividad o timeout del motor, sin exponer el driver a
la aplicación. Los adaptadores la lanzan con `raise ... from exc`; `IncidentService` la captura y
la traduce a `HealthReport` no disponible. Cualquier otra excepción no se captura.

### `IncidentRepositoryPort` (`src/application/ports.py`, sin cambios de firma)

Los cinco métodos se conservan:

- `save_incident(incident, duplicate_group_key=None) -> None`
- `get_incident(incident_id) -> Incident | None`
- `find_open_duplicates(duplicate_group_key) -> list[Incident]`
- `list_active_incidents(component_filter=None) -> list[Incident]`
- `check_health() -> bool`

`check_health()` devuelve `True` si la consulta real respondió, `False` si el adaptador determina
que no hay conectividad y lanza `RepositoryUnavailableError` ante un fallo de conexión o timeout
que deba clasificarse como no disponible.

## Configuración de origen de datos

| `DATABASE_URL` | Adaptador | Efecto |
|---|---|---|
| Ausente (`None`) | SQLite | `sqlite:///:memory:`; base efímera para desarrollo y pruebas. |
| `""` | Ninguno | `ValueError` de configuración al construir el repositorio; no se sirve tráfico. |
| `sqlite:///...` | SQLite | Archivo o `:memory:` según la ruta indicada. |
| `postgresql://...` | PostgreSQL | Conexión perezosa al DSN indicado mediante `psycopg`. |
| Cualquier otro esquema | Ninguno | `ValueError` de configuración; no se elige un motor por defecto. |

`create_repository(database_url)` aplica esta tabla. `get_incident_repository()` lee
`DATABASE_URL` con `os.getenv` y delega; así distingue ausencia de cadena vacía.

## Esquema PostgreSQL

El DDL es idempotente y se ejecuta en la primera conexión. Las columnas y la semántica replican el
esquema SQLite vigente para preservar `IncidentRepositoryPort`.

```text
incidents (
  incident_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  raw_text TEXT,
  component TEXT NOT NULL,
  severity TEXT NOT NULL,
  recommended_team TEXT,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  resolved_at TEXT,
  duplicate_group_key TEXT
)

incident_duplicates (
  incident_id TEXT PRIMARY KEY,
  duplicate_group_key TEXT NOT NULL
)

sla_policies (
  severity TEXT PRIMARY KEY,
  max_resolution_minutes INTEGER NOT NULL,
  operates_24x7 INTEGER NOT NULL
)

CREATE INDEX IF NOT EXISTS idx_incidents_dup_key
  ON incidents (duplicate_group_key, status);

CREATE INDEX IF NOT EXISTS idx_incidents_component_status
  ON incidents (component, status);
```

`incident_duplicates` se conserva por compatibilidad con H002; la fuente de verdad para duplicados
es `incidents.duplicate_group_key`. `sla_policies` se siembra desde `SLA_POLICY_TABLE` con
`INSERT ... ON CONFLICT (severity) DO UPDATE SET max_resolution_minutes = EXCLUDED..., 
operates_24x7 = EXCLUDED...`.

## Operaciones SQL del adaptador PostgreSQL

| Método | SQL | Reglas |
|---|---|---|
| `save_incident` | `INSERT INTO incidents (...) VALUES (%s...) ON CONFLICT (incident_id) DO UPDATE SET ...` | Escribe `raw_text`, `recommended_team` y `duplicate_group_key`; si la clave no es `None`, hace upsert en `incident_duplicates` con `ON CONFLICT (incident_id) DO UPDATE`. |
| `get_incident` | `SELECT ... FROM incidents WHERE incident_id = %s` | Reconstruye `Incident`; `raw_text` NULL se convierte en `""`. |
| `find_open_duplicates` | `SELECT ... WHERE duplicate_group_key = %s AND status IN ('OPEN','IN_PROGRESS','ESCALATION_REQUIRED') ORDER BY incident_id ASC` | Igualdad exacta; RESOLVED excluido; usa `idx_incidents_dup_key`. |
| `list_active_incidents` | `SELECT ... FROM incidents i INNER JOIN sla_policies sp ON sp.severity = i.severity WHERE i.status IN ('OPEN','IN_PROGRESS') [AND i.component = %s] ORDER BY i.created_at ASC, i.incident_id ASC` | Solo OPEN/IN_PROGRESS; filtro exacto opcional por componente; mismo orden que SQLite. |
| `check_health` | `SELECT 1 AS ok` | Conexión real con presupuesto total de 5 s (`connect_timeout` más `statement_timeout` restante); `dict_row["ok"] == 1`; cierra la conexión en `finally`. |

Todo el SQL usa marcadores `%s`; no se interpola ninguna entrada en la cadena. No se usa ORM.

## Marcas de tiempo y reconstrucción

- Escritura: `incident.created_at.isoformat()` y `incident.resolved_at.isoformat()` si existe.
- Lectura: `datetime.fromisoformat(...)`; `resolved_at` NULL se conserva como `None`.
- `raw_text` NULL se reconstruye como `""`.
- No se usan tipos temporales nativos ni funciones de base de datos para el SLA.

## DTOs de los adaptadores inbound

### `HealthResponse` (`src/adapters/inbound/api/schemas.py`, nuevo)

```text
status: Literal["ok", "error"]
database: Literal["connected", "unavailable"]
```

`GET /health` devuelve 200 cuando `status="ok"` y 503 cuando `status="error"`. La CLI no usa el
esquema Pydantic; serializa el mismo diccionario del servicio con `json.dumps`.

## Máquina de estados

No se introduce una máquina de estados nueva. El ciclo de vida de `Incident` y las reglas de
escalamiento siguen en `src/domain/sla_calculator.py` (ADR-002), sin cambios. La salud no persiste
estado: cada consulta refleja el resultado actual del motor.

## Validaciones y errores

| Situación | Resultado |
|---|---|
| `DATABASE_URL` ausente | SQLite en memoria; sin error. |
| `DATABASE_URL=""` | `ValueError` con mensaje explícito al construir el repositorio; arranque detenido. |
| Esquema distinto de `sqlite:///` o `postgresql://` | `ValueError` con mensaje explícito; arranque detenido. |
| `check_health()` devuelve `False` | `HealthReport` no disponible; HTTP 503 / CLI 1. |
| Conectividad o timeout | `RepositoryUnavailableError`; `HealthReport` no disponible; HTTP 503 / CLI 1. |
| Error ajeno a conectividad | La excepción se propaga; no se reporta como base no disponible (HTTP 500 en REST). |
| Consulta de salud exitosa | `HealthReport` disponible; HTTP 200 / CLI 0. |
