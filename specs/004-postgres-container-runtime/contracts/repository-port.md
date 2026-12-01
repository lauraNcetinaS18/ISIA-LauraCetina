# Contrato: `IncidentRepositoryPort`

**Feature**: `004-postgres-container-runtime` | **Plan**: [../plan.md](../plan.md)

## Alcance

SQLite y PostgreSQL implementan exactamente el mismo puerto de aplicación. Ningún adaptador
reimplementa triaje, severidad, equipo, duplicados ni SLA. El dominio y la aplicación no importan
`sqlite3`, `psycopg` ni tipos de driver.

## Métodos

### `save_incident(incident: Incident, duplicate_group_key: str | None = None) -> None`

- Inserta o actualiza el incidente por `incident_id`.
- PostgreSQL usa `INSERT ... ON CONFLICT (incident_id) DO UPDATE`; SQLite conserva su semántica de
  reemplazo.
- Persiste `title`, `raw_text`, `component`, `severity`, `recommended_team`, `status`,
  `created_at`, `resolved_at` y `duplicate_group_key`.
- Si `duplicate_group_key` no es `None`, mantiene sincronizada `incident_duplicates`.

### `get_incident(incident_id: str) -> Incident | None`

- Devuelve el incidente reconstruido o `None`.
- `raw_text` NULL se reconstruye como `""`.
- Las marcas ISO 8601 se convierten con `datetime.fromisoformat`.

### `find_open_duplicates(duplicate_group_key: str) -> list[Incident]`

- Filtra por igualdad exacta de `duplicate_group_key`.
- Incluye `OPEN`, `IN_PROGRESS` y `ESCALATION_REQUIRED`; excluye `RESOLVED`.
- Ordena por `incident_id` ascendente.
- PostgreSQL usa `%s` y el índice `idx_incidents_dup_key (duplicate_group_key, status)`.

### `list_active_incidents(component_filter: str | None = None) -> list[Incident]`

- Incluye solo `OPEN` e `IN_PROGRESS`.
- Aplica filtro exacto por `component` cuando se proporciona.
- Ordena por `created_at` ascendente y, como desempate, `incident_id` ascendente.
- No altera el resumen de H002.

### `check_health() -> bool`

- Ejecuta una consulta real de ida y vuelta: `SELECT 1 AS ok` en PostgreSQL y `SELECT 1` en
  SQLite.
- Devuelve `True` si la consulta respondió y `False` si el adaptador determina que no hay
  conectividad.
- Lanza `RepositoryUnavailableError` ante un fallo de conexión o timeout que deba clasificarse
  como no disponible.
- No reutiliza resultados previos ni simula la conexión.
- PostgreSQL comparte un presupuesto total de 5 segundos: `connect_timeout=5` y, tras conectar,
  `statement_timeout` igual al tiempo restante antes de ejecutar `SELECT 1 AS ok`.

## Error neutral

`RepositoryUnavailableError(RuntimeError)` se define en `src/application/ports.py`. Los adaptadores
lo lanzan con `raise ... from exc` solo para fallos de conectividad o timeout. La aplicación lo
captura; cualquier otra excepción se propaga para no enmascarar errores ajenos a la conexión.

## Restricciones de implementación

- SQL parametrizado con marcadores `?` en SQLite y `%s` en PostgreSQL; nunca interpolación de
  cadenas.
- Sin ORM.
- SQL y drivers confinados a `src/adapters/outbound/`.
- Marcas de tiempo ISO 8601 en `TEXT` en ambos motores.
- La fábrica `create_repository(database_url)` es el único punto de selección.
