# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)

**Estudiante**: `Laura Nataly Cetina Siqueira`

**Fecha**: `2026-12-10`

**Modelos Utilizados (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-3.5-flash-lite / gemini-embedding-001`

**Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`

## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | `duplicate_decision_exact/mean` | `short_circuit_strategy/mean` | `dedup_rationale_groundedness/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_heuristic_baseline` | 0.5000 | N/A | N/A | El baseline solo compara por `duplicate_group_key` exacto: no detecta ningún duplicado léxico ni parafraseado (DEDUP-01 a 04 fallan) y solo acierta los 4 no-duplicados (DEDUP-05 a 08): 4/8. |
| `dedup_langgraph_agent` | 0.8750 | 0.7500 | *(ver nota)* | Recupera candidatos vía `pgvector` y verifica causa raíz con el LLM; eleva la decisión exacta a 7/8. `short_circuit_strategy=0.75`: acierta la estrategia esperada en 6/8 casos (incluye los cortocircuitos semánticos sin LLM). |

> **Nota sobre `dedup_rationale_groundedness/mean`**: el juez de dedup tenía el mismo
> defecto de agregación que el de triaje (los jueces `make_judge` no producen `/mean` por
> sí solos en MLflow 3.18). Ya se aplicó la misma corrección en `evals/run_dedup_eval.py`
> (envoltura del juez en un `@scorer`), **verificada** en una corrida aislada de un caso
> (`dedup_rationale_groundedness/mean = 1.0`). La corrida completa de dedup con el juez no
> pudo capturarse por el límite de cuota del *free tier* de Gemini (cada corrida completa
> reseeding + agente + juez supera 15 req/min). Para poblar esta celda, re-ejecutar con
> cuota disponible: `uv run --env-file .env python -m evals.run_dedup_eval`.

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | `severity_exact_match/mean` | `team_exact_match/mean` | `domain_contract_and_strategy/mean` | `triage_rationale_quality/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `triage_rules_baseline` | 0.7000 | 0.8000 | 1.0000 | 0.0000 | Cumple el contrato de dominio (estrategia `heuristic_baseline`, literales válidos), pero el juez reprueba **todas** sus justificaciones: el rationale heurístico es plantillado y no fundamenta la decisión con la evidencia del reporte. Falla severidad en 3/10 y equipo en 2/10 (casos de impacto sin señal léxica). |
| `triage_langgraph_agent` | 0.8000 | 1.0000 | 1.0000 | 0.8000 | Iguala el equipo (10/10), mejora la severidad a 8/10 y el juez aprueba 8/10 justificaciones. Los 2 `no` del juez (TRIAGE-02, TRIAGE-06) coinciden con los 2 errores de severidad: el juez detecta la incoherencia severidad-vs-expectativa. |

---

## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality` sobre `triage_langgraph_agent`)

> Datos de la corrida real `triage_langgraph_agent` (`56d16b3196ea4a0a9e58cb8ca83e2e3a`).
> "Severidad / Equipo Obtenidos" y "Veredicto Juez LLM" son **reales** (assessments de
> MLflow). El **Veredicto Humano** se asignó con el criterio descrito bajo la tabla.

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (`yes`/`no`) | Veredicto Juez LLM (`yes`/`no`) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` (INC-1001) | P0 / Backend-Core | yes | yes | ✅ | Severidad y equipo correctos; rationale cita HTTP 502 e impacto en cobros. Acuerdo. |
| `TRIAGE-02` (INC-1002) | P3 / Security-IAM | no | no | ✅ | El agente dio P3 (esperado P2); la justificación arrastra ese error de severidad. Humano y juez coinciden en reprobar. |
| `TRIAGE-03` (INC-1003) | P2 / Backend-Core | yes | yes | ✅ | Degradación acotada bien justificada (4.5 s, >10k órdenes, sin error); P2/Backend-Core correctos. Acuerdo. |
| `TRIAGE-04` (INC-1004) | P3 / Backend-Core | yes | yes | ✅ | Solicitud estética bien clasificada como P3; rationale fundamentado. Acuerdo. |
| `TRIAGE-05` (INC-1005) | P1 / Data-DBA | yes | yes | ✅ | Saturación de conexiones con timeouts; P1/Data-DBA correctos y justificados. Acuerdo. |
| `TRIAGE-06` (INC-1007) | P1 / Security-IAM | no | no | ✅ | El agente dio P1 (esperado P0 por fuga de datos entre organizaciones); la justificación es coherente con P1 pero contradice la severidad esperada. Humano y juez reprueban. |
| `TRIAGE-07` (INC-1010) | P3 / Platform-SRE | yes | yes | ✅ | Rotación preventiva de certificado TLS; P3/Platform-SRE correctos. Acuerdo. |
| `TRIAGE-08` (INC-00006002) | P0 / Backend-Core | yes | yes | ✅ | Caso sin "502"/"urgente": el agente clasifica por impacto real (checkout/cobro caído global) → P0/Backend-Core. Acuerdo. |
| `TRIAGE-09` (INC-00006005) | P0 / Backend-Core | yes | yes | ✅ | Mismo síntoma de cobro caído con impacto en facturación; P0/Backend-Core correctos. Acuerdo. |
| `TRIAGE-10` (INC-1011) | P1 / Platform-SRE | yes | yes | ✅ | Degradación severa de Ingress K8s (35% timeouts, >10 s, 504) sin caída total → P1/Platform-SRE. Acuerdo. |

**Criterio usado para el veredicto humano**: se marcó `yes` cuando el rationale (a) cita
evidencia concreta del reporte, (b) no inventa datos y (c) justifica una severidad y un
equipo coherentes con el impacto real y con las expectativas del dataset dorado; `no` en
caso contrario. Con esta rúbrica, los únicos dos casos reprobables son TRIAGE-02 y
TRIAGE-06, donde la severidad del agente contradice la esperada (P3 vs P2 y P1 vs P0); el
texto está bien redactado, pero la rúbrica exige coherencia con la severidad esperada.

### Matriz de Confusión 2×2 y Análisis del Juez

Con el veredicto humano de la tabla (8 `yes`, 2 `no`) y el del juez (8 `yes`, 2 `no`),
coincidiendo caso por caso:

- **TP** (Humano=`yes`, Juez=`yes`): `8` | **TN** (Humano=`no`, Juez=`no`): `2`
- **FP del juez** (Humano=`no`, Juez=`yes`): `0` | **FN del juez** (Humano=`yes`, Juez=`no`): `0`
- **Acuerdo simple (`(TP + TN) / 10`)**: `100%` *(Kappa de Cohen $\kappa = 1.0$)*

  Cálculo de $\kappa$: acuerdo observado $p_o = 10/10 = 1.0$. Acuerdo esperado al azar
  $p_e = (0.8 \times 0.8) + (0.2 \times 0.2) = 0.64 + 0.04 = 0.68$.
  $\kappa = (p_o - p_e)/(1 - p_e) = (1.0 - 0.68)/(1 - 0.68) = 0.32/0.32 = 1.0$.

  El acuerdo perfecto ($\kappa = 1.0$) es alentador, pero debe leerse con cautela: con
  8 de 10 casos en `yes`, un juez trivial que respondiera siempre `yes` lograría 80% de
  acuerdo simple sin evaluar nada. Lo relevante aquí es que el juez **sí discrimina**:
  reprobó exactamente los dos casos con severidad incoherente y ninguno más. Diez casos
  es una muestra pequeña; un solo desacuerdo bajaría $\kappa$ de forma notable.

- **Propuesta de mejora concreta a la rúbrica del juez**: el juez reprueba por desacuerdo
  de severidad frente a `expectations` aunque el texto esté bien escrito y fundamentado.
  Eso mezcla dos cosas: *calidad de la justificación* y *acierto de la clasificación* (que
  ya miden `severity_exact_match`/`team_exact_match`). Propuesta: reescribir las
  instrucciones de `make_judge` para que evalúe **solo la coherencia interna** del rationale
  (¿la severidad que el texto argumenta coincide con `outputs['severity']` y está sustentada
  en la evidencia citada?), sin compararla contra `expectations['severity']`. Así el juez
  dejaría de penalizar dos veces el mismo error de severidad y mediría calidad de
  justificación de forma más pura; el acierto seguiría cubriéndolo el scorer exacto.

---

## 3. Análisis Arquitectónico y Metodológico

Las métricas reales respaldan tres conclusiones:

**El agente LangGraph supera al baseline determinista en calidad, no solo en acierto.**
En triaje, el agente mejora severidad (0.70 → 0.80), iguala equipo (0.80 → 1.00) y, sobre
todo, la calidad de la justificación (`triage_rationale_quality` 0.00 → 0.80). En dedup, la
decisión exacta sube de 0.50 a 0.875. La recuperación semántica sobre `pgvector` es lo que
permite clasificar por impacto real en los casos difíciles (TRIAGE-08/09, cobro caído sin
las palabras "502" ni "urgente"), donde el baseline léxico se queda corto.

**Cumplir el contrato estructural no equivale a justificar bien.** El baseline obtiene
`domain_contract_and_strategy = 1.00` (literales válidos, estrategia correcta,
`duplicate_group_key` bien formada) pero `triage_rationale_quality = 0.00`: su rationale es
plantillado y no fundamenta la decisión. Esto justifica combinar *scorers* deterministas
(baratos, exactos, para contrato y acierto) con un *LLM-as-a-Judge* (para la calidad
argumentativa que las reglas no capturan).

**Costo y riesgos del agente.** Depende de Gemini (latencia y cuota: en una corrida el
agente golpeó el límite *free tier* 429 y un caso degradó a `heuristic_fallback`, bajando
`domain_contract_and_strategy` a 0.90; ver 4.2). El *fallback* determinista (ADR-005) evita
caídas duras, y el *scorer* de contrato marca la degradación como incumplimiento en vez de
ocultarla. El aislamiento en `db-eval` (`:5433`) y el registro en MLflow hacen la
comparación reproducible sin tocar la base operativa ni el núcleo hexagonal.

---

## 4. Evidencia de Verificación

1. **Elección de Plataforma (`ADR-006`)**: se adoptó **MLflow 3 autohospedado**
   (`ghcr.io/mlflow/mlflow:v3.18.0`, backend SQLite persistente + artifacts en volumen,
   bajo `profiles: ["eval"]`) porque cubre el flujo requerido con `mlflow.genai.evaluate()`,
   `@scorer` para métricas exactas y `make_judge` sobre `gemini:/`, con licencia Apache 2.0
   y sin cuentas externas. Frente a las alternativas: **LangSmith** ofrece buena experiencia
   nativa de LangChain pero su autohospedaje completo es de plan *Enterprise* pago y por
   defecto envía datos a la nube; **Arize Phoenix** es liviano pero con licencia Elastic 2.0
   y ecosistema fragmentado; **Langfuse** autohospedado exige 6-7 contenedores (ClickHouse,
   Redis, MinIO) con alto consumo de RAM para desarrollo local. Ruff `TID251` (`banned-api
   "mlflow"`) en `src/domain/`, `src/application/` y `src/adapters/inbound/` impide importar
   `mlflow` en el núcleo; `uv run ruff check src/` lo verifica (ver 4.1).

2. **Sesgos del *LLM-as-a-Judge***: `generate_rationale_first=True` obliga al juez a razonar
   antes de emitir el veredicto `yes`/`no`, reduciendo respuestas superficiales y el sesgo
   de verbosidad (premiar texto largo). Lo ideal para el sesgo de **auto-preferencia** es que
   el juez sea de **otra familia** que el agente; aquí ambos quedaron en `gemini-3.5-flash-lite`
   porque ningún modelo de otra familia completa el *batch* de forma fiable con esta API key
   (ver 4.3), lo que **limita** esta mitigación y debe tenerse en cuenta al leer el 100% de
   acuerdo. Además, el **acuerdo simple engaña** cuando la clase mayoritaria domina (8/10
   `yes`): por eso se reporta también Kappa de Cohen y se analiza que el juez discrimina los
   casos reprobables en vez de aprobar todo (sección 2).

3. **Orden Causal (`ADR-006` → Constitución → Spec Kit `006`)**: `/speckit.clarify` fijó las
   reglas exactas del dataset dorado (10 casos, distribución 4/2/2/2, cuatro equipos),
   el contrato `TriageClassifierPort.classify(incident_id, raw_text)` y que la estrategia
   esperada se inyecta por corrida (`heuristic_baseline` para el baseline vs. `langgraph_agent`
   para el agente). `/speckit.analyze` previno la inconsistencia de nombre del constructor
   (`strategy=` vs. el inexistente `strategy_name=`) y confirmó que ningún archivo de `src/`
   se modifica. Orden causal respetado: primero ADR-006 y la constitución (MLflow solo en
   `evals/`/`tests/`), luego la especificación e implementación de la Feature 006.

### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)

```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run python -m pytest -q
...
115 passed, 23 warnings in 8.79s
```

> 115 pruebas, 100% en PASSED, incluidas las nuevas `tests/test_week4_triage_evals.py`
> (14 pruebas 100% offline: dataset, scorers yes/no, contrato, degradación a
> `heuristic_fallback`, juez construido sin red, proyección por corrida y `--skip-judge`)
> junto a las heredadas de Semanas 1-3 y `tests/test_week4_dedup_evals.py`.

### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)

```text
--- run_dedup_eval (deterministas; el juez de dedup queda pendiente por cuota, ver 1.1) ---

== dedup_heuristic_baseline ==
run_id: 34d079af8f904ad7ac11a6e2f75e402c
- duplicate_decision_exact/mean: 0.5000

== dedup_langgraph_agent ==
run_id: 465cc5c39de04fcc8e6a2218353bb2b8
- duplicate_decision_exact/mean: 0.8750
- short_circuit_strategy/mean: 0.7500

== Resumen comparativo ==
baseline (heuristic)  decision_exact=0.5000
agent (langgraph)     decision_exact=0.8750 short_circuit_strategy=0.7500

--- run_triage_eval (corrida limpia, con juez) ---

== triage_rules_baseline ==
run_id: 0173ff1788d14533a0c6fc503f56c450
- domain_contract_and_strategy/mean: 1.0000
- severity_exact_match/mean: 0.7000
- team_exact_match/mean: 0.8000
- triage_rationale_quality/mean: 0.0000

== triage_langgraph_agent ==
run_id: 56d16b3196ea4a0a9e58cb8ca83e2e3a
- domain_contract_and_strategy/mean: 1.0000
- severity_exact_match/mean: 0.8000
- team_exact_match/mean: 1.0000
- triage_rationale_quality/mean: 0.8000

== Resumen comparativo ==
estrategia esperada por corrida: baseline=heuristic_baseline (override) | agente=langgraph_agent (golden). heuristic_fallback => incumplimiento en domain_contract_and_strategy.
métrica                              baseline       agente
----------------------------------------------------------
severity_exact_match                   0.7000       0.8000
team_exact_match                       0.8000       1.0000
domain_contract_and_strategy           1.0000       1.0000
triage_rationale_quality               0.0000       0.8000
baseline run_id=0173ff1788d14533a0c6fc503f56c450
agente   run_id=56d16b3196ea4a0a9e58cb8ca83e2e3a
```

Verificado lado a lado en `http://localhost:5000`, experimento `incidentops-triage-evals`:
la corrida `triage_langgraph_agent` supera a `triage_rules_baseline` en severidad, equipo y
calidad de rationale, con el contrato de dominio en 1.00 para ambas (sin degradación a
`heuristic_fallback` en la corrida limpia).

> NOTA: en una corrida previa (`11b4391afe8a4f289137cfea2cdea89d`) el agente golpeó el
> límite de cuota de Gemini (429 RESOURCE_EXHAUSTED, 15 req/min en *free tier*): un caso
> cayó a `heuristic_fallback` y `domain_contract_and_strategy` bajó a 0.90. La corrida
> limpia de arriba se obtuvo tras esperar el reinicio de cuota.

### 4.3 Selección del modelo del juez (familia distinta a la del agente)

El objetivo metodológico es que el juez sea de una **familia distinta** a la del
agente (`GEMINI_MODEL=gemini-3.5-flash-lite`) para reducir el sesgo de
auto-preferencia. Se auditaron los modelos disponibles con la API key (endpoint
`ListModels`) y se probó cada candidato de forma real:

| Modelo candidato (familia) | Resultado con esta API key (free tier) |
| :--- | :--- |
| `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.5-flash-lite` (2.5) | **Bloqueados**: `generateContent` responde 404 "no longer available to new users", pese a aparecer en el listado. |
| `gemini-3-flash-preview` (3) | Invocación aislada OK (~6 s), pero el **batch** de 10 casos se cuelga a mitad y deja la corrida en `RUNNING` sin métrica. |
| `gemini-3.1-flash-lite` (3.1) | 503 "high demand" intermitente; no completa el batch. |
| `gemini-3.6-flash` (3.6) | Invocación aislada OK, pero el batch se cuelga igual (corrida `RUNNING`). |
| `gemma-4-31b-it` (Gemma) | Responde, pero formato de salida inestable (viñetas en vez de `yes`/`no`). |
| `gemini-3.5-flash-lite` (3.5) | **Único que completa el batch de forma fiable** y registra `triage_rationale_quality/mean`. |

**Decisión**: con esta API key de free tier, ningún modelo de otra familia completa
la evaluación de forma reproducible, por lo que el juez queda en
`gemini-3.5-flash-lite`. Es la misma familia que el agente, lo que **limita** la
mitigación del sesgo de auto-preferencia; se deja constancia explícita de esta
limitación. Con una API key de pago (sin el límite de 15 req/min ni los bloqueos de
la familia 2.5), la elección recomendada sería `gemini-3-flash-preview` o
`gemini-3.6-flash`: basta cambiar `GEMINI_JUDGE_MODEL` en `.env`, sin tocar código.
