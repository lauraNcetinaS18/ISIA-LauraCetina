# Bitácora de Desarrollo Guiado por Especificaciones — Semana 2 (`SDD_LOG.md`)

**Estudiante(s)**: `Laura Nataly Cetina Siqueira`
**Fecha**: `2026-12-01`
**Modelos Utilizados en OpenCode (Plan/Razonamiento vs. Build/Implementación)**: `OpenCode Connect (gratuito) — modelo de Razonamiento / Extended Thinking para /speckit.clarify, /speckit.plan y /speckit.analyze; modelo rápido para /speckit.specify, /speckit.tasks y /speckit.implement.`

---

## 1. Elicitación con `/speckit.clarify` y Auditoría con `/speckit.analyze`

### 1.1 Feature `003-incident-lifecycle-sla`

- **Ambigüedades y casos borde detectados con `/speckit.clarify`**:
  1. **Formato y unicidad del `incident_id`.** El requerimiento crudo («guardar los incidentes
     cuando llegan») no decía si el identificador se provee o se genera, ni qué pasa con uno
     repetido. Se resolvió: autogenerado `INC-` + 8 hexadecimales en minúsculas; el provisto debe
     cumplir `INC-[0-9a-f]{8}` y no estar ya registrado, si no se rechaza con 422 / exit 1.
  2. **Qué cuenta como «otro equivalente abierto».** Faltaba el criterio exacto de duplicado. Se
     fijó: igualdad exacta de `duplicate_group_key` (la clave ya la normaliza el dominio, sin
     normalización extra en el adaptador) y solo contra estados abiertos
     `OPEN`/`IN_PROGRESS`/`ESCALATION_REQUIRED`, excluyendo `RESOLVED` y el propio ID recién creado.
  3. **Comparación de marcas de tiempo naive vs. aware.** `reference_time` y `created_at` podían
     llegar con o sin zona horaria. Se decidió rechazar toda marca *aware* con 422 / exit 1 y
     operar solo con marcas naive en hora local del servidor, para no reintroducir dependencias de
     zona horaria que ADR-002 había dejado fuera.
  4. **Código de salida de la CLI ante datos inválidos.** Se unificó en exit 1 para todos los
     subcomandos (`create`, `sla`, `triage`, `summary`), con enmienda a la constitución 2.0.0.

- **Hallazgos o validaciones de `/speckit.analyze` antes de implementar**: `/speckit.analyze`
  confirmó que `spec.md` no reintroducía reglas de severidad/equipo/duplicados en los adaptadores
  (siguen en `src/domain/`), que los cinco escenarios BDD tenían prueba asociada y que el nuevo
  campo `recommended_team`/`duplicate_group_key` en `Incident` no rompía el contrato del hito 002
  (el resumen de activos sigue mirando solo `OPEN`/`IN_PROGRESS`). El punto que señaló fue de
  consistencia terminológica: alinear el índice `idx_incidents_dup_key (duplicate_group_key,
  status)` del plan con el DDL real del adaptador SQLite antes de `/speckit.implement`.

### 1.2 Feature `004-postgres-container-runtime`

- **Ambigüedades y RNF aclarados antes de diseñar PostgreSQL/Compose** (sesión 2026-12-01):
  1. **Traducción de fallos de conectividad sin filtrar el driver.** ¿Dónde se convierte un error
     de `psycopg`/`sqlite3` en «base no disponible»? Se definió `RepositoryUnavailableError`
     (neutral, en `src/application/ports.py`): el adaptador la lanza con `raise ... from exc` solo
     ante fallo de conexión o timeout; `IncidentService.check_health()` la captura y la traduce a
     503 / exit 1. Cualquier otra excepción se propaga (no se enmascara como fallo de base → 500).
  2. **Semántica de `DATABASE_URL` vacío vs. ausente.** Se aclaró que **ausencia total** de la
     variable usa `sqlite:///:memory:`, mientras que una **cadena vacía** o un **esquema no
     admitido** detienen el arranque con `ValueError` explícito. `get_incident_repository()` usa
     `os.environ.get` (no `getenv` con default) justo para distinguir `None` de `""`.
  3. **Presupuesto temporal del chequeo de salud.** El RNF de 5 segundos era un número sin
     mecanismo. Se concretó: PostgreSQL usa `connect_timeout=5` y, tras conectar, fija un
     `statement_timeout` igual al tiempo restante antes de `SELECT 1 AS ok`, cerrando la conexión
     en `finally`; no reutiliza resultados previos.
  4. **Pruebas PostgreSQL sin Docker.** Son opt-in mediante `TEST_POSTGRES_URL`: se omiten sin
     fallo cuando no hay servidor y la suite principal corre entera sobre SQLite en memoria.

- **Hallazgos o validaciones de `/speckit.analyze` antes de implementar**: la auditoría verificó
  que el diseño no añade dependencias nuevas (`psycopg[binary]` ya estaba en `pyproject.toml` y
  `uv.lock`), que `src/application/` no importa `psycopg` ni `sqlite3` (reforzado por el
  `banned-api` de `src/application/ruff.toml`), que ambos adaptadores exponen los **mismos cinco
  métodos** del puerto y que el Mermaid de ADR-004 es estructural (capas y topología), no un flujo
  `if/else`. El gate constitucional quedó en PASS sin excepciones porque el dominio no se toca.

---

## 2. Comparación Crítica: SDD Manual (Iteración 1) vs. GitHub Spec Kit (Iteración 2 y Retos)

| Dimensión Comparada | SDD Manual (Iteración 1: `001`) | GitHub Spec Kit (Iteración 2 y Retos: `002`–`004`) |
| :--- | :--- | :--- |
| **Separación *QUÉ* vs. *CÓMO* vs. *TAREAS*** | La separación la sostenía yo a mano en un solo `specs/001-triage-endpoint-manual.md` y un `docs/plan-001-triaje-hexagonal.md`; fácil de mezclar QUÉ con CÓMO si no había disciplina. | El toolkit impone la frontera con artefactos distintos: `spec.md` (QUÉ, en lenguaje de negocio), `plan.md` + `contracts/` + `data-model.md` (CÓMO) y `tasks.md` (TAREAS con rutas exactas). La estructura evita el mezclado por construcción. |
| **Gestión de ambigüedades (`/speckit.clarify`)** | Ad hoc: las dudas se resolvían en conversación y quedaban implícitas en el código o el plan. | `/speckit.clarify` fuerza preguntas Q/A trazables, registradas en la sección *Clarifications* de cada `spec.md` (5 decisiones en 003, 5 en 004) con fecha de sesión; la ambigüedad se cierra antes de planificar. |
| **Consistencia contra la Constitución (`/speckit.analyze`)** | Revisión manual contra `docs/constitution.md`; dependía de que yo recordara cada principio. | `/speckit.analyze` cruza `spec`/`plan`/`tasks` contra `.specify/memory/constitution.md` y produce una tabla de gate (I. dominio determinista, II. aplicación sin frameworks, III. persistencia dual sin ORM) con evidencia por fila. |
| **Riesgo de verbosidad / exceso de Markdown** | Bajo volumen: 1–2 archivos por feature, poco que revisar pero también poca trazabilidad. | Alto volumen: cada feature genera 6+ documentos. El riesgo real es aprobar «montañas de Markdown» sin leerlas; se mitiga con checklists 16/16, `data-model.md` como única fuente de restricciones y pruebas deterministas que fallan si el texto miente. |

- **Análisis basado en MartinFowler.com (Birgitta Böckeler)**:
  1. **Nivel de madurez.** Ubico *IncidentOps* en **Spec-anchored**, no en Spec-as-source. Las
     especificaciones (`spec.md`, `plan.md`, ADRs) son el ancla de diseño y gobiernan las
     decisiones estructurales, pero la **fuente de verdad ejecutable sigue siendo el código Python
     + las pruebas `pytest`**, no la especificación. No regenero `src/` desde el Markdown; el
     `spec.md` guía y el `pytest` verifica. No es Spec-first puro porque ya había código heredado
     de la Semana 1 que la especificación tuvo que respetar (hexagonal, ADR-002/003), y no es
     Spec-as-source porque ningún generador produce el código a partir del documento.
  2. **Evitar aprobar Markdown verboso a ciegas.** Apliqué cuatro técnicas: (a) `docs/ROADMAP.md`
     se mantuvo conciso, un hito por línea, para no inflar el alcance; (b) en `clarify`/`plan`/
     `tasks` curé las respuestas, descartando alternativas de relleno (p. ej. el ORM SQLAlchemy
     quedó como opción C *descartada* en ADR-004, no como ruido en el plan); (c) cada afirmación
     del `spec.md` tiene una prueba determinista correspondiente en `tests/` — si el documento dice
     «503 cuando `check_health()` retorna `False`», existe `test_bdd_health_http_503_cuando_check_health_es_false`;
     (d) el `banned-api` de Ruff convierte una frontera arquitectónica *descrita en prosa* en una
     verificación estática que falla sola. Así el Markdown no se aprueba por confianza sino porque
     una prueba o un linter lo respalda.

---

## 3. *Commands* vs. *Agent Skills*, Arquitectura Hexagonal, ADRs y Uso de *Reasoning*

- **Diferencia entre *Commands* (`/speckit.*`) y *Agent Skills* (`hexagonal-architecture`,
  `bdd-acceptance`, `adr-writer`)**: los *Commands* son pasos fijos y explícitos de la tubería SDD
  que yo invoco (`/speckit.specify`, `/speckit.clarify`, `/speckit.plan`, `/speckit.analyze`,
  `/speckit.tasks`, `/speckit.implement`); están versionados en `.opencode/commands/` y siempre
  hacen lo mismo. Las *Agent Skills* viven en `.opencode/skills/<nombre>/SKILL.md` con frontmatter
  YAML (`name`, `description`) y OpenCode las carga **bajo demanda**: lee primero solo la
  descripción y, cuando la tarea coincide (progressive disclosure), inyecta el cuerpo del `SKILL.md`
  en el contexto. Por eso `adr-writer` solo «se activa» al redactar un ADR y no contamina el
  contexto cuando escribo una ruta FastAPI.
  El **orden causal ADR → Constitución → Hito** fue obligatorio por una razón de gobernanza: una
  decisión estructural y difícil de revertir debe quedar registrada y aprobada *antes* de que la
  especificación dependa de ella. En clase, `ADR-003` (hexagonal) precedió a `docs/constitution.md`
  porque la constitución codifica esa frontera como principio. En el Reto 2 repetí el patrón:
  redacté `ADR-004` (persistencia dual + runtime) con la skill `adr-writer`, luego ejecuté
  `/speckit.constitution` para subir `.specify/memory/constitution.md` a 2.1.0 (admitiendo
  `psycopg[binary]` y selección por `DATABASE_URL`) y solo entonces especifiqué e implementé el
  Hito `004`. Si lo hubiera hecho al revés, `/speckit.analyze` habría marcado el uso de PostgreSQL
  como violación de la restricción vigente de ADR-001 («solo sqlite3 sin dependencias externas»).

- **Valor de la Arquitectura Hexagonal**: compartir `IncidentService` e `IncidentRepositoryPort`
  fue lo que hizo barato el Reto 2. El puerto define cinco métodos (`save_incident`, `get_incident`,
  `find_open_duplicates`, `list_active_incidents`, `check_health`) y el servicio orquesta los casos
  de uso sin saber qué motor hay detrás. Para añadir PostgreSQL **no toqué ni `src/domain/` ni la
  firma del servicio**: creé `PostgresIncidentRepository` implementando el mismo puerto con SQL
  `%s`, `dict_row` y upserts `ON CONFLICT`, y la fábrica `create_repository(database_url)` eligió
  el adaptador por `DATABASE_URL`. FastAPI, Typer y el nuevo adaptador PostgreSQL conviven porque
  todos entran por el mismo servicio: el endpoint `GET /health` y el comando CLI `health`
  serializan idéntico `{"status","database"}` llamando a `IncidentService.check_health()`. La misma
  frontera prepara adaptadores futuros (un servidor MCP inbound, o un tercer motor outbound previo
  ADR) sin reabrir el dominio.

- **Uso intencional de *Reasoning / Extended Thinking* en OpenCode**: el razonamiento extendido
  aportó más valor en los comandos de **decisión**, donde el coste de equivocarse es alto:
  `/speckit.clarify` (elegir entre naive/aware, o cómo traducir un fallo de conexión sin filtrar el
  driver), `/speckit.plan` (diseñar el presupuesto de 5 s repartido entre `connect_timeout` y
  `statement_timeout`, o la paridad ISO 8601 en `TEXT` entre dos dialectos) y `/speckit.analyze`
  (cruzar el diseño contra 11 principios constitucionales y detectar fugas de `psycopg` hacia la
  aplicación). En cambio, `/speckit.implement` y `/speckit.tasks` fueron más eficientes con un
  modelo rápido: una vez fijadas las decisiones en `plan.md` y `data-model.md`, escribir el
  adaptador, los esquemas Pydantic y las pruebas es trabajo mecánico y verificable al instante con
  `uv run pytest -v`, donde la latencia del razonamiento extendido no compensa.

---

## 4. Evidencia de Verificación Determinista

- **Análisis estático de fronteras hexagonales (`uv run ruff check src/`)**:
```text
All checks passed!
```

- **Salida completa de `uv run pytest -v`**:
```text
============================= test session starts =============================
platform win32 -- Python 3.14.7, pytest-9.2.0, pluggy-1.7.0
configfile: pyproject.toml
testpaths: tests
collected 63 items

tests/test_spec_001_triage.py::test_escenario_1_caida_critica_pasarela PASSED           [  1%]
tests/test_spec_001_triage.py::test_escenario_2_cuenta_individual_bloqueada PASSED       [  3%]
tests/test_spec_001_triage.py::test_escenario_3_entradas_invalidas[payload0] PASSED      [  4%]
tests/test_spec_001_triage.py::test_escenario_3_entradas_invalidas[payload1] PASSED      [  6%]
tests/test_spec_001_triage.py::test_escenario_4_paridad_cli PASSED                       [  7%]
tests/test_spec_002_summary.py::test_bdd_sqlite_repository_cumple_puerto PASSED          [  9%]
tests/test_spec_002_summary.py::test_rendimiento_sc_005_repositorio_10k PASSED           [ 11%]
tests/test_spec_002_summary.py::test_bdd_resumen_global_excluye_resueltos PASSED         [ 12%]
tests/test_spec_002_summary.py::test_bdd_resumen_filtrado_por_componente PASSED          [ 14%]
tests/test_spec_002_summary.py::test_bdd_resumen_sin_resultados PASSED                   [ 15%]
tests/test_spec_002_summary.py::test_bdd_resumen_casos_borde_sla PASSED                  [ 17%]
tests/test_spec_002_summary.py::test_bdd_resumen_paridad_rest_cli PASSED                 [ 19%]
tests/test_spec_002_summary.py::test_bdd_resumen_reference_time_invalido PASSED          [ 20%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_crear_incidente_sin_duplicado PASSED      [ 22%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_crear_detecta_duplicado_abierto PASSED    [ 23%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_duplicado_ignora_resuelto_y_conserva_escalado PASSED [ 25%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_duplicados_se_ordenan_por_identificador PASSED [ 26%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_duplicado_requiere_clave_exacta PASSED    [ 28%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_campos_vacios_sin_persistir[title] PASSED [ 30%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_campos_vacios_sin_persistir[raw_text] PASSED [ 31%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_identificador_con_formato_invalido PASSED [ 33%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_created_at_aware PASSED           [ 34%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_identificador_duplicado PASSED    [ 36%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_conserva_status_proporcionado PASSED      [ 38%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_rechaza_status_invalido PASSED            [ 39%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_respeta_horario_habil PASSED          [ 41%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_reference_time_igual_a_creacion PASSED [ 42%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_incidente_inexistente PASSED          [ 44%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_rechaza_referencia_anterior_a_creacion PASSED [ 46%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_usa_ahora_si_omite_reference_time PASSED [ 47%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_escala_al_75_sin_incumplir PASSED     [ 49%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_rechaza_reference_time_invalido[2026-11-09T09:00:00+00:00] PASSED [ 50%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_sla_rechaza_reference_time_invalido[no-es-iso] PASSED [ 52%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_y_rest_crean_el_mismo_json PASSED     [ 53%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_y_rest_evaluan_el_mismo_sla PASSED    [ 55%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_sla_omite_reference_time PASSED       [ 57%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_devuelve_1_ante_datos_invalidos PASSED [ 58%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_cli_triage_y_summary_devuelven_1_ante_errores PASSED [ 60%]
tests/test_spec_004_runtime_health.py::test_check_health_true_es_disponible PASSED       [ 61%]
tests/test_spec_004_runtime_health.py::test_check_health_false_es_no_disponible PASSED   [ 63%]
tests/test_spec_004_runtime_health.py::test_check_health_error_de_conectividad_es_no_disponible PASSED [ 65%]
tests/test_spec_004_runtime_health.py::test_check_health_error_ajeno_se_propaga PASSED   [ 66%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_200_con_sqlite_en_memoria PASSED [ 68%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_503_cuando_check_health_es_false PASSED [ 69%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_503_ante_error_de_conectividad PASSED [ 71%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_refleja_cambio_de_disponibilidad PASSED [ 73%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_500_ante_error_ajeno_no_se_enmascara PASSED [ 74%]
tests/test_spec_004_runtime_health.py::test_bdd_cli_health_exito_con_sqlite PASSED       [ 76%]
tests/test_spec_004_runtime_health.py::test_bdd_cli_health_fallo_emite_json_y_stderr_exit_1 PASSED [ 77%]
tests/test_spec_004_runtime_health.py::test_bdd_cli_health_error_de_conectividad_exit_1 PASSED [ 79%]
tests/test_spec_004_runtime_health.py::test_bdd_cli_health_error_ajeno_no_se_enmascara PASSED [ 80%]
tests/test_spec_004_runtime_health.py::test_bdd_factory_ausencia_usa_sqlite_en_memoria PASSED [ 82%]
tests/test_spec_004_runtime_health.py::test_bdd_factory_sqlite_url_selecciona_sqlite PASSED [ 84%]
tests/test_spec_004_runtime_health.py::test_bdd_factory_postgres_url_selecciona_postgres PASSED [ 85%]
tests/test_spec_004_runtime_health.py::test_bdd_factory_cadena_vacia_falla PASSED        [ 87%]
tests/test_spec_004_runtime_health.py::test_bdd_factory_esquema_no_admitido_falla PASSED [ 88%]
tests/test_spec_004_runtime_health.py::test_contrato_check_health_true[SQLiteIncidentRepository] PASSED [ 90%]
tests/test_spec_004_runtime_health.py::test_contrato_save_y_get_con_paridad_temporal[SQLiteIncidentRepository] PASSED [ 92%]
tests/test_spec_004_runtime_health.py::test_contrato_find_open_duplicates_excluye_resueltos[SQLiteIncidentRepository] PASSED [ 93%]
tests/test_spec_004_runtime_health.py::test_contrato_list_active_orden_determinista[SQLiteIncidentRepository] PASSED [ 95%]
tests/test_spec_004_runtime_health.py::test_bdd_dockerfile_usa_python312_uv_y_copia_src_y_data PASSED [ 96%]
tests/test_spec_004_runtime_health.py::test_bdd_dockerignore_excluye_artefactos_y_conserva_data PASSED [ 98%]
tests/test_spec_004_runtime_health.py::test_bdd_compose_define_db_y_api_con_dependencia_de_salud PASSED [100%]

======================= 63 passed, 6 warnings in 1.89s ========================
```

> Nota: las pruebas de contrato PostgreSQL son opt-in (`TEST_POSTGRES_URL`). Sin servidor se
> omiten limpiamente; la suite anterior corrió entera sobre SQLite en memoria. Las advertencias
> son `StarletteDeprecationWarning` de dependencias, no fallos de la aplicación.

- **Evidencia de CLI Typer y containerización (`docker compose config` / `docker compose up --build`)**:
```text
# Subcomando CLI: health (SQLite en memoria, sin DATABASE_URL)
$ uv run python -m src.adapters.inbound.cli health
{"status": "ok", "database": "connected"}
# exit 0

# Subcomando CLI: triage
$ uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text "HTTP 502 Bad Gateway en pasarela de pagos"
{"incident_id": "INC-1001", "severity": "P0", "component": "payments-gateway", "recommended_team": "Backend-Core", "rationale": "Impacto evaluado antes que palabras clave -> severidad=P0, componente=payments-gateway, equipo=Backend-Core, grupo_duplicados=payments-gateway:http-502-outage.", "duplicate_group_key": "payments-gateway:http-502-outage"}
# exit 0

# Validación de la definición de Compose
$ docker compose config -q
# exit 0  -> "Compose OK": docker-compose.yml es sintácticamente válido.

# Orquestación de 2 contenedores (db + api) con Docker Server 29.9.2
$ docker compose up --build -d
 Image isia-lauracetina-api Built
 Container isia-lauracetina-db-1 Started
 Container isia-lauracetina-db-1 Healthy        # pg_isready pasa
 Container isia-lauracetina-api-1 Started        # arranca tras service_healthy de db

$ docker compose ps --format "{{.Service}}: {{.Status}}"
api: Up (healthy)
db: Up (healthy)

# Chequeo de salud real de extremo a extremo contra PostgreSQL
$ curl http://localhost:8000/health
HTTP 200 {"status":"ok","database":"connected"}

# Escenario de fallo y recuperación (salud reactiva, no cacheada)
$ docker compose stop db   ; curl http://localhost:8000/health   # -> HTTP 503 {"status":"error","database":"unavailable"}
$ docker compose start db  ; curl http://localhost:8000/health   # -> HTTP 200 {"status":"ok","database":"connected"}
```

> **Bug encontrado y corregido durante la verificación en contenedores**: la primera
> construcción devolvía 503 porque `check_health()` ejecutaba `SET statement_timeout = %s`,
> y PostgreSQL no admite parámetros enlazados (`$1`) en `SET` (`SyntaxError at or near "$1"`).
> Se corrigió fijando el `statement_timeout` por conexión mediante la opción de servidor
> `-c statement_timeout=<ms>` en `psycopg.connect(...)` (valor entero interno, no entrada
> externa, por lo que no reintroduce SQL dinámico). Tras reconstruir la imagen, `/health`
> pasó a 200. Este fallo no lo detectaba la suite local porque corre sobre SQLite; lo expuso
> solo la verificación real contra PostgreSQL en Compose.

> Verificaciones adicionales de configuración (US3 de la feature 004):
> `DATABASE_URL="" → ValueError` («DATABASE_URL vacía no es válida…») y
> `DATABASE_URL="mysql://…" → ValueError` («Esquema de DATABASE_URL no admitido…»),
> confirmando que solo la ausencia total de la variable selecciona SQLite en memoria.
