"""Scorers de evaluación para detección de duplicados (MLflow 3)."""

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)

__all__ = [
    "duplicate_decision_exact",
    "short_circuit_strategy",
    "build_dedup_rationale_judge",
]
