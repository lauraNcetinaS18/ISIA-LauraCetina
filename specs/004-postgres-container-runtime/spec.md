# Feature Specification: Persistencia PostgreSQL y runtime en contenedores

**Feature Branch**: `004-postgres-container-runtime`

**Created**: 2026-12-01

**Status**: Draft

**Input**: User description: "El equipo de Plataforma necesita preparar IncidentOps para ejecutarse en contenedores con una base de datos relacional dedicada y exponer un chequeo real de salud de conectividad, manteniendo SQLite para desarrollo local y pruebas, seleccionando el motor por DATABASE_URL y conservando la arquitectura hexagonal y el contrato IncidentRepositoryPort."

## Clarifications

### Session 2026-12-01

- Q: ¿Cómo debe manejar `check_health()` un error inesperado de conexión y dónde se traduce a no disponible? → A: El adaptador propaga la excepción; el caso de uso de salud la clasifica como fallo de conectividad y la traduce a HTTP 503 / CLI 1, sin enmascarar errores ajenos a la conexión.
- Q: ¿Qué debe ocurrir si `DATABASE_URL` está vacía o usa un esquema no admitido? → A: El arranque falla con un error de configuración explícito; solo la ausencia total de la variable usa SQLite en memoria.
- Q: ¿El chequeo de salud debe tener un tiempo máximo de espera? → A: Sí, 5 segundos; al agotarse se responde 503 / exit 1 y no se deja la solicitud pendiente.
- Q: ¿Cómo se comportan las pruebas PostgreSQL sin Docker ni servidor local? → A: Son opt-in; se omiten sin fallo cuando no hay servidor y se ejecutan cuando el entorno lo provee.
- Q: ¿Dónde se emiten el JSON y el diagnóstico del comando `health` en fallo? → A: JSON por stdout, diagnóstico humano por stderr y código de salida 1.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Verificar la salud del servicio por HTTP (Priority: P1)

Como operador de plataforma, quiero consultar `GET /health` y obtener el estado real
de conectividad con la base de datos configurada, para saber si el servicio puede
atender operaciones que dependen de persistencia.

**Why this priority**: Es la señal operativa principal del hito. Sin ella, un
contenedor podría parecer saludable mientras su base de datos es inalcanzable, y la
orquestación tomaría decisiones de despliegue con información falsa.

**Independent Test**: Se puede validar de forma aislada iniciando el servicio con una
base alcanzable y con una base inalcanzable, y comparando el código HTTP y el cuerpo
JSON de ambas respuestas.

**Acceptance Scenarios**:

1. **Given** que la base de datos configurada está disponible y responde a una
   consulta de ida y vuelta, **When** se solicita `GET /health`, **Then** se devuelve
   HTTP 200 con el cuerpo `{"status": "ok", "database": "connected"}`.
2. **Given** que el adaptador de persistencia no puede conectarse, ya sea porque
   `check_health()` retorna `False` o porque propaga una excepción de conexión,
   **When** se solicita `GET /health`, **Then** el caso de uso de salud traduce el
   fallo a no disponible y se devuelve HTTP 503 con el cuerpo
   `{"status": "error", "database": "unavailable"}`.
3. **Given** que la consulta de salud a la base de datos supera el límite de 5
   segundos, **When** se solicita `GET /health`, **Then** se devuelve HTTP 503 con el
   mismo cuerpo de error y la solicitud no queda bloqueada.
4. **Given** que el proceso de la API está vivo pero la base de datos dejó de
   responder después del arranque, **When** se solicita `GET /health`, **Then** la
   respuesta refleja el fallo con HTTP 503 y no reutiliza un estado saludable previo.

---

### User Story 2 - Verificar la salud desde la terminal (Priority: P2)

Como ingeniero de guardia, quiero ejecutar el comando `health` y obtener el mismo
diagnóstico de conectividad que por HTTP, para comprobar el servicio desde la
terminal sin cambiar de canal ni reinterpretar resultados.

**Why this priority**: La terminal es el segundo canal operativo del proyecto. Una
divergencia entre ambos canales produciría diagnósticos distintos sobre el mismo
sistema.

**Independent Test**: Se puede validar de forma aislada ejecutando `health` contra la
misma configuración de base de datos usada por HTTP y comparando el JSON y el código
de salida de éxito y de fallo.

**Acceptance Scenarios**:

1. **Given** que la base de datos configurada está disponible, **When** se ejecuta el
   comando `health`, **Then** la salida estándar emite el mismo JSON que la respuesta
   HTTP de éxito y termina con código de salida 0.
2. **Given** que la base de datos configurada es inalcanzable, **When** se ejecuta el
   comando `health`, **Then** el JSON de fallo se emite por la salida estándar, el
   diagnóstico humano por la salida de error y el proceso termina con código de salida
   1.

---

### User Story 3 - Seleccionar el motor de persistencia por configuración (Priority: P2)

Como ingeniero de plataforma, quiero que la misma aplicación use SQLite o PostgreSQL
según la configuración del entorno, para desarrollar y probar localmente sin servicios
externos y desplegar en producción contra una base dedicada sin cambiar el código.

**Why this priority**: Es la condición que permite reutilizar una sola base de código
en desarrollo, pruebas y producción, manteniendo el dominio y los casos de uso
independientes del motor.

**Independent Test**: Se puede validar de forma aislada configurando cada variante de
origen de datos y comprobando que el chequeo de salud consulta el motor seleccionado,
sin modificar código ni recompilar.

**Acceptance Scenarios**:

1. **Given** una configuración de origen de datos con esquema `postgresql://`, **When**
   se inicializa el servicio, **Then** el adaptador activo es PostgreSQL y el chequeo
   de salud consulta esa base.
2. **Given** una configuración de origen de datos con esquema `sqlite:///`, **When** se
   inicializa el servicio, **Then** el adaptador activo es SQLite y el chequeo de salud
   consulta esa base.
3. **Given** que la variable de configuración no está definida, **When** se inicializa
   el servicio, **Then** se usa SQLite en memoria y las pruebas locales funcionan sin
   Docker ni servicios externos.
4. **Given** una configuración vacía o con un esquema no admitido, **When** se
   inicializa el servicio, **Then** el arranque falla con un error de configuración
   explícito y no se selecciona otro motor de forma silenciosa.

---

### User Story 4 - Orquestar api y base de datos de forma reproducible (Priority: P2)

Como miembro del equipo de Plataforma, quiero levantar la API y PostgreSQL con una
orquestación reproducible de dos servicios, para desplegar el sistema en contenedores
con una base dedicada y verificar su disponibilidad de extremo a extremo.

**Why this priority**: El hito exige un runtime reproducible. Sin una topología de dos
servicios con dependencia de salud, la API podría arrancar antes que la base y el
entorno no sería desplegable ni verificable.

**Independent Test**: Se puede validar de forma aislada partiendo de un entorno limpio,
iniciando los dos servicios y comprobando que la base alcanza su estado saludable con
`pg_isready`, que la API espera ese estado y que su propio chequeo de salud pasa por
`/health`.

**Acceptance Scenarios**:

1. **Given** un entorno limpio con la configuración de orquestación, **When** se
   inician los dos servicios, **Then** la base de datos PostgreSQL arranca con su
   volumen persistente y su healthcheck mediante `pg_isready`, la API espera a que la
   base esté saludable mediante `depends_on` con `service_healthy`, y el healthcheck de
   la API consulta `/health` y pasa.
2. **Given** que la base de datos tarda más que la API en estar lista, **When** se
   inicia el entorno, **Then** la API no se considera saludable hasta que la base esté
   disponible y su chequeo de conectividad real tenga éxito.

---

### Edge Cases

- Base de datos inalcanzable al arrancar: la API no se considera saludable ni acepta
  tráfico hasta que la base esté disponible; su healthcheck falla y la orquestación
  reintenta o marca el servicio como no saludable.
- Base de datos que deja de responder después de un arranque exitoso: `/health` pasa de
  HTTP 200 a HTTP 503 y la CLI pasa de código 0 a código 1.
- Excepción de conexión propagada por el adaptador: el caso de uso de salud la clasifica
  como no disponible y responde 503 / exit 1; los errores ajenos a la conectividad no se
  enmascaran como fallo de base.
- Consulta de salud que supera 5 segundos: se agota el tiempo máximo, se responde HTTP
  503 / exit 1 y no se deja la solicitud pendiente.
- Salida de la CLI ante fallo: el JSON va por la salida estándar, el diagnóstico humano
  por la salida de error y el código de salida es 1.
- Configuración de origen de datos ausente: se usa SQLite en memoria, apropiado para
  desarrollo y pruebas locales; no se asume persistencia entre procesos.
- Configuración vacía o con esquema no admitido: el arranque falla con un error
  explícito; no se elige un motor por defecto que oculte la configuración inválida.
- Base de datos reiniciada con volumen persistente: los datos almacenados sobreviven
  al reinicio del servicio de base de datos.
- Chequeos repetidos: cada consulta de salud refleja el estado actual; no se reutiliza
  un resultado anterior ni se simula la conexión.
- Paridad temporal: una marca de tiempo almacenada y recuperada por cualquiera de los
  dos motores conserva el mismo instante y formato ISO 8601.
- Pruebas locales: la suite principal se ejecuta completa con SQLite en memoria, sin
  Docker y sin PostgreSQL. Las pruebas específicas del adaptador PostgreSQL son opt-in:
  se omiten sin fallo cuando no hay servidor y se ejecutan cuando el entorno lo provee.
- Regresión: los endpoints, comandos y resultados deterministas de los hitos 001, 002
  y 003 no cambian.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El sistema DEBE exponer el chequeo de salud por HTTP mediante
  `GET /health` y por terminal mediante el comando `health`, delegando ambos canales en
  la misma comprobación de conectividad del adaptador de persistencia.
- **FR-002**: Cuando la base de datos configurada esté disponible, el canal HTTP DEBE
  responder HTTP 200 con el cuerpo exacto
  `{"status": "ok", "database": "connected"}`.
- **FR-003**: Cuando el adaptador de persistencia no pueda conectarse, ya sea porque
  `check_health()` retorne `False` o porque propague una excepción de conexión, el canal
  HTTP DEBE responder HTTP 503 con el cuerpo exacto
  `{"status": "error", "database": "unavailable"}`.
- **FR-004**: El chequeo de salud DEBE ejecutar una consulta real de ida y vuelta
  (`SELECT 1`) sobre la base configurada, con un tiempo máximo de espera de 5 segundos.
  No DEBE limitarse a confirmar que el proceso está vivo, ni reutilizar un resultado
  previo, ni simular la conexión. Si se agota el tiempo, el resultado DEBE tratarse como
  no disponible.
- **FR-005**: El adaptador DEBE propagar los errores inesperados de conexión en lugar de
  ocultarlos; el caso de uso de salud DEBE clasificarlos como no disponible y
  traducirlos a HTTP 503 / CLI 1. Los errores no relacionados con la conectividad NO
  DEBEN enmascararse como fallo de base y el sistema NO DEBE reportar un estado
  saludable ante una base inalcanzable.
- **FR-006**: El comando `health` DEBE emitir el mismo JSON que el canal HTTP para el
  mismo estado por la salida estándar, enviar el diagnóstico humano por la salida de
  error y terminar con código de salida 0 cuando haya conectividad y con código de
  salida 1 cuando no la haya.
- **FR-007**: La selección del motor DEBE realizarse mediante la configuración de
  origen de datos: un esquema `postgresql://` DEBE seleccionar PostgreSQL, un esquema
  `sqlite:///` DEBE seleccionar SQLite y la ausencia total de la variable DEBE
  seleccionar SQLite en memoria (`sqlite:///:memory:`). Una cadena vacía NO cuenta como
  ausencia.
- **FR-008**: SQLite y PostgreSQL DEBEN implementar el mismo
  `IncidentRepositoryPort` con los cinco métodos del contrato (`save_incident`,
  `get_incident`, `find_open_duplicates`, `list_active_incidents` y `check_health`) y
  preservar su comportamiento observable: mismos resultados, filtros de estado,
  criterios de duplicado y orden determinista. Ningún adaptador DEBE reimplementar
  reglas de severidad, equipo, duplicados o SLA.
- **FR-009**: La persistencia NO DEBE usar ORM. DEBE usar SQL parametrizado con
  marcadores de posición (nunca interpolación de cadenas) confinado a los adaptadores, y
  PostgreSQL DEBE utilizar `psycopg` (`psycopg[binary]`) como driver.
- **FR-010**: Las marcas de tiempo DEBEN almacenarse como ISO 8601 en `TEXT` en ambos
  motores para preservar la paridad temporal; la conversión a `datetime` DEBE ocurrir
  en el adaptador y el cálculo de SLA DEBE permanecer en el dominio.
- **FR-011**: El servicio DEBE incluir una imagen de contenedor construida sobre
  `python:3.12-slim`, con las dependencias instaladas mediante `uv`.
- **FR-012**: El contexto de construcción DEBE excluir artefactos locales, cachés,
  entornos virtuales, bases de datos locales y secretos mediante un `.dockerignore`
  limpio.
- **FR-013**: La orquestación DEBE definir exactamente dos servicios, `db` y `api`.
- **FR-014**: El servicio `db` DEBE usar la imagen `postgres:16-alpine`, un volumen
  persistente y un healthcheck basado en `pg_isready`.
- **FR-015**: El servicio `api` DEBE recibir la configuración de origen de datos
  apuntando al servicio `db`, DEBE depender de `db` con `service_healthy` y DEBE tener
  un healthcheck que consulte `/health`.
- **FR-016**: Una cadena vacía o un esquema de configuración distinto de `sqlite:///` y
  `postgresql://` DEBE rechazarse al arrancar con un error de configuración explícito; no
  DEBE seleccionarse otro motor de forma silenciosa. Solo la ausencia total de la
  variable habilita SQLite en memoria.
- **FR-017**: La funcionalidad NO DEBE modificar las reglas de dominio, los contratos de
  los hitos 001, 002 y 003, ni el comportamiento existente de la API y la CLI.
- **FR-018**: La suite local DEBE poder ejecutarse completa sin Docker y sin PostgreSQL,
  usando SQLite en memoria cuando la variable no está definida. Las pruebas específicas
  del adaptador PostgreSQL DEBEN ser opt-in: se omiten sin fallo cuando no hay servidor
  disponible y se ejecutan cuando el entorno lo provee.

### Non-Functional Requirements

- **NFR-001**: La arquitectura hexagonal DEBE permanecer intacta: el dominio y la
  aplicación NO DEBEN importar drivers de base de datos, contenedores ni frameworks; los
  adaptadores DEBEN implementar los puertos de aplicación.
- **NFR-002**: La verificación de salud DEBE ser una señal operativa fiable, actual y
  acotada en el tiempo (máximo 5 segundos), apta para healthchecks de orquestación, sin
  falsos positivos cuando la base no está disponible y sin convertir fallos de
  conectividad en errores 500.
- **NFR-003**: La misma aplicación DEBE funcionar con ambos motores sin cambios de
  código, solo modificando la configuración del entorno.
- **NFR-004**: La suite de pruebas local DEBE ser independiente de Docker y de
  servicios externos, para mantener retroalimentación rápida y determinista. Las pruebas
  de PostgreSQL son opt-in y no bloquean la ejecución local cuando no hay servidor.
- **NFR-005**: El entorno de contenedores DEBE ser reproducible desde cero y respetar
  el orden de disponibilidad entre base de datos y API.
- **NFR-006**: La representación temporal DEBE conservar el instante y la paridad entre
  motores en escritura y lectura.
- **NFR-007**: Las credenciales de base de datos DEBEN provenir de configuración de
  entorno y NO DEBEN incluirse en el código, la imagen ni el contexto de construcción.
- **NFR-008**: Solo se admiten dos motores; incorporar un tercero DEBE requerir un ADR
  previo, sin debilitar la frontera de los adaptadores ni la prohibición de ORM.
- **NFR-009**: El cambio NO DEBE introducir regresiones en los hitos 001, 002 y 003 ni
  alterar sus resultados deterministas.
- **NFR-010**: Una configuración de origen de datos inválida DEBE detectarse al arrancar
  y no DEBE presentarse como una caída transitoria de conectividad.
- **NFR-011**: La CLI DEBE preservar una salida estándar consumible (JSON) y reservar la
  salida de error para diagnóstico humano, incluso en fallos de conectividad.

### Key Entities *(include if feature involves data)*

- **Informe de salud**: Resultado de la verificación de conectividad; contiene el
  estado general del servicio y el estado de la base de datos, incluido el caso de
  tiempo agotado o excepción de conexión.
- **Adaptador de persistencia**: Implementación intercambiable de
  `IncidentRepositoryPort` para SQLite o PostgreSQL; expone la comprobación de
  conectividad real y propaga los errores inesperados de conexión.
- **Configuración de origen de datos**: Valor del entorno que determina el motor activo
  y su destino; si está ausente, selecciona SQLite en memoria. Una cadena vacía o un
  esquema no admitido se rechaza al arrancar.
- **Topología de runtime**: Conjunto de dos servicios, API y base de datos, con volumen
  persistente, dependencia de salud y healthchecks.
- **Registro de incidente**: Entidad persistida sin cambios de dominio; sus marcas de
  tiempo se serializan como ISO 8601 en `TEXT` para ambos motores.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: El 100 % de las verificaciones de salud con conectividad disponible
  devuelve HTTP 200 y el contrato exacto de estado saludable.
- **SC-002**: El 100 % de las verificaciones de salud sin conectividad, incluidos
  `check_health()` en `False`, excepciones de conexión y tiempo agotado, devuelve HTTP
  503 (o exit 1 en CLI) y el contrato exacto de estado no disponible, sin falsos
  positivos ni errores 500.
- **SC-003**: El 100 % de los chequeos consulta el estado actual del almacenamiento,
  refleja un cambio de disponibilidad ocurrido después del arranque y respeta el límite
  de 5 segundos.
- **SC-004**: El 100 % de las selecciones de motor coincide con la configuración del
  entorno, sin modificar código entre una selección y otra; el 100 % de las
  configuraciones vacías o no admitidas falla al arrancar con un error explícito.
- **SC-005**: El 100 % de la suite de pruebas local se ejecuta sin Docker y sin un
  servidor de base de datos externo; las pruebas del motor dedicado de producción,
  opt-in, se omiten limpiamente sin servidor y pasan cuando hay uno disponible.
- **SC-006**: El 100 % de los arranques desde un entorno limpio levanta los dos
  servicios en el orden correcto, con la base saludable antes que la API y ambos
  healthchecks en estado saludable.
- **SC-007**: El 100 % de las marcas de tiempo escritas y leídas por cualquiera de los
  dos motores conserva el mismo instante y la representación ISO 8601.
- **SC-008**: Cero regresiones: el 100 % de las pruebas y resultados deterministas de
  los hitos 001, 002 y 003 sigue pasando.
- **SC-009**: El 100 % de los escenarios de aceptación de esta especificación tiene una
  prueba automatizada correspondiente que pasa.
- **SC-010**: El 100 % de las ejecuciones de `health` emite JSON por la salida estándar,
  diagnóstico por la salida de error y el código de salida correspondiente al estado.

## Assumptions

- Las funcionalidades 001, 002 y 003, sus contratos, reglas de dominio y canales HTTP y
  CLI permanecen vigentes y no se modifican en este hito.
- La decisión arquitectónica está respaldada por ADR-004 y por la constitución vigente:
  persistencia dual SQLite/PostgreSQL, sin ORM, con `psycopg[binary]` para PostgreSQL y
  selección mediante `DATABASE_URL`.
- SQLite sigue siendo el motor de desarrollo local y de pruebas; PostgreSQL es el motor
  dedicado de producción.
- La migración de datos existentes entre motores queda fuera de alcance; esta
  funcionalidad entrega la selección de motor, la conectividad y el runtime.
- La estrategia concreta de creación o evolución del esquema se define en la etapa de
  planificación, manteniendo la paridad entre ambos motores y sin usar ORM.
- El chequeo de salud es un endpoint operativo sin autenticación, apto para sondas de
  orquestación; autenticación y autorización de usuarios quedan fuera de alcance.
- El comando `health` emite JSON por la salida estándar, diagnóstico humano por la
  salida de error y usa código de salida 0 en éxito y 1 en fallo de conectividad, en
  línea con el manejo de errores de la CLI existente.
- El chequeo de salud acota la consulta a 5 segundos; este valor es fijo en esta
  funcionalidad y no requiere configuración adicional.
- El adaptador propaga las excepciones inesperadas de conexión y el caso de uso de salud
  las traduce a no disponible; errores ajenos a la conectividad no se enmascaran.
- La ausencia total de la variable de origen de datos usa SQLite en memoria; una cadena
  vacía o un esquema no admitido detiene el arranque con error de configuración.
- Las pruebas específicas del adaptador PostgreSQL son opt-in y se omiten sin fallo en
  entornos locales sin servidor; la suite principal usa SQLite en memoria.
- El entorno de contenedores usa credenciales de desarrollo configurables por entorno;
  los secretos reales de producción se suministran fuera del repositorio y de la imagen.
- No se añade un tercer motor de persistencia; cualquier ampliación futura requiere un
  ADR previo, conforme a la constitución.
- Los healthchecks de orquestación reflejan el estado de conectividad y no sustituyen
  las pruebas de aceptación de la aplicación.
