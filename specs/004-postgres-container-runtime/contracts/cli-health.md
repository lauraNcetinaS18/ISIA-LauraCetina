# Contrato CLI: `health`

**Feature**: `004-postgres-container-runtime` | **Plan**: [../plan.md](../plan.md)

## Invocación

```bash
uv run python -m src.adapters.inbound.cli health
```

- Sin opciones ni argumentos.
- Construye `IncidentService` con el repositorio seleccionado por `DATABASE_URL`.
- Usa el mismo caso de uso que `GET /health`.

## Salida estándar

Siempre emite un único objeto JSON, equivalente al cuerpo HTTP del mismo estado.

Éxito:

```json
{"status": "ok", "database": "connected"}
```

Fallo de conectividad:

```json
{"status": "error", "database": "unavailable"}
```

## Salida de error

En fallo de conectividad, además del JSON por `stdout`, emite un diagnóstico humano por `stderr`:

```text
Error: base de datos no disponible
```

En éxito no escribe en `stderr`.

## Códigos de salida

| Estado | `stdout` | `stderr` | Exit code |
|---|---|---|---|
| Base disponible | JSON `ok/connected` | Vacío | `0` |
| Base no disponible (`False`, conexión o timeout) | JSON `error/unavailable` | Diagnóstico humano | `1` |
| Configuración inválida (`DATABASE_URL=""` o esquema no admitido) | — | Error de configuración explícito | `1` |
| Error ajeno a conectividad | — | Excepción propagada por el proceso | Distinto de `0` |

La CLI no reinterpreta el estado ni vuelve a consultar la base: serializa el resultado de
`IncidentService.check_health()`.
