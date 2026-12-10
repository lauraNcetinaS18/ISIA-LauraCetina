"""Runner de evaluaciÃ³n de detecciÃ³n de duplicados con MLflow 3.

Ejecuta dos corridas independientes sobre el mismo dataset golden:
- dedup_heuristic_baseline: detector heurÃ­stico (solo decisiÃ³n exacta).
- dedup_langgraph_agent: detector LangGraph (decisiÃ³n + estrategia + judge opcional).

Usa exclusivamente EVAL_DATABASE_URL (db-eval) mediante prepare_eval_environment().
No modifica cÃ³digo de `src/` ni toca la base operativa.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Callable

import mlflow
from mlflow.genai import scorer

from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import prepare_eval_environment, resolve_eval_database_url
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
EXPERIMENT_NAME = "incidentops-dedup-evals"


def load_dedup_dataset() -> list[dict[str, Any]]:
    """Carga el dataset golden y lo adapta a la estructura de mlflow.genai.evaluate."""
    with DATASET_PATH.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise ValueError("dedup_golden.json debe contener una lista JSON.")
    dataset: list[dict[str, Any]] = []
    for row in rows:
        inputs = row.get("inputs") or {}
        expectations = row.get("expectations") or {}
        dataset.append(
            {
                "inputs": {
                    "incident_id": inputs.get("incident_id"),
                    "title": inputs.get("title"),
                    "raw_text": inputs.get("raw_text"),
                    "duplicate_group_key": inputs.get("duplicate_group_key"),
                },
                "expectations": expectations,
            }
        )
    return dataset


def _normalize_group_key(duplicate_group_key: Any) -> str:
    """Normaliza la clave de duplicado para el contrato str del detector (capa eval)."""
    if duplicate_group_key is None:
        return ""
    return str(duplicate_group_key)


def _result_to_output(result: Any, *, normalize_agent_strategy: bool) -> dict[str, Any]:
    """Convierte DuplicateDetectionResult a dict serializable para MLflow."""
    strategy = result.strategy
    if normalize_agent_strategy and strategy == "llm_verified":
        # NormalizaciÃ³n solo en capa de evaluaciÃ³n; no se modifica src/.
        strategy = "langgraph_semantic_agent"
    return {
        "is_duplicate": bool(result.is_duplicate),
        "duplicate_of": list(result.duplicate_of),
        "strategy": strategy,
        "rationale": result.rationale,
        "candidate_ids": list(result.candidate_ids),
    }


def make_heuristic_predict_fn(repository: Any) -> Callable[..., dict[str, Any]]:
    """Crea predict_fn para el baseline heurÃ­stico (estrategia sin normalizar)."""
    detector = HeuristicDuplicateDetector(repository)

    def predict_fn(incident_id, title, raw_text, duplicate_group_key) -> dict[str, Any]:
        result = detector.detect_open_duplicates(
            incident_id=str(incident_id),
            title=str(title),
            raw_text=str(raw_text),
            duplicate_group_key=_normalize_group_key(duplicate_group_key),
        )
        return _result_to_output(result, normalize_agent_strategy=False)

    return predict_fn


def make_langgraph_predict_fn(
    repository: Any, eval_dsn: str
) -> Callable[..., dict[str, Any]]:
    """Crea predict_fn para el agente LangGraph (normaliza llm_verified en eval)."""
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    detector = LangGraphDuplicateDetector(
        semantic_store=semantic_store,
        repository=repository,
    )

    def predict_fn(incident_id, title, raw_text, duplicate_group_key) -> dict[str, Any]:
        result = detector.detect_open_duplicates(
            incident_id=str(incident_id),
            title=str(title),
            raw_text=str(raw_text),
            duplicate_group_key=_normalize_group_key(duplicate_group_key),
        )
        return _result_to_output(result, normalize_agent_strategy=True)

    return predict_fn


def _metric_value(metrics: dict[str, Any], scorer_name: str) -> str:
    """Obtiene una mÃ©trica agregada de forma defensiva segÃºn convenciÃ³n de MLflow."""
    for key in (f"{scorer_name}/mean", f"{scorer_name}/score/mean", scorer_name):
        if key in metrics:
            return f"{metrics[key]:.4f}" if isinstance(metrics[key], (int, float)) else str(metrics[key])
    # BÃºsqueda defensiva por prefijo.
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
    parser = argparse.ArgumentParser(description="Ejecuta evaluaciÃ³n de deduplicaciÃ³n con MLflow.")
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecuta solo scorers deterministas (omite juez LLM).",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI")
    if not tracking_uri:
        raise SystemExit("ERROR: MLFLOW_TRACKING_URI es obligatoria.")

    # Seguridad: prepara/valida SOLO db-eval (EVAL_DATABASE_URL termina en _eval
    # y no puede coincidir/apuntar a DATABASE_URL). No toca la base operativa.
    prepare_eval_environment()
    eval_dsn = resolve_eval_database_url()
    repository = create_repository(eval_dsn)
    dataset = load_dedup_dataset()

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT_NAME)

    common_params: dict[str, Any] = {
        "dataset_size": len(dataset),
        "dataset_path": str(DATASET_PATH),
        "eval_db_isolated": True,
        "skip_judge": args.skip_judge,
    }

    # 1) Baseline heurÃ­stico: solo decisiÃ³n exacta (sin scorer de estrategia).
    heuristic_predict_fn = make_heuristic_predict_fn(repository)
    baseline_run_id, baseline_metrics = _run_evaluation(
        run_name="dedup_heuristic_baseline",
        predict_fn=heuristic_predict_fn,
        data=dataset,
        scorers=[duplicate_decision_exact],
        params={
            **common_params,
            "detector": "HeuristicDuplicateDetector",
            "strategy_normalization": "none",
        },
    )

    # 2) Agente LangGraph: decisión exacta + estrategia (+ juez opcional).
    langgraph_predict_fn = make_langgraph_predict_fn(repository, eval_dsn)
    langgraph_scorers: list[Any] = [duplicate_decision_exact, short_circuit_strategy]
    if not args.skip_judge:
        # Se envuelve el juez `make_judge` en un `@scorer` del mismo nombre para que
        # MLflow 3.18 agregue su veredicto yes/no a `dedup_rationale_groundedness/mean`
        # (los jueces `make_judge` no se agregan solos; los `@scorer`, sí).
        _judge = build_dedup_rationale_judge()

        @scorer
        def dedup_rationale_groundedness(inputs, outputs, expectations):
            return _judge(inputs=inputs, outputs=outputs, expectations=expectations)

        langgraph_scorers.append(dedup_rationale_groundedness)
    agent_run_id, agent_metrics = _run_evaluation(
        run_name="dedup_langgraph_agent",
        predict_fn=langgraph_predict_fn,
        data=dataset,
        scorers=langgraph_scorers,
        params={
            **common_params,
            "detector": "LangGraphDuplicateDetector",
            "strategy_normalization": "llm_verified->langgraph_semantic_agent",
            "gemini_model": os.getenv("GEMINI_MODEL", ""),
            "gemini_embedding_model": os.getenv("GEMINI_EMBEDDING_MODEL", ""),
            "gemini_judge_model": os.getenv("GEMINI_JUDGE_MODEL", "gemini-3.5-flash-lite"),
            "min_similarity": 0.50,
            "candidate_limit": 5,
        },
    )

    print("\n== Resumen comparativo ==")
    print(
        f"baseline (heuristic)  decision_exact={_metric_value(baseline_metrics, 'duplicate_decision_exact')}"
        f" | run_id={baseline_run_id}"
    )
    print(
        f"agent (langgraph)     decision_exact={_metric_value(agent_metrics, 'duplicate_decision_exact')}"
        f" short_circuit_strategy={_metric_value(agent_metrics, 'short_circuit_strategy')}"
        f" rationale_judge={_metric_value(agent_metrics, 'dedup_rationale_groundedness')}"
        f" | run_id={agent_run_id}"
    )


if __name__ == "__main__":
    main()



