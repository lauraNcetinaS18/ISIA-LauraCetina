"""Scorers deterministas y juez LLM para evaluar detección de duplicados.

Los scorers comparan `outputs` del predict_fn contra `expectations` del dataset
golden. La normalización de estrategias específicas de LangGraph se hace en la
capa de evaluación (runner/predict_fn), no en los detectores de `src/`.
"""

from __future__ import annotations

import os
from typing import Literal

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """Evalúa coincidencia exacta de la decisión de duplicidad.

    Devuelve "yes" solo cuando `is_duplicate` y `duplicate_of` (como conjunto)
    coinciden exactamente con lo esperado.
    """
    actual_dup = bool((outputs or {}).get("is_duplicate"))
    expected_dup = bool((expectations or {}).get("is_duplicate"))
    actual_of = set((outputs or {}).get("duplicate_of") or [])
    expected_of = set((expectations or {}).get("duplicate_of") or [])

    dup_ok = actual_dup == expected_dup
    of_ok = actual_of == expected_of
    match = dup_ok and of_ok

    rationale = (
        f"is_duplicate {'ok' if dup_ok else 'mismatch'} "
        f"(actual={actual_dup}, expected={expected_dup}); "
        f"duplicate_of {'ok' if of_ok else 'mismatch'} "
        f"(actual={sorted(actual_of)}, expected={sorted(expected_of)})"
    )
    if match:
        rationale += ". Decisión de duplicidad coincide exactamente."
    else:
        fallos: list[str] = []
        if not dup_ok:
            fallos.append("is_duplicate difiere")
        if not of_ok:
            fallos.append("duplicate_of difiere")
        rationale += ". Fallo: " + ", ".join(fallos) + "."

    return Feedback(value="yes" if match else "no", rationale=rationale)


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Evalúa la estrategia del detector agéntico frente a la esperada.

    Reglas:
    - `heuristic_fallback` => "no" (degradación).
    - esperado `semantic_short_circuit` => exige `semantic_short_circuit`.
    - demás casos (esperado `langgraph_semantic_agent`) => exige
      `langgraph_semantic_agent` (normalizado en la capa de evaluación).
    """
    strategy = (outputs or {}).get("strategy")
    expected = (expectations or {}).get("expected_agent_strategy")

    if strategy == "heuristic_fallback":
        return Feedback(
            value="no",
            rationale=(
                f"Estrategia actual='{strategy}', esperada='{expected}'. "
                "Fallo: se activó el fallback heurístico (degradación); no cumple la estrategia esperada."
            ),
        )

    if expected == "semantic_short_circuit":
        ok = strategy == "semantic_short_circuit"
        if ok:
            detalle = "Ok: el agente cortocircuitó sin LLM al no haber candidatos semánticos cercanos."
        else:
            detalle = "Fallo: se esperaba cortocircuito semántico, pero el agente tomó otro camino."
        return Feedback(
            value="yes" if ok else "no",
            rationale=f"Estrategia actual='{strategy}', esperada='{expected}'. {detalle}",
        )

    ok = strategy == "langgraph_semantic_agent"
    if ok:
        detalle = (
            "Ok: el agente usó el camino semántico con verificación LLM "
            "(normalizado a langgraph_semantic_agent en la capa de evaluación)."
        )
    else:
        detalle = (
            "Fallo: se esperaba el camino agéntico con verificación LLM "
            "(langgraph_semantic_agent), pero la estrategia observada no coincide."
        )
    return Feedback(
        value="yes" if ok else "no",
        rationale=f"Estrategia actual='{strategy}', esperada='{expected}'. {detalle}",
    )


def build_dedup_rationale_judge(judge_model: str | None = None):
    """Construye un juez LLM (MLflow) para evaluar groundedness del rationale."""
    model_name = judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or "gemini-3.5-flash-lite"
    instructions = (
        "Eres un evaluador de groundedness para la justificación (rationale) de detección de duplicados de incidentes.\n"
        "Debes evaluar únicamente usando {{ inputs }}, {{ outputs }} y {{ expectations }}.\n\n"
        "Criterios (responde 'yes' SOLO si se cumplen TODOS):\n"
        "1) Coherencia con la decisión: outputs['rationale'] debe ser coherente con outputs['is_duplicate'] "
        "y outputs['duplicate_of'] (y compatible con {{ expectations }}).\n"
        "2) Evidencia real: la rationale debe citar síntomas/señales reales presentes en {{ inputs }} "
        "(y/o en la decisión reportada), no afirmaciones genéricas.\n"
        "3) Sin invención: no debe inventar causas, componentes ni hechos no sustentados por {{ inputs }}/{{ outputs }}.\n"
        "4) Discriminación causal: debe distinguir falso positivo de duplicado real. "
        "Si no es duplicado, debe explicar la diferencia de causa raíz/síntoma frente a candidatos. "
        "Si es duplicado, debe explicar la causa raíz/síntoma compartido.\n\n"
        "Si falta información o alguno de los criterios no se cumple, responde 'no'."
    )
    return make_judge(
        name="dedup_rationale_groundedness",
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        instructions=instructions,
        generate_rationale_first=True,
    )
