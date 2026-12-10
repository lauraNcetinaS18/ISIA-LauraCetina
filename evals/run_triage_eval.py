"""Runner de evaluaciÃ³n de triaje de incidentes con MLflow 3.

Ejecuta dos corridas independientes sobre el mismo dataset dorado de 10 casos:
- triage_rules_baseline: `RuleBasedTriageClassifier(strategy="heuristic_baseline")`
  (referencia determinista; estrategia esperada `heuristic_baseline`).
- triage_langgraph_agent: `LangGraphTriageAgent` sobre `PgVectorIncidentSemanticStore`
  en db-eval (estrategia esperada `langgraph_agent`; juez LLM opcional).

Usa exclusivamente EVAL_DATABASE_URL (db-eval) mediante prepare_eval_environment().
No modifica cÃ³digo de `src/` ni toca la base operativa.

Nota de contrato: el constructor real del baseline recibe `strategy=` (no
`strategy_name=`), segÃºn `src/adapters/outbound/langgraph_triage_agent.py`. Se
usa `strategy="heuristic_baseline"` para que `TriageResult.strategy` reporte
exactamente esa estrategia sin modificar `src/`.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
from typing import Any, Callable

import mlflow
from mlflow.genai import scorer

from evals.scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import prepare_eval_environment, resolve_eval_database_url
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "triage_golden.json"
EXPERIMENT_NAME = "incidentops-triage-evals"
BASELINE_STRATEGY = "heuristic_baseline"
AGENT_STRATEGY = "langgraph_agent"
# Estrategia declarada en el dataset dorado (clave `expected_agent_strategy`).
# Se conserva solo para trazabilidad en MLflow; nunca se reescribe el archivo.
GOLDEN_EXPECTED_AGENT_STRATEGY = "langgraph_agent"

EXPECTED_SEVERITY_DISTRIBUTION: dict[str, int] = {"P0": 4, "P1": 2, "P2": 2, "P3": 2}
EXPECTED_TEAMS: frozenset[str] = frozenset(
    {"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"}
)


def _load_golden_rows() -> list[dict[str, Any]]:
    """Lee y valida el dataset dorado SIN transformarlo.

    Abre el archivo en modo lectura y nunca lo reescribe: el dataset dorado
    permanece intacto en disco. Valida 10 casos, la distribuciÃ³n 4/2/2/2 de
    severidad, los cuatro equipos y ausencia de `case_id`/`incident_id`
    duplicados antes de ejecutar cualquier corrida. Devuelve las filas crudas
    tal como estÃ¡n en el archivo; la inyecciÃ³n de la estrategia esperada ocurre
    despuÃ©s, sobre copias, en `_project_for_run`.
    """
    with DATASET_PATH.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise ValueError("triage_golden.json debe contener una lista JSON.")
    if len(rows) != 10:
        raise ValueError(f"triage_golden.json debe tener 10 casos; tiene {len(rows)}.")

    severity_counts: dict[str, int] = {}
    teams_seen: set[str] = set()
    incident_ids: set[str] = set()
    case_ids: set[str] = set()

    for row in rows:
        inputs = row.get("inputs") or {}
        expectations = row.get("expectations") or {}

        case_id = row.get("case_id")
        incident_id = inputs.get("incident_id")
        if case_id in case_ids:
            raise ValueError(f"case_id duplicado en el dataset dorado: {case_id!r}.")
        if incident_id in incident_ids:
            raise ValueError(
                f"incident_id duplicado en el dataset dorado: {incident_id!r}."
            )
        case_ids.add(case_id)
        incident_ids.add(incident_id)

        severity = expectations.get("severity")
        severity_counts[severity] = severity_counts.get(severity, 0) + 1
        team = expectations.get("recommended_team")
        if team is not None:
            teams_seen.add(team)

    if severity_counts != EXPECTED_SEVERITY_DISTRIBUTION:
        raise ValueError(
            "DistribuciÃ³n de severidad invÃ¡lida; se esperaba "
            f"{EXPECTED_SEVERITY_DISTRIBUTION}, se obtuvo {severity_counts}."
        )
    if teams_seen != set(EXPECTED_TEAMS):
        raise ValueError(
            "El dataset dorado debe cubrir los cuatro equipos "
            f"{sorted(EXPECTED_TEAMS)}; se observaron {sorted(teams_seen)}."
        )

    return rows


def _project_for_run(
    rows: list[dict[str, Any]], expected_strategy: str
) -> list[dict[str, Any]]:
    """Proyecta las filas doradas al formato de `mlflow.genai.evaluate` por corrida.

    Trabaja sobre `copy.deepcopy` de cada `expectations` para que la inyecciÃ³n de
    `expected_strategy` nunca mute las filas originales ni ninguna estructura
    anidada compartida entre corridas (baseline vs agente trabajan sobre copias
    independientes). Solo se escribe la clave `expected_strategy`: la severidad y
    el equipo esperados se preservan sin cambios. El valor original del dataset
    (`expected_agent_strategy`) se conserva dentro de cada `expectations` para
    trazabilidad.
    """
    dataset: list[dict[str, Any]] = []
    for row in rows:
        inputs = row.get("inputs") or {}
        expectations = copy.deepcopy(row.get("expectations") or {})

        # La estrategia esperada de la corrida sobrescribe la del archivo (en la
        # copia, nunca en el original). `domain_contract_and_strategy` prioriza
        # `expected_strategy` sobre `expected_agent_strategy`.
        expectations["expected_strategy"] = expected_strategy

        dataset.append(
            {
                "inputs": {
                    "incident_id": inputs.get("incident_id"),
                    "title": inputs.get("title"),
                    "raw_text": inputs.get("raw_text"),
                },
                "expectations": expectations,
            }
        )
    return dataset


def load_triage_dataset(expected_strategy: str) -> list[dict[str, Any]]:
    """Carga el dataset dorado y lo proyecta para una corrida concreta.

    Fachada que combina lectura/validaciÃ³n (`_load_golden_rows`) y proyecciÃ³n
    aislada por copia profunda (`_project_for_run`). Nunca modifica el archivo
    dorado en disco ni las filas crudas leÃ­das.
    """
    return _project_for_run(_load_golden_rows(), expected_strategy)


def _result_to_output(result: Any) -> dict[str, Any]:
    """Convierte TriageResult a dict serializable para MLflow (sin tocar src/)."""
    return {
        "incident_id": result.incident_id,
        "severity": result.severity,
        "component": result.component,
        "recommended_team": result.recommended_team,
        "rationale": result.rationale,
        "strategy": result.strategy,
        "duplicate_group_key": result.duplicate_group_key,
        "similar_incident_ids": list(result.similar_incident_ids),
    }


def make_baseline_predict_fn() -> Callable[..., dict[str, Any]]:
    """Crea predict_fn para el baseline determinista `heuristic_baseline`."""
    classifier = RuleBasedTriageClassifier(strategy=BASELINE_STRATEGY)

    def predict_fn(incident_id, raw_text, title=None) -> dict[str, Any]:
        # `title` se acepta por la estructura del dataset y se ignora al clasificar.
        result = classifier.classify(
            incident_id=str(incident_id),
            raw_text=str(raw_text),
        )
        return _result_to_output(result)

    return predict_fn


def make_agent_predict_fn(eval_dsn: str) -> Callable[..., dict[str, Any]]:
    """Crea predict_fn para el agente LangGraph sobre db-eval."""
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    agent = LangGraphTriageAgent(semantic_store=semantic_store)

    def predict_fn(incident_id, raw_text, title=None) -> dict[str, Any]:
        result = agent.classify(
            incident_id=str(incident_id),
            raw_text=str(raw_text),
        )
        return _result_to_output(result)

    return predict_fn


def _build_rationale_quality_scorer() -> Any:
    """Envuelve el juez LLM en un `@scorer` para que MLflow agregue su métrica.

    En MLflow 3.18 los jueces creados con `make_judge` (`InstructionsJudge`)
    registran su veredicto `yes`/`no` como *assessment* por traza, pero NO se
    agregan a una métrica de corrida (`triage_rationale_quality/mean`). Los
    scorers decorados con `@scorer`, en cambio, sí se agregan (yes→1, no→0). Por
    eso se envuelve el juez en un `@scorer` del mismo nombre: así su veredicto
    pasa por la ruta de agregación y aparece el `/mean` en el resumen y en la UI.
    El contrato del juez (`make_judge(...)` en `triage_scorers.py`) no se altera.
    """
    judge = build_triage_rationale_judge()

    @scorer
    def triage_rationale_quality(inputs, outputs, expectations):
        return judge(inputs=inputs, outputs=outputs, expectations=expectations)

    return triage_rationale_quality


def build_scorers(*, skip_judge: bool) -> list[Any]:
    """Construye la lista de scorers; añade el juez salvo `--skip-judge`."""
    scorers: list[Any] = [
        severity_exact_match,
        team_exact_match,
        domain_contract_and_strategy,
    ]
    if not skip_judge:
        scorers.append(_build_rationale_quality_scorer())
    return scorers


def _metric_value(metrics: dict[str, Any], scorer_name: str) -> str:
    """Obtiene una mÃ©trica agregada de forma defensiva segÃºn convenciÃ³n de MLflow."""
    for key in (f"{scorer_name}/mean", f"{scorer_name}/score/mean", scorer_name):
        if key in metrics:
            value = metrics[key]
            return f"{value:.4f}" if isinstance(value, (int, float)) else str(value)
    for key, value in metrics.items():
        if key.startswith(scorer_name) and key.endswith("mean"):
            return f"{value:.4f}" if isinstance(value, (int, float)) else str(value)
    return "n/a"


def _print_run_summary(name: str, run_id: str, metrics: dict[str, Any]) -> None:
    print(f"\n== {name} ==")
    print(f"run_id: {run_id}")
    if not metrics:
        print("metrics: (sin mÃ©tricas reportadas)")
        return
    for key in sorted(metrics):
        value = metrics[key]
        if isinstance(value, float):
            print(f"- {key}: {value:.4f}")
        else:
            print(f"- {key}: {value}")


def _run_evaluation(
    *,
    run_name: str,
    predict_fn: Callable[..., dict[str, Any]],
    data: list[dict[str, Any]],
    scorers: list[Any],
    params: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    with mlflow.start_run(run_name=run_name) as run:
        mlflow.log_params(params)
        result = mlflow.genai.evaluate(
            data=data,
            predict_fn=predict_fn,
            scorers=scorers,
        )
        metrics = dict(result.metrics or {})
        run_id = run.info.run_id
    _print_run_summary(run_name, run_id, metrics)
    return run_id, metrics


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ejecuta la evaluaciÃ³n de triaje de incidentes con MLflow."
    )
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecuta solo scorers deterministas (omite el juez LLM en ambas corridas).",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000")

    # Seguridad: prepara/valida SOLO db-eval (EVAL_DATABASE_URL termina en _eval y
    # no puede coincidir/apuntar a DATABASE_URL). No toca la base operativa.
    prepare_eval_environment()
    eval_dsn = resolve_eval_database_url()

    # Lee y valida el dataset dorado UNA sola vez (sin transformarlo) y luego
    # proyecta copias independientes por corrida: el archivo nunca se modifica.
    golden_rows = _load_golden_rows()
    baseline_dataset = _project_for_run(golden_rows, expected_strategy=BASELINE_STRATEGY)
    agent_dataset = _project_for_run(golden_rows, expected_strategy=AGENT_STRATEGY)

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT_NAME)

    common_params: dict[str, Any] = {
        "dataset_size": len(baseline_dataset),
        "dataset_path": str(DATASET_PATH),
        "eval_db_isolated": True,
        "skip_judge": args.skip_judge,
        "experiment": EXPERIMENT_NAME,
        # Trazabilidad: la clave original del dataset dorado y el hecho de que la
        # estrategia esperada se sobrescribe por corrida sobre copias en memoria.
        "golden_expected_agent_strategy": GOLDEN_EXPECTED_AGENT_STRATEGY,
        "golden_dataset_mutated": False,
    }

    # A) Baseline determinista: scorers deterministas (+ juez opcional).
    baseline_run_id, baseline_metrics = _run_evaluation(
        run_name="triage_rules_baseline",
        predict_fn=make_baseline_predict_fn(),
        data=baseline_dataset,
        scorers=build_scorers(skip_judge=args.skip_judge),
        params={
            **common_params,
            "classifier": "RuleBasedTriageClassifier",
            "strategy": BASELINE_STRATEGY,
            "expected_strategy": BASELINE_STRATEGY,
            "expected_strategy_source": "override (heuristic_baseline)",
            "gemini_judge_model": os.getenv("GEMINI_JUDGE_MODEL", "gemini-3.5-flash-lite"),
        },
    )

    # B) Agente LangGraph sobre db-eval: mismos scorers (+ juez opcional).
    agent_run_id, agent_metrics = _run_evaluation(
        run_name="triage_langgraph_agent",
        predict_fn=make_agent_predict_fn(eval_dsn),
        data=agent_dataset,
        scorers=build_scorers(skip_judge=args.skip_judge),
        params={
            **common_params,
            "classifier": "LangGraphTriageAgent",
            "semantic_store": "PgVectorIncidentSemanticStore",
            "expected_strategy": AGENT_STRATEGY,
            "expected_strategy_source": "golden (expected_agent_strategy)",
            "gemini_model": os.getenv("GEMINI_MODEL", ""),
            "gemini_embedding_model": os.getenv("GEMINI_EMBEDDING_MODEL", ""),
            "gemini_judge_model": os.getenv("GEMINI_JUDGE_MODEL", "gemini-3.5-flash-lite"),
        },
    )

    print("\n== Resumen comparativo ==")
    print(
        "estrategia esperada por corrida: "
        f"baseline={BASELINE_STRATEGY} (override) | "
        f"agente={AGENT_STRATEGY} (golden). "
        "heuristic_fallback => incumplimiento en domain_contract_and_strategy."
    )
    header = (
        f"{'mÃ©trica':<32} {'baseline':>12} {'agente':>12}"
    )
    print(header)
    print("-" * len(header))
    scorer_names = ["severity_exact_match", "team_exact_match", "domain_contract_and_strategy"]
    if not args.skip_judge:
        scorer_names.append("triage_rationale_quality")
    for scorer_name in scorer_names:
        print(
            f"{scorer_name:<32} "
            f"{_metric_value(baseline_metrics, scorer_name):>12} "
            f"{_metric_value(agent_metrics, scorer_name):>12}"
        )
    print(f"\nbaseline run_id={baseline_run_id}")
    print(f"agente   run_id={agent_run_id}")


if __name__ == "__main__":
    main()



