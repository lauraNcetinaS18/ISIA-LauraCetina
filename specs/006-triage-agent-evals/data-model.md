# Fase 1 — Modelo de datos

**Feature**: `006-triage-agent-evals` | **Fecha**: 2026-12-10

La evaluación no introduce entidades de negocio ni cambios de esquema. Define estructuras de datos
propias en `evals/` y consume `TriageResult` como contrato público.

## Entidades

### 1. Caso dorado (`triage_golden.json`)

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `case_id` | string | sí | Único; formato `TRIAGE-NN`. |
| `category` | string | no | Etiqueta descriptiva (`outage_global`, `security`, `degradation`, `cosmetic`, `preventive`, ...). |
| `inputs.incident_id` | string | sí | Único en el dataset; se preserva en `outputs`. |
| `inputs.title` | string | sí | Título descriptivo del reporte; no se pasa a `classify(incident_id, raw_text)`. |
| `inputs.raw_text` | string | sí | No vacío; texto del reporte. |
| `expectations.incident_id` | string | sí | Igual a `inputs.incident_id` (permite validar preservación). |
| `expectations.severity` | `"P0" \| "P1" \| "P2" \| "P3"` | sí | Curado por impacto real, no por baseline. |
| `expectations.recommended_team` | `"Backend-Core" \| "Platform-SRE" \| "Data-DBA" \| "Security-IAM"` | sí | Equipo esperado. |
| `expectations.expected_agent_strategy` | `"langgraph_agent"` | sí | Estrategia esperada de la corrida del agente. |
| `expectations.notes` | string | no | Justificación de la curación. |

**Invariantes del dataset** (validadas en `load_triage_dataset()` antes de ejecutar):

- Exactamente **10** filas.
- Distribución de `severity`: **4 P0, 2 P1, 2 P2, 2 P3**.
- Cobertura de **los cuatro** equipos en `recommended_team`.
- Sin `incident_id` duplicado y sin `case_id` duplicado.
- Todos los campos obligatorios presentes y no vacíos.

**Estrategia esperada (en el archivo + inyección por corrida)**:

Cada caso declara `expectations.expected_agent_strategy = "langgraph_agent"`. El runner carga el
dataset una vez y, por corrida, crea una copia de `expectations` con `expected_strategy`:

- baseline → `"heuristic_baseline"` (sobrescribe `expected_agent_strategy` para esa corrida)
- agente → el valor del archivo, `"langgraph_agent"`

`inputs.title` es descriptivo y se ignora al invocar `classify(incident_id, raw_text)`.

### 2. Observación de triaje (salida del `predict_fn`)

Derivada de `TriageResult` (`src/domain/models.py`), serializada a `dict`:

| Campo | Tipo | Origen |
|---|---|---|
| `incident_id` | string | `TriageResult.incident_id` |
| `severity` | string | `TriageResult.severity` |
| `component` | string | `TriageResult.component` |
| `recommended_team` | string | `TriageResult.recommended_team` |
| `rationale` | string | `TriageResult.rationale` |
| `strategy` | string | `TriageResult.strategy` |
| `duplicate_group_key` | string \| null | `TriageResult.duplicate_group_key` |
| `similar_incident_ids` | list[string] | `list(TriageResult.similar_incident_ids)` (máx. 3 por `_MAX_SIMILAR`) |

### 3. Puntuación (`Feedback`)

- Valor binario `"yes"`/`"no"`.
- `rationale` textual con el detalle de la comparación.
- Scorers deterministas: `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy`.
- Juez: `triage_rationale_quality` (binario, con explicación).

### 4. Corrida de evaluación y experimento

- Experimento: `incidentops-triage-evals`.
- Corridas: `triage_heuristic_baseline`, `triage_langgraph_agent`.
- Parámetros mínimos: `dataset_size`, `dataset_path`, `eval_db_isolated`, `skip_judge`,
  `classifier`, `expected_strategy` y, para el agente, `gemini_model`, `gemini_embedding_model`,
  `gemini_judge_model`.

## Reglas de validación por scorer

### `severity_exact_match`

`yes` si `outputs["severity"] == expectations["severity"]`; `no` en caso contrario.

### `team_exact_match`

`yes` si `outputs["recommended_team"] == expectations["recommended_team"]`; `no` en caso contrario.

### `domain_contract_and_strategy`

`yes` solo si **todas** se cumplen:

1. `severity ∈ {P0,P1,P2,P3}`.
2. `recommended_team ∈ {Backend-Core,Platform-SRE,Data-DBA,Security-IAM}`.
3. `rationale` presente y explicativo (`strip()` no vacío y longitud >= 20 caracteres).
4. `strategy == expectations["expected_strategy"]` (`expected_strategy` inyectado por corrida;
   si no está presente, se usa `expectations.get("expected_agent_strategy")`).
5. `heuristic_fallback` ⇒ `no` (degradación), aunque el resto cumpla.
6. `incident_id == expectations["incident_id"]` (preservado).
7. `duplicate_group_key` es nulo **o**, si está presente, cumple `^[a-z0-9-]+:[a-z0-9-]+$`
   (forma `<component>:<symptom_category>`). El campo es opcional según `Observación de triaje.duplicate_group_key`.
8. `similar_incident_ids` es lista con longitud <= 3.

Cualquier fallo produce `no` con `rationale` que enumera los motivos.

### `triage_rationale_quality` (juez)

- Binario `yes`/`no` con explicación.
- Criterios: **fundamentación** en `{{ inputs }}`, **ausencia de alucinaciones** y **coherencia**
  con `{{ outputs }}`/`{{ expectations }}`.
- Modelo: `GEMINI_JUDGE_MODEL` (default `gemini-2.5-flash`), vía `make_judge`.
- Se construye sin invocarse en pruebas offline.

## Transiciones de estado de una corrida

```text
cargar dataset → validar (10 / 4-2-2-2 / 4 equipos / sin duplicados)
  → inyectar expected_strategy
  → prepare_eval_environment() (db-eval aislada)
  → mlflow.genai.evaluate(predict_fn, scorers)
  → registrar run_name + params + métricas
```

Un dataset inválido, una URL operativa o la falta de `MLFLOW_TRACKING_URI` abortan antes de escribir
en la base operativa.
