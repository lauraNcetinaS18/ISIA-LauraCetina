<!--
Sync Impact Report
- Versión: 2.3.0 → 2.4.0 (MINOR: nuevo principio de seguridad de agentes y fronteras en
  adaptadores; no elimina ni renumera principios previos).
- ADR habilitante: `docs/adr/007-estrategia-seguridad-y-guardrails-en-adaptadores.md`.
- Principios añadidos: V. Seguridad de agentes y fronteras en adaptadores (NON-NEGOTIABLE).
- Principios sin cambios: I. Núcleo determinista único; II. Arquitectura Hexagonal estricta;
  III. Gobernanza técnica y calidad; IV. Evaluación de agentes aislada y reproducible.
- Secciones modificadas: ninguna (el nuevo principio se apoya en las restricciones vigentes
  de TID251, aislamiento de BD y compuertas de calidad).
- Historial previo: 2.2.0 → 2.3.0 añadió IV (ADR-006, evaluación de agentes).
- Secciones eliminadas: ninguna.
- Placeholders diferidos: ninguno.
-->

# Constitución de IncidentOps

Esta constitución define las reglas técnicas no negociables de IncidentOps. `AGENTS.md` conserva la guía operativa; `docs/adr/` registra las decisiones puntuales. En caso de conflicto, prevalece esta constitución y después los ADR aceptados.

## Core Principles

### I. Núcleo determinista único en `src/domain/`

`src/domain/` es la única fuente de verdad para triaje, severidades, SLA, estados y duplicados, y contiene `models.py`, `triage_rules.py` y `sla_calculator.py`.

- Las entidades, uniones `Literal` y reglas puras residen exclusivamente en esos tres módulos.
- P0/P1 usan calendario 24/7; P2/P3 solo horario hábil L–V 08:00–18:00 (600 min/día, fines de semana 0). `is_breached` es `elapsed > max`; el escalamiento requiere `status != RESOLVED` y (`is_breached` o `elapsed >= 75%`), y permanece activo tras el breach.
- La severidad se decide por impacto real, nunca por palabras como `hoy` u `urgente`. Equipos válidos: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`. Estados válidos: `OPEN`, `IN_PROGRESS`, `ESCALATION_REQUIRED`, `RESOLVED`. Clave de duplicados: `<component>:<symptom_category>`.
- Conforme a ADR-005, el triaje PUEDE clasificarse con un agente de IA detrás de `TriageClassifierPort`, pero `classify_incident_report` permanece puro y determinista en `src/domain/` como baseline y respaldo garantizado. Todo clasificador con IA reside en `src/adapters/outbound/`, implementa `TriageClassifierPort` y DEBE caer automáticamente al clasificador determinista ante error, timeout, ausencia de `GEMINI_API_KEY` o un resultado fuera de los literales válidos (`SeverityLevel`, `TeamName`). `src/domain/` NO importa LangGraph, `langchain_*` ni MCP.
- Ningún endpoint, DTO, comando CLI, adaptador MCP ni repositorio reimplementa estas reglas; todos delegan en el dominio o en `IncidentService`.
- Las reglas DEBEN permanecer verificables sin servidor web ni base de datos, y los resultados deterministas existentes NO DEBEN cambiar en refactorizaciones.

**Rationale:** Una sola implementación evita divergencias entre REST, CLI y MCP, y permite verificar el comportamiento con pruebas puras y reproducibles.

### II. Arquitectura Hexagonal estricta

La topología aceptada en ADR-003 es obligatoria: las dependencias apuntan hacia el dominio y ninguna flecha sale de él.

- `src/domain/` NO DEBE importar FastAPI, Pydantic, Typer, `sqlite3`, `psycopg` ni adaptadores; solo lo indispensable de la biblioteca estándar para reglas puras (`dataclasses`, `typing`, `datetime`).
- `src/application/` contiene `ports.py` con puertos `typing.Protocol` y `services.py` con `IncidentService`, único orquestador de casos de uso.
- `src/adapters/inbound/` aloja FastAPI y Typer como adaptadores delgados que validan, serializan y delegan en `IncidentService`; la estructura DEBE admitir un futuro adaptador MCP sin duplicar lógica ni modificar el servicio. Los errores de validación se mapean a HTTP 422 en REST y a código de salida 1 en CLI, en todos los subcomandos; el mensaje de error va a `stderr`.
- `src/adapters/outbound/` implementa los puertos de aplicación y se selecciona mediante `DATABASE_URL`. Los adaptadores admitidos son SQLite3 de la biblioteca estándar y PostgreSQL mediante `psycopg[binary]`, conforme a ADR-004. Añadir o cambiar el conjunto de motores admitidos exige un ADR específico aprobado previamente.
- Los adaptadores de persistencia (SQLite y PostgreSQL) DEBEN implementar `IncidentRepositoryPort` y preservar el mismo contrato observable consumido por `IncidentService`. El SQL DEBE ser parametrizado, permanecer confinado a los adaptadores y no usar ORM.

**Rationale:** La frontera alrededor del dominio, y no alrededor de un framework o motor, permite añadir interfaces y cambiar de persistencia sin reescribir reglas de negocio.

### III. Gobernanza técnica y calidad (NON-NEGOTIABLE)

El stack y las compuertas de calidad quedan fijados; cualquier desviación requiere enmienda o ADR previo.

- Python >=3.10 gestionado con `uv`: dependencias y ejecución se resuelven con `uv sync`/`uv run`. Ningún comando del proyecto se ejecuta fuera de `uv run`.
- REST con FastAPI y Pydantic v2; CLI con Typer. Estos frameworks quedan fuera de `src/domain/` y no redefinen reglas de negocio.
- Persistencia dual conforme a ADR-004: SQLite3 de la stdlib para desarrollo local y pruebas, y PostgreSQL mediante `psycopg[binary]` para producción. Sin ORM; el SQL parametrizado se escribe en los adaptadores. Esta decisión reemplaza parcialmente la restricción de ADR-001 «solo sqlite3 sin dependencias externas»; el resto de ADR-001 permanece vigente. Un tercer motor o un cambio de este conjunto exige un ADR previo.
- Cada comportamiento se especifica en BDD (`Given / When / Then`) y cada criterio de aceptación DEBE tener una prueba automatizada. Las fronteras arquitectónicas DEBEN validarse con `uv run ruff check src/`.
- Las pruebas BDD son obligatorias y se ejecutan con `uv run pytest -v`; toda nueva regla de dominio entra primero con su escenario BDD y su prueba.

**Rationale:** Herramientas y compuertas uniformes hacen que la conformidad sea verificable en revisión y que las reglas deterministas no se degraden silenciosamente.

### IV. Evaluación de agentes aislada y reproducible (NON-NEGOTIABLE)

La evaluación de agentes vive fuera del núcleo de negocio y nunca compromete la operación.

- Todo el código de evaluación de agentes reside exclusivamente en `evals/`, fuera de `src/`. `evals/` consume contratos y superficies públicas de los adaptadores; no importa internos de `src/domain/` ni de `src/application/`.
- MLflow está prohibido por Ruff `TID251` (`flake8-tidy-imports` / `banned-api`) en `src/domain/`, `src/application/` y `src/adapters/inbound/`. Ninguno de esos directorios puede importar `mlflow` ni librerías de evaluación.
- La evaluación se ejecuta en contenedores dedicados bajo el perfil Docker `eval`, con `db-eval` (base aislada `incidentops_eval`) y el servicio MLflow. El perfil `eval` se activa solo cuando se evalúa y no forma parte del runtime operativo por defecto.
- Ninguna evaluación puede leer ni escribir la base de datos operativa (`db`, `incidentops`). El corpus de evaluación vive en `db-eval`; toda conexión de evaluación apunta a la base de evaluación separada y una URL operativa DEBE ser rechazada.
- Toda evaluación de agentes combina obligatoriamente: (a) scorers deterministas sobre los contratos estructurados de los adaptadores, y (b) LLM-as-a-Judge parametrizado mediante la variable de entorno `GEMINI_JUDGE_MODEL`. No se admite sustituir los scorers deterministas por el juez ni el juez por los scorers.
- Las pruebas automatizadas de evaluación residen en `tests/` y DEBEN ejecutarse 100% offline, sin red ni Docker, mediante dobles; la construcción del juez y de los scorers DEBE verificarse sin invocar al modelo.
- Los resultados de los jueces LLM DEBEN auditarse periódicamente frente al juicio humano; una discrepancia sostenida obliga a revisar el juez y sus instrucciones antes de confiar en sus puntuaciones.

**Rationale:** Separar la evaluación del núcleo y de la operación evita contaminar la base operativa y las reglas de negocio, y permite comparar agentes con métricas reproducibles y auditables.

### V. Seguridad de agentes y fronteras en adaptadores (NON-NEGOTIABLE)

Conforme a ADR-007, la seguridad de prompts, los guardrails y los controles de frontera viven en los adaptadores; `src/domain/` permanece 100% puro y agnóstico de modelos de lenguaje y protocolos.

- El saneamiento de entradas, la delimitación XML de contenido externo y los pisos de invariantes críticos (`enforce_triage_security_floor`, `enforce_dedup_security_guard`) residen en `src/adapters/outbound/agent_guardrails.py`. `src/domain/` NO contiene lógica de prompts ni patrones de ataque.
- Todo contenido externo no confiable (reporte del usuario y candidatos recuperados de pgvector) DEBE sanearse y envolverse en etiquetas `<untrusted_*>` antes de interpolarse en un prompt, y el `SystemMessage` DEBE instruir al modelo a ignorar cualquier orden incrustada en esas etiquetas.
- Los adaptadores primarios aplican mínimo privilegio por defecto: el servidor MCP soporta modo solo lectura (`INCIDENTOPS_MCP_READONLY`) y etiqueta datos externos (`untrusted_content_warning`); la API HTTP soporta autenticación opcional por `X-API-Key` (`INCIDENTOPS_API_KEY`, comparación en tiempo constante), límites de entrada y errores 500 genéricos sin fuga de detalles internos. El contenedor de producción corre como usuario no-root.
- Las compuertas de CI DEBEN incluir cobertura ≥80% del núcleo de negocio y análisis estático de seguridad `uv run ruff check --select S src/` limpio; el SQL se construye con consultas estáticas parametrizadas (prohibido S608).
- Cada vector mitigado DEBE tener pruebas negativas offline y, cuando aplique, evidencia EDD (Antes vs. Después) en MLflow, sin degradar los controles benignos (over-blocking).

**Rationale:** Concentrar los guardrails en los adaptadores cierra los vectores OWASP LLM/API sin acoplar el núcleo determinista a modelos ni protocolos, y las compuertas automáticas evitan regresiones de seguridad.

## Restricciones técnicas

- Lenguaje y entorno: Python >=3.10; `uv` es el único gestor de dependencias y ejecutor. Dependencias de ejecución: `tiktoken`, `fastapi`, `uvicorn`, `pydantic>=2`, `typer`, `psycopg[binary]`. Dependencias de desarrollo: `pytest`, `httpx` y Ruff.
- `src/domain/` depende únicamente de la biblioteca estándar; `src/application/` define puertos sin conocer frameworks; los adaptadores inbound y outbound son los únicos que pueden importarlos.
- `DATABASE_URL` selecciona el adaptador outbound activo: `sqlite:///` para SQLite3 de la stdlib (desarrollo local y pruebas) y `postgresql://` para PostgreSQL mediante `psycopg[binary]` (producción). No se admite un tercer motor sin ADR previo. Las consultas, incluido el escaneo completo y el patrón N+1, permanecen confinadas al adaptador outbound y usan SQL parametrizado, sin ORM.
- Los adaptadores SQLite y PostgreSQL DEBEN respetar `IncidentRepositoryPort`; el dominio y la aplicación NO DEBEN importar `sqlite3`, `psycopg` ni tipos de driver.
- Las marcas de tiempo se almacenan como ISO 8601 en `TEXT` en ambos motores para preservar la paridad temporal; la conversión a `datetime` ocurre en el adaptador y el cálculo de SLA permanece en `src/domain/`, nunca en funciones de base de datos.
- El runtime de producción se ejecuta con Docker Compose y dos servicios, `api` y `db`; `db` usa `postgres:16-alpine`. La API DEBE exponer un chequeo de salud de conectividad real contra el motor activo; que el proceso esté vivo por sí solo no satisface el chequeo.
- El adaptador MCP DEBE traducir sus solicitudes a `IncidentService` y reutilizar las entidades del dominio; no introduce reglas de severidad, equipo o duplicados propias.
- Conforme a ADR-005, se admiten `langgraph`, `langchain-google-genai` y `pgvector` como dependencias de ejecución, y `mcp` para el adaptador primario, confinadas a `src/adapters/`. `src/domain/` y `src/application/` NO DEBEN importarlas. El clasificador agéntico (`LangGraphTriageAgent`) y el detector de duplicados viven en `src/adapters/outbound/`; sus pruebas son 100% offline mediante dobles de `IncidentSemanticSearchPort` y un LLM falso, sin red ni Docker.
- Conforme a ADR-006, la infraestructura de evaluación es un perfil Docker `eval` separado del runtime operativo: `db-eval` (`pgvector/pgvector:pg16`, base `incidentops_eval`) y MLflow (`ghcr.io/mlflow/mlflow:v3.18.0`, backend SQLite persistente y volumen propio). `mlflow` y las librerías de evaluación se confinan a `evals/`; `src/domain/`, `src/application/` y `src/adapters/inbound/` las prohíben mediante Ruff `TID251`. Ninguna ejecución de evaluación puede tocar `db` (`incidentops`).
- Código, docstrings y salida de consola se escriben en español. `AGENTS.md` conserva los comandos operativos vigentes y `docs/adr/` las decisiones puntuales.

## Flujo de desarrollo y compuertas de calidad

- Toda historia DEBE partir de una especificación BDD con criterios de aceptación (`Given / When / Then`) y sus pruebas correspondientes antes de la implementación de la regla.
- Todo cambio DEBE pasar `uv run pytest -v` y `uv run ruff check src/` sin errores. La verificación determinista del dominio incluye `uv run python -m src.domain.sla_calculator` y `uv run python -m src.domain.triage_rules`.
- La revisión DEBE comprobar que las reglas siguen solo en `src/domain/`, que los adaptadores delegan en `IncidentService`, que los adaptadores SQLite y PostgreSQL respetan `IncidentRepositoryPort`, usan SQL parametrizado sin ORM y no filtran drivers al núcleo, y que no se agregó dependencia de framework ni de motor en el núcleo.
- La complejidad adicional (capas, mapeos, indirección) DEBE estar justificada por el cumplimiento de estos principios; las refactorizaciones NO DEBEN alterar resultados deterministas ya cubiertos.
- Un cambio del conjunto de motores admitidos (más allá de SQLite3 y PostgreSQL), de framework estructural o de una regla de dominio aprobada DEBE proponerse primero como ADR y aprobarse antes de implementarse.
- Las pruebas de evaluación DEBEN ejecutarse 100% offline en `tests/`; una corrida real con `make_judge`/Gemini es una actividad operativa de evaluación, no una prueba automatizada.
- Los jueces LLM DEBEN auditarse periódicamente frente al juicio humano; la revisión DEBE registrar la comparación y justificar cualquier recalibración del juez.

## Governance

Esta constitución prevalece sobre otras prácticas del repositorio. Solo puede modificarse mediante una enmienda documentada que identifique el principio afectado, explique la motivación, incluya el análisis de impacto y sea aprobada por el equipo del proyecto; los cambios de motor o de arquitectura requieren además un ADR específico previo.

El versionado sigue Semantic Versioning: MAJOR para eliminación o redefinición incompatible de principios; MINOR para principios o secciones nuevas y para ampliaciones materiales de la guía; PATCH para aclaraciones, correcciones y refinamientos sin cambio semántico. Toda enmienda actualiza la fecha `Last Amended` y el número de versión.

El cumplimiento se revisa en cada pull request con las compuertas descritas; el incumplimiento DEBE corregirse antes de fusionar. Las excepciones temporales DEBEN registrarse con alcance y fecha de expiración en el registro de decisiones.

**Version**: 2.3.0 | **Ratified**: 2026-11-23 | **Last Amended**: 2026-12-10
