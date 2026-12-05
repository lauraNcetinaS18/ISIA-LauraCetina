"""Inspección de experimentos de evaluación de duplicados en MLflow 3.

Consulta corridas y traces, y genera un reporte Markdown comparativo.
`render_experiment_markdown()` es pura (sin red/MLflow/FS) para pruebas offline.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
from typing import Any

import mlflow
import pandas as pd

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
DEFAULT_EXPERIMENT = "incidentops-dedup-evals"
RUN_MAX_RESULTS = 100000
TRACE_MAX_RESULTS = 1000


def load_dataset_expectations_by_incident_id(
    dataset_path: Path = DATASET_PATH,
) -> dict[str, dict[str, Any]]:
    """Carga expectations del dataset golden indexadas por incident_id (asociación inequívoca)."""
    with dataset_path.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise ValueError("dedup_golden.json debe contener una lista JSON.")

    mapping: dict[str, dict[str, Any]] = {}
    for row in rows:
        inputs = row.get("inputs") or {}
        incident_id = inputs.get("incident_id")
        if not incident_id:
            continue
        incident_id = str(incident_id)
        if incident_id in mapping:
            raise ValueError(f"incident_id duplicado en dataset golden: {incident_id}")
        mapping[incident_id] = row.get("expectations") or {}
    return mapping


def _safe_json(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        try:
            return json.loads(text)
        except Exception:
            return value
    return value


def _as_dict(value: Any) -> dict[str, Any]:
    value = _safe_json(value)
    if isinstance(value, dict):
        return value
    return {}


def _stringify_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        return f"{value:.4f}"
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _normalize_run_rows(runs_df: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if runs_df is None or runs_df.empty:
        return rows

    for _, row in runs_df.iterrows():
        data = row.to_dict()
        run_name = (
            data.get("tags.mlflow.runName")
            or data.get("tags.mlflow.run_name")
            or data.get("run_name")
            or ""
        )
        metrics: dict[str, Any] = {}
        params: dict[str, Any] = {}
        for key, value in data.items():
            if not isinstance(key, str):
                continue
            if key.startswith("metrics."):
                metrics[key[len("metrics.") :]] = value
            elif key.startswith("params."):
                params[key[len("params.") :]] = value
        rows.append(
            {
                "run_id": str(data.get("run_id") or ""),
                "run_name": str(run_name),
                "start_time": data.get("start_time"),
                "end_time": data.get("end_time"),
                "metrics": metrics,
                "params": params,
            }
        )
    return rows


def select_latest_runs(
    runs: list[dict[str, Any]], run_name_filter: str | None = None
) -> list[dict[str, Any]]:
    """Selecciona la corrida más reciente por run_name (función pura)."""
    filtered = list(runs)
    if run_name_filter:
        filtered = [r for r in filtered if r.get("run_name") == run_name_filter]

    grouped: dict[str, list[dict[str, Any]]] = {}
    for run in filtered:
        grouped.setdefault(str(run.get("run_name") or ""), []).append(run)

    selected: list[dict[str, Any]] = []
    for run_name, items in grouped.items():
        def sort_key(item: dict[str, Any]) -> tuple[pd.Timestamp, str]:
            ts = pd.to_datetime(item.get("start_time"), utc=True, errors="coerce")
            if pd.isna(ts):
                ts = pd.to_datetime(item.get("end_time"), utc=True, errors="coerce")
            if pd.isna(ts):
                ts = pd.Timestamp.min.tz_localize("UTC")
            return (ts, str(item.get("run_id") or ""))

        latest = max(items, key=sort_key)
        selected.append({**latest, "run_name": run_name})

    return sorted(selected, key=lambda r: (str(r.get("run_name") or ""), str(r.get("run_id") or "")))


def _pick_span_payload(trace: Any, *, want: str) -> dict[str, Any]:
    """Extrae inputs/outputs de spans de forma defensiva (sin asumir span raíz único)."""
    spans = []
    try:
        spans = list(trace.search_spans())
    except Exception:
        spans = []

    def value_of(span: Any) -> Any:
        return getattr(span, want, None)

    root = None
    for span in spans:
        if getattr(span, "parent_id", None) is None:
            root = span
            break

    candidates: list[Any] = []
    if root is not None:
        candidates.append(root)
    # Preferir spans tipo predict/eval con payload útil.
    for span in spans:
        name = str(getattr(span, "name", "") or "").lower()
        if "predict" in name or "eval" in name or "agenteval" in name:
            candidates.append(span)
    for span in spans:
        if span not in candidates:
            candidates.append(span)

    known_output_keys = {"is_duplicate", "duplicate_of", "strategy", "rationale", "candidate_ids"}
    for span in candidates:
        payload = _as_dict(value_of(span))
        if not payload:
            continue
        if want == "outputs":
            if known_output_keys.intersection(payload.keys()) or payload:
                return payload
        else:
            return payload

    # Fallback a trace.data.request/response.
    data = getattr(trace, "data", None)
    if data is not None:
        raw = getattr(data, "request" if want == "inputs" else "response", None)
        payload = _as_dict(raw)
        if payload:
            return payload
        parsed = _safe_json(raw)
        if isinstance(parsed, (dict, list, str)) and parsed not in ({}, ""):
            return {"value": parsed} if not isinstance(parsed, dict) else parsed
    return {}


def _extract_expectations(trace: Any, incident_id: str, expectations_by_incident_id: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], str]:
    """Obtiene expectations desde trace assessments; fallback al dataset por incident_id."""
    try:
        assessments = list(trace.search_assessments(type="expectation"))
    except Exception:
        assessments = []

    if assessments:
        result: dict[str, Any] = {}
        for assessment in assessments:
            name = getattr(assessment, "name", None) or "expectation"
            value = getattr(assessment, "value", None)
            if name in result:
                # Conserva múltiples valores sin perder información.
                existing = result[name]
                if not isinstance(existing, list):
                    result[name] = [existing]
                result[name].append(value)
            else:
                result[name] = value
        return result, "trace"

    if incident_id in expectations_by_incident_id:
        return dict(expectations_by_incident_id[incident_id]), "dataset"

    return {}, "missing"


def _extract_feedbacks(trace: Any) -> list[dict[str, Any]]:
    try:
        assessments = list(trace.search_assessments(type="feedback"))
    except Exception:
        assessments = []
    feedbacks: list[dict[str, Any]] = []
    for assessment in assessments:
        feedbacks.append(
            {
                "name": getattr(assessment, "name", None) or "",
                "value": getattr(assessment, "value", None),
                "rationale": getattr(assessment, "rationale", None),
            }
        )
    feedbacks.sort(key=lambda item: (str(item.get("name") or ""), str(item.get("value") or "")))
    return feedbacks


def fetch_experiment_report_data(
    *,
    experiment_name: str,
    tracking_uri: str,
    run_name_filter: str | None = None,
    dataset_path: Path = DATASET_PATH,
) -> dict[str, Any]:
    """Obtiene datos de MLflow y los normaliza a estructuras puras para render."""
    if not tracking_uri:
        raise ValueError("MLFLOW_TRACKING_URI/--tracking-uri es obligatorio.")

    mlflow.set_tracking_uri(tracking_uri)
    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        raise ValueError(f"Experimento no encontrado: {experiment_name!r}")

    notes: list[str] = []
    expectations_by_incident_id = load_dataset_expectations_by_incident_id(dataset_path)

    runs_df = mlflow.search_runs(
        experiment_ids=[experiment.experiment_id],
        output_format="pandas",
        max_results=RUN_MAX_RESULTS,
    )
    if len(runs_df) >= RUN_MAX_RESULTS:
        notes.append(
            f"Advertencia: search_runs devolvió {len(runs_df)} filas (límite {RUN_MAX_RESULTS}); "
            "los resultados pueden estar incompletos (API sin page_token público en MLflow 3.18.0)."
        )

    runs = _normalize_run_rows(runs_df)
    selected_runs = select_latest_runs(runs, run_name_filter=run_name_filter)
    if run_name_filter and not selected_runs:
        notes.append(f"No se encontraron corridas con run_name={run_name_filter!r}.")
    if not run_name_filter and not selected_runs:
        notes.append("No se encontraron corridas en el experimento.")

    cases_by_run: dict[str, list[dict[str, Any]]] = {}
    for run in selected_runs:
        run_id = str(run.get("run_id") or "")
        run_name = str(run.get("run_name") or "")
        try:
            traces = mlflow.search_traces(
                locations=[experiment.experiment_id],
                run_id=run_id,
                return_type="list",
                max_results=TRACE_MAX_RESULTS,
            )
        except Exception as exc:
            notes.append(f"No se pudieron obtener traces de {run_name} ({run_id}): {exc}")
            cases_by_run[run_id] = []
            continue

        if len(traces) >= TRACE_MAX_RESULTS:
            notes.append(
                f"Advertencia: {run_name} ({run_id}) devolvió {len(traces)} traces "
                f"(límite {TRACE_MAX_RESULTS}); pueden faltar casos."
            )

        cases: list[dict[str, Any]] = []
        for trace in traces:
            cases.append(extract_case_from_trace(trace, expectations_by_incident_id))

        cases.sort(key=lambda c: (str(c.get("incident_id") or "zzz"), str(c.get("trace_id") or "")))
        cases_by_run[run_id] = cases
        if not cases:
            notes.append(f"La corrida {run_name} ({run_id}) no tiene traces.")

    return {
        "experiment": {"name": experiment.name, "experiment_id": experiment.experiment_id},
        "selected_runs": selected_runs,
        "cases_by_run": cases_by_run,
        "notes": notes,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspecciona corridas de evaluación en MLflow.")
    parser.add_argument("--experiment", default=DEFAULT_EXPERIMENT, help="Nombre del experimento MLflow.")
    parser.add_argument("--run-name", default=None, help="Filtra por nombre de corrida (run_name).")
    parser.add_argument(
        "--tracking-uri",
        default=os.environ.get("MLFLOW_TRACKING_URI"),
        help="URI de tracking de MLflow (por defecto MLFLOW_TRACKING_URI).",
    )
    parser.add_argument("--output", default=None, help="Ruta de salida para exportar el reporte Markdown.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    report = fetch_experiment_report_data(
        experiment_name=args.experiment,
        tracking_uri=args.tracking_uri,
        run_name_filter=args.run_name,
        dataset_path=DATASET_PATH,
    )
    markdown = render_experiment_markdown(
        experiment=report["experiment"],
        selected_runs=report["selected_runs"],
        cases_by_run=report["cases_by_run"],
        notes=report["notes"],
    )
    print(markdown)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")
        print(f"\nReporte exportado a: {output_path}")


def extract_case_from_trace(
    trace: Any, expectations_by_incident_id: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Normaliza un trace a un caso de reporte (defensivo)."""
    trace_id = getattr(getattr(trace, "info", None), "trace_id", None) or getattr(trace, "trace_id", "")
    try:
        inputs = _pick_span_payload(trace, want="inputs")
        outputs = _pick_span_payload(trace, want="outputs")
        rationale = outputs.get("rationale") if isinstance(outputs, dict) else ""
        incident_id = None
        if isinstance(inputs, dict):
            incident_id = inputs.get("incident_id")
        if not incident_id and isinstance(outputs, dict):
            incident_id = outputs.get("incident_id")
        incident_id = str(incident_id) if incident_id else f"unknown-{trace_id}"

        expectations, expectations_source = _extract_expectations(
            trace, incident_id, expectations_by_incident_id
        )
        feedbacks = _extract_feedbacks(trace)
        return {
            "incident_id": incident_id,
            "trace_id": str(trace_id),
            "inputs": inputs,
            "outputs": outputs,
            "rationale": rationale or "",
            "expectations": expectations,
            "expectations_source": expectations_source,
            "feedbacks": feedbacks,
        }
    except Exception as exc:
        return {
            "incident_id": f"unknown-{trace_id}",
            "trace_id": str(trace_id),
            "inputs": {},
            "outputs": {},
            "rationale": "",
            "expectations": {},
            "expectations_source": "missing",
            "feedbacks": [],
            "extraction_error": str(exc),
        }


def _json_block(value: Any) -> str:
    return "```json\n" + json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n```"


def render_experiment_markdown(
    *,
    experiment: dict[str, Any],
    selected_runs: list[dict[str, Any]],
    cases_by_run: dict[str, list[dict[str, Any]]],
    notes: list[str] | None = None,
) -> str:
    """Renderiza el reporte en Markdown (pura, sin IO/red/MLflow)."""
    lines: list[str] = []
    lines.append("# Reporte de evaluación MLflow")
    lines.append("")
    lines.append(f"- Experimento: `{experiment.get('name', '')}`")
    lines.append(f"- Experiment ID: `{experiment.get('experiment_id', '')}`")
    lines.append(f"- Corridas seleccionadas: {len(selected_runs)}")
    lines.append("")

    notes = notes or []
    if notes:
        lines.append("## Notas")
        lines.append("")
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")

    lines.append("## Comparativa de métricas (/mean)")
    lines.append("")
    metric_names = sorted(
        {
            key
            for run in selected_runs
            for key in (run.get("metrics") or {}).keys()
            if isinstance(key, str) and key.endswith("/mean")
        }
    )
    headers = ["run_name", "run_id", *metric_names]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
    if not selected_runs:
        lines.append("| " + " | ".join(["(sin corridas)"] + [""] * (len(headers) - 1)) + " |")
    for run in selected_runs:
        row = [str(run.get("run_name") or ""), str(run.get("run_id") or "")]
        metrics = run.get("metrics") or {}
        for metric in metric_names:
            row.append(_stringify_cell(metrics.get(metric, "n/a")))
        lines.append("| " + " | ".join(_stringify_cell(v) for v in row) + " |")
    lines.append("")

    for run in selected_runs:
        run_id = str(run.get("run_id") or "")
        run_name = str(run.get("run_name") or "")
        lines.append(f"## Corrida: {run_name}")
        lines.append("")
        lines.append(f"- run_id: `{run_id}`")
        lines.append(f"- start_time: `{_stringify_cell(run.get('start_time'))}`")
        lines.append("")

        cases = sorted(
            list(cases_by_run.get(run_id, [])),
            key=lambda c: (str(c.get("incident_id") or "zzz"), str(c.get("trace_id") or "")),
        )
        if not cases:
            lines.append("_Esta corrida no tiene traces._")
            lines.append("")
            continue

        lines.append(f"Casos (ordenados por incident_id): {len(cases)}")
        lines.append("")

        for case in cases:
            incident_id = str(case.get("incident_id") or "unknown")
            lines.append(f"### {incident_id}")
            lines.append("")
            if case.get("trace_id"):
                lines.append(f"- trace_id: `{case.get('trace_id')}`")
            source = case.get("expectations_source")
            if source and source != "trace":
                lines.append(f"- expectations_source: `{source}` (fallback)")
            if case.get("extraction_error"):
                lines.append(f"- extraction_error: `{_stringify_cell(case.get('extraction_error'))}`")
            lines.append("")

            lines.append("#### Inputs")
            lines.append("")
            lines.append(_json_block(case.get("inputs", {})))
            lines.append("")

            lines.append("#### Outputs")
            lines.append("")
            lines.append(_json_block(case.get("outputs", {})))
            lines.append("")

            lines.append("#### Rationale del agente")
            lines.append("")
            rationale = case.get("rationale") or ""
            if rationale:
                lines.append("```text")
                lines.append(str(rationale))
                lines.append("```")
            else:
                lines.append("_Sin rationale._")
            lines.append("")

            lines.append("#### Expectations")
            lines.append("")
            lines.append(_json_block(case.get("expectations", {})))
            lines.append("")

            lines.append("#### Feedback / scorers")
            lines.append("")
            feedbacks = case.get("feedbacks") or []
            lines.append("| name | value | rationale |")
            lines.append("| --- | --- | --- |")
            if not feedbacks:
                lines.append("| (sin feedback) |  |  |")
            else:
                for fb in feedbacks:
                    lines.append(
                        "| "
                        + " | ".join(
                            [
                                _stringify_cell(fb.get("name")),
                                _stringify_cell(fb.get("value")),
                                _stringify_cell(fb.get("rationale")),
                            ]
                        )
                        + " |"
                    )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


if __name__ == "__main__":
    main()
