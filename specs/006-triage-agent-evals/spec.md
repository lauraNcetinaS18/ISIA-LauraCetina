# Feature Specification: Evaluación cuantitativa del agente de triaje

**Feature Branch**: `006-triage-agent-evals`

**Created**: 2026-12-10

**Status**: Draft

**Input**: User description: "Evaluar cuantitativamente `LangGraphTriageAgent` frente a `RuleBasedTriageClassifier` con diez incidentes representativos, midiendo exactitud de severidad, exactitud de equipo recomendado, cumplimiento de contrato y estrategia, y calidad de la justificación con LLM-as-a-Judge, ejecutando la evaluación en MLflow 3 y registrando dos corridas independientes en `incidentops-triage-evals`."

## Clarifications

### Session 2026-12-10

- Q: ¿Cómo se compone el conjunto dorado? → A: Exactamente diez casos, curados por impacto
  real: 4 P0, 2 P1, 2 P2 y 2 P3; cubre los cuatro equipos válidos; cada caso declara severidad
  y equipo esperados explícitos en `evals/datasets/triage_golden.json`. Las expectativas no se
  derivan de la salida del baseline.
- Q: ¿Qué estructura tiene cada caso del conjunto dorado? → A: `case_id`, `category`,
  `inputs` (`incident_id`, `title`, `raw_text`) y `expectations` (`incident_id`, `severity`,
  `recommended_team`, `expected_agent_strategy`, `notes`). `expected_agent_strategy` es
  `langgraph_agent`; el runner inyecta `expected_strategy="heuristic_baseline"` en la copia del
  baseline e ignora `title` al invocar `TriageClassifierPort.classify(incident_id, raw_text)`.
- Q: ¿Qué espera cada corrida como estrategia? → A: El baseline reporta `heuristic_baseline`;
  el agente reporta `langgraph_agent`. Un `heuristic_fallback` se detecta como incumplimiento
  (degradación), no como éxito.
- Q: ¿Qué scorers deterministas se usan? → A: `severity_exact_match` (severidad exacta),
  `team_exact_match` (equipo exacto) y `domain_contract_and_strategy` (literales y estrategia).
- Q: ¿Qué valida el contrato de salida? → A: `severity` en `{P0,P1,P2,P3}`;
  `recommended_team` en `{Backend-Core,Platform-SRE,Data-DBA,Security-IAM}`; `rationale`
  presente y explicativo; `strategy` identifica la ejecución; `incident_id` preservado;
  `duplicate_group_key` nulo o con forma válida y como máximo tres incidentes similares.
- Q: ¿Qué escala usa `triage_rationale_quality`? → A: Binaria `yes`/`no` con explicación,
  evaluando fundamentación, ausencia de alucinaciones y coherencia; se modela vía
  `GEMINI_JUDGE_MODEL`.
- Q: ¿El juez evalúa solo al agente o también al baseline? → A: Evalúa la justificación de ambas
  corridas para permitir comparación directa; `--skip-judge` lo omite en las dos.
- Q: ¿Cómo se considera exitosa la evaluación? → A: Produciendo métricas comparables y
  detectando degradaciones; no se impone un umbral de calidad sobre el agente.
- Q: ¿Qué aislamiento y ejecución se exigen? → A: Ambas corridas usan exclusivamente `db-eval`
  (`incidentops_eval`) y nunca la base operativa; existe `--skip-judge`; las pruebas corren sin
  Gemini, Docker ni MLflow Server.
- Q: ¿`--skip-judge` elimina toda llamada a Gemini? → A: No. Omite la construcción e invocación del
  juez en ambas corridas; la corrida del agente puede seguir usando Gemini en la ejecución real.
  Las pruebas offline usan un LLM falso y no realizan llamadas de red.
- Q: ¿`duplicate_group_key` es obligatorio en toda salida? → A: Puede ser nulo; si está presente,
  debe cumplir `<component>:<symptom_category>`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Comparar exactitud de severidad y equipo (Priority: P1)

Como responsable de calidad, quiero comparar la exactitud de severidad y de equipo
recomendado del agente frente al baseline determinista sobre los mismos diez casos, para
decidir con evidencia si el agente mejora o degrada la clasificación.

**Why this priority**: Es el objetivo central del hito; sin métricas comparables de severidad
y equipo no hay decisión de adopción informada.

**Independent Test**: Ejecutar la suite sobre el conjunto dorado y verificar que cada corrida
reporta una métrica de coincidencia exacta de severidad y de equipo, calculada contra las
expectativas de los diez casos.

**Acceptance Scenarios**:

1. **Given** un conjunto dorado de diez casos (4 P0, 2 P1, 2 P2, 2 P3) con severidad y equipo
   esperados y cobertura de los cuatro equipos, **When** se ejecutan la corrida determinista y la
   corrida del agente, **Then** cada corrida reporta exactitud de severidad y de equipo
   comparable sobre los mismos diez casos.

---

### User Story 2 - Verificar contrato y estrategia del agente (Priority: P1)

Como ingeniero de plataforma, quiero verificar que el agente respeta el contrato de triaje y
la estrategia de ejecución esperada, para descartar resultados inválidos o degradados antes de
compararlos.

**Why this priority**: Una clasificación con literales inválidos o un fallback silencioso
invalida cualquier comparación de exactitud.

**Independent Test**: Ejecutar la corrida del agente y comprobar, caso por caso, que la salida
cumple el contrato y que la estrategia reportada es la esperada.

**Acceptance Scenarios**:

1. **Given** los diez casos del conjunto dorado, **When** se evalúa la corrida del agente,
   **Then** cada salida valida literales y campos obligatorios y reporta estrategia
   `langgraph_agent`; un `heuristic_fallback` se registra como degradación.

---

### User Story 3 - Evaluar la calidad de la justificación técnica (Priority: P2)

Como revisor técnico, quiero que la justificación de cada clasificación sea evaluada por un
juez de lenguaje, para valorar si explica el impacto real y no solo repite palabras clave.

**Why this priority**: La exactitud de etiquetas no garantiza una justificación útil; el juicio
de calidad complementa las métricas deterministas.

**Independent Test**: Ejecutar la corrida con juez habilitado y verificar que cada caso recibe
una respuesta binaria `yes`/`no` con su explicación, usando un modelo de juez configurable.

**Acceptance Scenarios**:

1. **Given** una corrida con juez habilitado, **When** se evalúan las justificaciones,
   **Then** cada caso recibe una respuesta `yes`/`no` con una explicación sobre fundamentación,
   ausencia de alucinaciones y coherencia.

---

### User Story 4 - Ejecutar evaluaciones deterministas sin juez (Priority: P2)

Como desarrollador, quiero ejecutar solo las métricas deterministas sin llamar al juez, para
iterar rápido y sin dependencia de un proveedor externo.

**Why this priority**: Permite reproducir la evaluación de exactitud y contrato sin costo ni
dependencia de red, manteniendo el valor principal del hito.

**Independent Test**: Ejecutar la evaluación con el juez deshabilitado y comprobar que solo se
producen las métricas deterministas y no se invoca al juez.

**Acceptance Scenarios**:

1. **Given** una ejecución solicitada sin juez, **When** se completa, **Then** se registran
   severidad, equipo y contrato, y no se registra ninguna puntuación del juez.

---

### User Story 5 - Garantizar el aislamiento de la base operativa (Priority: P1)

Como responsable de operación, quiero que la evaluación nunca lea ni escriba la base operativa,
para que las corridas comparativas no contaminen datos reales.

**Why this priority**: Es un requisito no negociable de ADR-006 y de la constitución; una fuga
de datos de evaluación afectaría la operación.

**Independent Test**: Ejecutar la evaluación y verificar que toda conexión apunta a la base de
evaluación aislada y que una URL operativa es rechazada antes de cualquier escritura.

**Acceptance Scenarios**:

1. **Given** una configuración con la base operativa disponible y una base de evaluación
   aislada, **When** se ejecuta la evaluación, **Then** no se modifica la base operativa y una
   URL operativa es rechazada.

---

### User Story 6 - Consultar y comparar resultados registrados (Priority: P3)

Como analista, quiero consultar las dos corridas registradas en el experimento de evaluación,
para revisar métricas, parámetros y diferencias entre baseline y agente.

**Why this priority**: Da trazabilidad y permite repetir el análisis sin reejecutar la suite.

**Independent Test**: Abrir el experimento de evaluación y verificar que las dos corridas son
identificables y comparables por métricas y parámetros.

**Acceptance Scenarios**:

1. **Given** una evaluación ya ejecutada, **When** se consulta el experimento, **Then** se
   identifican dos corridas independientes con sus métricas, parámetros y artefactos.

---

### Edge Cases

- El conjunto dorado no existe, está vacío o no contiene exactamente diez casos: la evaluación
  falla de forma explícita antes de ejecutar cualquier corrida.
- Un caso carece de entradas o expectativas obligatorias, o repite `incident_id`: se rechaza
  antes de puntuar.
- El agente degrada a `heuristic_fallback` por ausencia de credenciales, error o timeout: la
  corrida se registra y el criterio de estrategia del caso falla (degradación, no éxito).
- El agente devuelve literales fuera de dominio: el cumplimiento de contrato falla y se deja
  constancia del caso.
- La lista de incidentes similares excede tres elementos o el contrato de la justificación está
  vacío: el caso incumple el contrato.
- El juez no está disponible y está habilitado: la evaluación falla con un mensaje claro sin
  tocar la base operativa; con el juez deshabilitado, la corrida determinista continúa.
- El servidor de seguimiento de experimentos no está disponible: la evaluación falla sin
  escribir en la base operativa.
- La configuración apunta a la base operativa en lugar de la base de evaluación: se rechaza y
  no se ejecuta ninguna consulta.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: La evaluación DEBE cargar un conjunto dorado de exactamente diez casos desde
  `evals/datasets/triage_golden.json`, con entradas (`incident_id`, `title`, texto del reporte) y
  expectativas explícitas de `severity`, `recommended_team` y `expected_agent_strategy`
  (`langgraph_agent`) por caso; `title` es descriptivo y no se pasa a
  `TriageClassifierPort.classify`. La distribución DEBE ser 4 P0, 2 P1, 2 P2 y 2 P3, y DEBE
  cubrir los cuatro equipos válidos del dominio. El runner inyecta
  `expected_strategy="heuristic_baseline"` en la copia del baseline e ignora `title`.
- **FR-002**: La evaluación DEBE ejecutar `RuleBasedTriageClassifier` como baseline determinista
  de referencia, configurado en la capa de evaluación para reportar `heuristic_baseline` sin
  modificar `src/`.
- **FR-003**: La evaluación DEBE ejecutar `LangGraphTriageAgent` sobre el mismo conjunto dorado.
- **FR-004**: El scorer determinista `severity_exact_match` DEBE medir la coincidencia exacta de
  `severity` frente a la expectativa de cada caso.
- **FR-005**: El scorer determinista `team_exact_match` DEBE medir la coincidencia exacta de
  `recommended_team` frente a la expectativa de cada caso.
- **FR-006**: El scorer determinista `domain_contract_and_strategy` DEBE validar el contrato y la
  estrategia: `severity` en `{P0,P1,P2,P3}`; `recommended_team` en `{Backend-Core,Platform-SRE,
  Data-DBA,Security-IAM}`; `rationale` presente y explicativo; `strategy` en el conjunto
  permitido; `incident_id` preservado; `duplicate_group_key` nulo o, si está presente, con forma
  `<component>:<symptom_category>`; y como máximo tres `similar_incident_ids`. El baseline DEBE
  reportar `heuristic_baseline`; el agente, `langgraph_agent`; `heuristic_fallback` es
  incumplimiento por degradación.
- **FR-007**: El juez `triage_rationale_quality` DEBE evaluar la calidad de `rationale` de cada
  corrida con una respuesta binaria `yes`/`no` y su explicación, valorando fundamentación,
  ausencia de alucinaciones y coherencia. El modelo del juez DEBE parametrizarse mediante
  `GEMINI_JUDGE_MODEL`.
- **FR-008**: La evaluación DEBE registrar dos corridas independientes, `triage_heuristic_baseline`
  y `triage_langgraph_agent`, en el experimento `incidentops-triage-evals`, cada una con su
  identificador, parámetros y métricas.
- **FR-009**: La evaluación DEBE permitir omitir el juez con `--skip-judge` (sin construir ni
  invocar al juez), ejecutando en ambas corridas solo `severity_exact_match`, `team_exact_match` y
  `domain_contract_and_strategy`.
- **FR-010**: Ambas corridas DEBEN usar exclusivamente la base de evaluación aislada (`db-eval`,
  `incidentops_eval`) y NUNCA leer ni escribir la base operativa (`db`, `incidentops`); una URL
  operativa DEBE rechazarse antes de cualquier conexión.
- **FR-011**: La evaluación DEBE incluir pruebas automatizadas en `tests/` que se ejecuten 100%
  offline, sin red, Gemini, Docker, MLflow Server ni proveedor de juez, mediante dobles.
- **FR-012**: Los resultados DEBEN poder consultarse en el experimento de MLflow, mostrando las
  dos corridas y sus métricas, parámetros y artefactos comparables.

### Non-Functional Requirements

- **NFR-001**: La frontera hexagonal se conserva: `evals/` vive fuera del núcleo y los detectores
  y clasificadores reutilizados residen en `src/adapters/outbound/`; `src/domain/` y
  `src/application/` permanecen sin dependencias de evaluación.
- **NFR-002**: Reproducibilidad: con el mismo conjunto dorado y la misma configuración, las
  métricas deterministas DEBEN ser comparables entre corridas y repetibles.
- **NFR-003**: Seguridad de datos: ninguna corrida, incluida la preparación del corpus, escribe
  en la base operativa; la evaluación solo opera sobre la base aislada.
- **NFR-004**: La suite de pruebas debe ser determinista y offline; no debe requerir credenciales
  ni contenedores para pasar.
- **NFR-005**: Conforme a la constitución, los resultados de los jueces DEBEN auditarse
  periódicamente frente al juicio humano y registrar la comparación y cualquier recalibración.
- **NFR-006**: Código, docstrings y salida de consola se mantienen en español.
- **NFR-007**: La evaluación se ejecuta bajo el perfil Docker `eval` con `db-eval` y MLflow, sin
  formar parte del runtime operativo por defecto.

### Architectural Constraints

- Todo el código de evaluación de agentes reside exclusivamente en `evals/` y consume contratos
  y superficies públicas de los adaptadores; no importa internos de `src/domain/` ni de
  `src/application/`.
- MLflow y las librerías de evaluación están prohibidos por Ruff `TID251` en `src/domain/`,
  `src/application/` y `src/adapters/inbound/`.
- `RuleBasedTriageClassifier` y `LangGraphTriageAgent` implementan `TriageClassifierPort` en
  `src/adapters/outbound/`; el dominio permanece puro y determinista.
- La infraestructura de evaluación usa el perfil `eval` con `db-eval` (`incidentops_eval`) y el
  servicio MLflow, aislados de `db` (`incidentops`).
- Cualquier normalización específica de la evaluación se realiza en la capa `evals/`, sin
  modificar reglas ni contratos de `src/`. En particular, la estrategia `heuristic_baseline` se
  configura al construir el clasificador de referencia desde `evals/`, sin cambiar su
  comportamiento determinista ni sus resultados.

### Key Entities *(include if feature involves data)*

- **Caso dorado**: incidente representativo con identificador, título descriptivo, texto del
  reporte y expectativas explícitas de severidad, equipo y estrategia del agente; el conjunto
  cumple 4 P0, 2 P1, 2 P2 y 2 P3 y cubre los cuatro equipos válidos.
- **Resultado de triaje**: clasificación observable con severidad, componente, equipo,
  justificación, estrategia, clave de duplicados e incidentes similares.
- **Puntuación (determinista o juez)**: valor de coincidencia o calidad por caso (binario
  `yes`/`no` para el juez), con explicación asociada.
- **Corrida de evaluación**: ejecución independiente identificada por nombre, parámetros y
  métricas; el baseline reporta `heuristic_baseline` y el agente `langgraph_agent`.
- **Experimento de evaluación**: agrupación de las dos corridas comparables bajo
  `incidentops-triage-evals`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Las dos corridas evalúan exactamente diez casos, con distribución 4 P0, 2 P1,
  2 P2 y 2 P3, y cobertura de los cuatro equipos válidos.
- **SC-002**: Cada corrida reporta una métrica de exactitud de severidad y otra de exactitud de
  equipo, comparables entre baseline y agente.
- **SC-003**: El 100% de los casos de cada corrida produce una evaluación de cumplimiento de
  contrato y estrategia sin ambigüedad (éxito o fallo explícito), y toda degradación a
  `heuristic_fallback` se detecta como incumplimiento.
- **SC-004**: Con el juez habilitado, el 100% de los casos evaluados recibe una respuesta binaria
  `yes`/`no` con explicación; con el juez deshabilitado, no se produce ninguna puntuación de juez.
- **SC-005**: Cero escrituras y cero lecturas sobre la base operativa durante la evaluación; una
  configuración operativa se rechaza.
- **SC-006**: El 100% de las pruebas automatizadas de evaluación pasa de forma offline, sin red,
  Gemini, Docker, MLflow Server ni proveedor de juez.
- **SC-007**: Las dos corridas quedan registradas y son identificables y comparables en el
  experimento de evaluación.
- **SC-008**: La evaluación es comparativa: su éxito no exige que el agente iguale o supere al
  baseline ni alcanza un umbral de calidad predefinido; solo exige métricas comparables y
  detección de degradaciones.

## Dependencies

- **Semana 3 (adaptador MCP y agente de duplicados)**: se reutilizan los contratos públicos de
  búsqueda semántica y de persistencia (`IncidentSemanticSearchPort`, `IncidentRepositoryPort`)
  y los patrones de composición de adaptadores, sin modificarlos.
- **Práctica Guiada de Semana 4 (corpus reproducible y evaluación con MLflow)**: se reutilizan
  `evals/seed_corpus.py`, las convenciones de scorer y runner de `evals/`, el aislamiento con
  `db-eval` y la integración con MLflow 3, extendiéndolos al triaje.
- **Feature 005**: `LangGraphTriageAgent`, `RuleBasedTriageClassifier`, `TriageClassifierPort` y
  los campos de `TriageResult` (`strategy`, `similar_incident_ids`).
- **ADR-006 y constitución (principio IV)**: plataforma de evaluación aislada, prohibición de
  MLflow en el núcleo, aislamiento de la base operativa y pruebas offline.
- **Datos e infraestructura**: `data/sample_incidents.json` (solo lectura) como referencia para
  curar los casos; perfil Docker `eval` con `db-eval` y MLflow; variables de entorno del modelo
  de agente y del juez.
- **Fuera de alcance**: cambios en reglas de negocio de `src/`, cambios de esquema, promoción
  automática de modelos y bloqueo de integración continua por calidad del agente. Esos puntos se
  difieren a planificación.

## Assumptions

- El conjunto dorado se cura por impacto real con exactamente diez casos (4 P0, 2 P1, 2 P2 y
  2 P3), cubre los cuatro equipos válidos y declara severidad, equipo y estrategia del agente
  esperados explícitos; sus expectativas no se derivan de la salida del baseline.
- El juez se aplica por defecto a ambas corridas para permitir comparación directa; `--skip-judge`
  lo deshabilita en las dos sin construir ni invocarlo; no elimina las llamadas del agente en la
  corrida real (las pruebas offline usan un LLM falso).
- `duplicate_group_key` puede ser nulo; cuando está presente cumple
  `<component>:<symptom_category>`.
- El baseline reporta `heuristic_baseline` y el agente `langgraph_agent`; cualquier
  `heuristic_fallback` se contabiliza como degradación, no como éxito.
- La evaluación es comparativa y no impone un umbral de calidad: no exige que el agente iguale o
  supere al baseline para considerarse exitosa.
- La evaluación requiere credenciales del modelo para el agente y el juez; los scorers
  deterministas no las requieren.
- El experimento de evaluación se crea si no existe y se consulta mediante la interfaz de MLflow
  o inspección de corridas.
- No se modifican contratos ni resultados deterministas existentes de `src/`.

## Escenarios BDD

### ESCENARIO 1 – Conjunto dorado completo de diez casos

- **Given** un conjunto dorado con exactamente diez incidentes representativos, distribuidos en
  4 P0, 2 P1, 2 P2 y 2 P3, que cubre los cuatro equipos válidos y declara severidad, equipo y
  estrategia del agente esperados explícitos.
- **When** se inicia una evaluación.
- **Then** los diez casos se cargan y se evalúan; un conjunto vacío, incompleto, con una
  distribución incorrecta o con casos repetidos se rechaza antes de ejecutar.

---

### ESCENARIO 2 – Corrida de referencia determinista

- **Given** el conjunto dorado cargado.
- **When** se ejecuta el clasificador determinista de referencia.
- **Then** se registra una corrida independiente con sus métricas de severidad, equipo y
  contrato, y la estrategia reportada es `heuristic_baseline`.

---

### ESCENARIO 3 – Corrida del agente de triaje

- **Given** el conjunto dorado cargado y el agente disponible.
- **When** se ejecuta el agente de triaje.
- **Then** se registra una segunda corrida independiente, separada de la de referencia, con sus
  propias métricas y parámetros, y la estrategia reportada es `langgraph_agent`.

---

### ESCENARIO 4 – Coincidencia exacta de severidad

- **Given** un caso con severidad esperada.
- **When** se puntúa la severidad reportada.
- **Then** la puntuación indica coincidencia exacta únicamente si la severidad observada es
  igual a la esperada.

---

### ESCENARIO 5 – Coincidencia exacta de equipo recomendado

- **Given** un caso con equipo recomendado esperado.
- **When** se puntúa el equipo reportado.
- **Then** la puntuación indica coincidencia exacta únicamente si el equipo observado es igual al
  esperado.

---

### ESCENARIO 6 – Contrato y estrategia válidos

- **Given** un resultado de triaje observado.
- **When** se evalúa su cumplimiento de contrato y estrategia.
- **Then** el caso se marca conforme solo si `severity`, `recommended_team` y `strategy` son
  literales válidos, la justificación está presente, el identificador se preserva y la
  estrategia esperada coincide (`heuristic_baseline` o `langgraph_agent`); una degradación a
  `heuristic_fallback` o un literal inválido se marcan como no conformes.

---

### ESCENARIO 7 – Calidad de la justificación con juez

- **Given** una corrida con juez habilitado.
- **When** se evalúan las justificaciones de los casos.
- **Then** cada caso recibe una respuesta binaria `yes`/`no` con una explicación sobre
  fundamentación, ausencia de alucinaciones y coherencia, registradas.

---

### ESCENARIO 8 – Evaluación determinista sin juez

- **Given** una solicitud de evaluación sin juez.
- **When** se completa la corrida.
- **Then** se registran solo las métricas deterministas de severidad, equipo y contrato, sin
  puntuaciones del juez.

---

### ESCENARIO 9 – Aislamiento de la base operativa

- **Given** una base operativa disponible y una base de evaluación aislada.
- **When** se ejecutan las dos corridas de la evaluación.
- **Then** ambas usan exclusivamente la base de evaluación aislada, la base operativa no se lee
  ni se escribe, y una configuración operativa se rechaza.

---

### ESCENARIO 10 – Consulta de resultados comparables

- **Given** una evaluación ejecutada con sus dos corridas.
- **When** se consulta el experimento de evaluación.
- **Then** se identifican y comparan ambas corridas por métricas, parámetros y artefactos.
