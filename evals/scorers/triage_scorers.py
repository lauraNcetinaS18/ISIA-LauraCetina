"""Scorers deterministas y juez LLM para evaluar el triaje de incidentes.

Los scorers comparan `outputs` del predict_fn contra `expectations` del dataset
dorado. La normalización de estrategias específicas de LangGraph se hace en la
capa de evaluación (runner/predict_fn), no en los detectores de `src/`.
"""

from __future__ import annotations

import os
import re
from typing import Literal

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

SEVERITIES = frozenset({"P0", "P1", "P2", "P3"})
TEAMS = frozenset({"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"})
DUPLICATE_KEY_REGEX = re.compile(r"^[a-z0-9-]+:[a-z0-9-]+$")
MIN_RATIONALE_LENGTH = 20
HEURISTIC_FALLBACK = "heuristic_fallback"


def _expected_strategy(expectations: dict) -> str | None:
    """Devuelve la estrategia esperada para la corrida.

    El runner inyecta `expected_strategy` por corrida; si no está presente, se
    usa `expected_agent_strategy` del dataset dorado.
    """
    expectations = expectations or {}
    return expectations.get("expected_strategy") or expectations.get(
        "expected_agent_strategy"
    )


@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Evalúa la coincidencia exacta de la severidad (`P0`-`P3`)."""
    actual = (outputs or {}).get("severity")
    expected = (expectations or {}).get("severity")
    match = actual == expected

    if match:
        rationale = (
            f"severidad coincide exactamente (actual={actual!r}, esperada={expected!r})."
        )
    else:
        rationale = (
            f"severidad difiere (actual={actual!r}, esperada={expected!r}). "
            "Fallo: la severidad observada no coincide exactamente con la esperada."
        )
    return Feedback(value="yes" if match else "no", rationale=rationale)


@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Evalúa la coincidencia exacta del equipo recomendado."""
    actual = (outputs or {}).get("recommended_team")
    expected = (expectations or {}).get("recommended_team")
    match = actual == expected

    if match:
        rationale = (
            "recommended_team coincide exactamente "
            f"(actual={actual!r}, esperado={expected!r})."
        )
    else:
        rationale = (
            "recommended_team difiere "
            f"(actual={actual!r}, esperado={expected!r}). "
            "Fallo: el equipo recomendado no coincide exactamente con el esperado."
        )
    return Feedback(value="yes" if match else "no", rationale=rationale)


@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Valida el contrato de dominio del resultado de triaje y su estrategia.

    Reglas obligatorias:
    - `severity` pertenece a {P0, P1, P2, P3}.
    - `recommended_team` pertenece a los cuatro equipos del dominio.
    - `strategy` coincide con la estrategia esperada de la corrida.
    - `heuristic_fallback` siempre es un incumplimiento.

    Además, si `outputs` incluye los campos del contrato (`incident_id`,
    `rationale`, `duplicate_group_key`, `similar_incident_ids`), se validan sus
    invariantes. En las corridas reales el predict_fn siempre los incluye.
    """
    outputs = outputs or {}
    expectations = expectations or {}

    severity = outputs.get("severity")
    team = outputs.get("recommended_team")
    strategy = outputs.get("strategy")
    expected_strategy = _expected_strategy(expectations)

    fallos: list[str] = []

    if not isinstance(severity, str) or severity not in SEVERITIES:
        fallos.append(
            f"severity inválida ({severity!r}); debe ser una de {sorted(SEVERITIES)}"
        )
    if not isinstance(team, str) or team not in TEAMS:
        fallos.append(
            f"recommended_team inválido ({team!r}); debe ser uno de {sorted(TEAMS)}"
        )

    if strategy == HEURISTIC_FALLBACK:
        fallos.append(
            "strategy='heuristic_fallback' (degradación): incumplimiento, "
            "aunque el resto del contrato se cumpla"
        )
    elif strategy != expected_strategy:
        fallos.append(
            f"strategy={strategy!r} no coincide con la esperada={expected_strategy!r}"
        )

    if "incident_id" in outputs:
        actual_id = outputs.get("incident_id")
        expected_id = expectations.get("incident_id")
        if expected_id is not None and actual_id != expected_id:
            fallos.append(
                "incident_id no preservado "
                f"(actual={actual_id!r}, esperado={expected_id!r})"
            )

    if "rationale" in outputs:
        rationale = outputs.get("rationale")
        if not isinstance(rationale, str) or len(rationale.strip()) < MIN_RATIONALE_LENGTH:
            fallos.append(
                "rationale ausente o demasiado corto "
                f"(mínimo {MIN_RATIONALE_LENGTH} caracteres)"
            )

    duplicate_key = outputs.get("duplicate_group_key")
    if duplicate_key is not None:
        if not isinstance(duplicate_key, str) or not DUPLICATE_KEY_REGEX.match(
            duplicate_key
        ):
            fallos.append(
                f"duplicate_group_key inválida ({duplicate_key!r}); "
                "forma esperada '<component>:<symptom_category>'"
            )

    if "similar_incident_ids" in outputs:
        similar = outputs.get("similar_incident_ids")
        if not isinstance(similar, (list, tuple)) or len(similar) > 3:
            fallos.append(
                "similar_incident_ids debe ser una lista de hasta 3 elementos "
                f"(actual={similar!r})"
            )

    if fallos:
        return Feedback(
            value="no",
            rationale=(
                "Incumplimiento del contrato de triaje: " + "; ".join(fallos) + "."
            ),
        )

    return Feedback(
        value="yes",
        rationale=(
            f"Contrato de triaje cumplido: severity={severity!r}, "
            f"recommended_team={team!r}, strategy={strategy!r} "
            f"(esperada={expected_strategy!r})."
        ),
    )


def build_triage_rationale_judge(judge_model: str | None = None):
    """Construye un juez LLM (MLflow) para evaluar la calidad del rationale."""
    model_name = judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or "gemini-3.5-flash-lite"
    instructions = (
        "Eres un evaluador de calidad para la justificación (rationale) del triaje de incidentes.\n"
        "Evalúa únicamente con {{ inputs }}, {{ outputs }} y {{ expectations }}.\n\n"
        "Criterios (responde 'yes' SOLO si se cumplen TODOS):\n"
        "1) Fundamentación: outputs['rationale'] debe citar evidencia concreta de {{ inputs }} "
        "(síntomas, alcance, componente e impacto) y, cuando outputs incluya "
        "similar_incident_ids, debe apoyarse en esos incidentes recuperados. "
        "No se aceptan afirmaciones genéricas.\n"
        "2) Sin alucinaciones: no debe inventar causas, componentes, métricas, fechas ni "
        "hechos que no aparezcan en {{ inputs }} o en {{ outputs }}.\n"
        "3) Coherencia de severidad: la rationale debe justificar outputs['severity'] de "
        "forma consistente con el impacto descrito y no contradecir la severidad esperada "
        "en {{ expectations }}.\n"
        "4) Coherencia de equipo: la rationale debe justificar outputs['recommended_team'] "
        "según el componente/dominio afectado y no contradecir el equipo esperado en "
        "{{ expectations }}.\n\n"
        "Si falta información, la rationale es vaga, contradictoria o inventa datos, "
        "responde 'no'."
    )
    return make_judge(
        name="triage_rationale_quality",
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        instructions=instructions,
        generate_rationale_first=True,
    )
