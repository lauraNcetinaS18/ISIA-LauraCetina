# Contrato HTTP: `GET /health`

**Feature**: `004-postgres-container-runtime` | **Plan**: [../plan.md](../plan.md)

## Solicitud

```http
GET /health
```

- Sin cuerpo.
- Sin autenticación: es una sonda operativa para orquestación.
- Sin parámetros de consulta.
- No depende del estado de un chequeo anterior.

## Respuesta exitosa

```http
HTTP/1.1 200 OK
Content-Type: application/json
```

```json
{"status": "ok", "database": "connected"}
```

Condición: la consulta real de salud (`SELECT 1` en el motor activo) respondió correctamente.

## Respuesta de base no disponible

```http
HTTP/1.1 503 Service Unavailable
Content-Type: application/json
```

```json
{"status": "error", "database": "unavailable"}
```

Se devuelve cuando:

- `check_health()` del adaptador devuelve `False`, o
- el adaptador lanza `RepositoryUnavailableError` por fallo de conexión o timeout, o
- la consulta supera el límite de 5 segundos.

El cuerpo es exactamente el mismo para los tres casos. No se devuelve 500 por un fallo de
conectividad.

## Errores ajenos a conectividad

Si el adaptador propaga una excepción no relacionada con la conexión, el caso de uso no la
enmascara: REST responde 500 y no presenta el cuerpo de base no disponible.

## Uso en orquestación

El healthcheck del servicio `api` en `docker-compose.yml` consulta este endpoint y considera
saludable solo la respuesta 200. Un 503 mantiene el contenedor como no saludable.
