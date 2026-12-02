"""Clasificadores de triaje: baseline determinista y agente LangGraph con fallback.

`RuleBasedTriageClassifier` envuelve la función pura del dominio
`classify_incident_report` y es el respaldo determinista garantizado por ADR-005.
`LangGraphTriageAgent` construye un `StateGraph` que recupera incidentes históricos
similares como contexto, razona la clasificación con Gemini y cae automáticamente al
baseline ante error, timeout, ausencia de `GEMINI_API_KEY` o un resultado fuera de los
literales válidos. Toda la dependencia de LangGraph/LangChain vive en este adaptador.
"""

import os
import sys
from typing import Any, TypedDict, get_args

from langgraph.graph import END, StateGraph

from src.application.ports import IncidentSemanticSearchPort
from src.domain.models import SeverityLevel, TeamName, TriageResult
from src.domain.triage_rules import classify_incident_report

STRATEGY_HEURISTIC = "heuristic"
STRATEGY_AGENT = "langgraph_agent"
STRATEGY_FALLBACK = "heuristic_fallback"

_VALID_SEVERITIES = frozenset(get_args(SeverityLevel))
_VALID_TEAMS = frozenset(get_args(TeamName))
_MAX_SIMILAR = 3
_MIN_SIMILARITY = 0.45


class RuleBasedTriageClassifier:
    """Clasificador determinista; adapta `classify_incident_report` al puerto."""

    def __init__(self, strategy: str = STRATEGY_HEURISTIC) -> None:
        self._strategy = strategy

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica con las reglas del dominio y marca la estrategia correspondiente."""
        base = classify_incident_report(incident_id, raw_text)
        return TriageResult(
            incident_id=base.incident_id,
            severity=base.severity,
            component=base.component,
            rationale=base.rationale,
            recommended_team=base.recommended_team,
            duplicate_group_key=base.duplicate_group_key,
            consistency_ratio=base.consistency_ratio,
            strategy=self._strategy,
            similar_incident_ids=(),
        )


class _TriageState(TypedDict, total=False):
    incident_id: str
    raw_text: str
    similar_ids: list[str]
    similar_context: str
    result: TriageResult


# Un fabricante de LLM devuelve algo con `.invoke(prompt) -> objeto estructurado`.
LLMInvoker = Any


def _default_llm_factory() -> LLMInvoker:
    """Construye el LLM Gemini con salida estructurada (solo si hay clave)."""
    from langchain_google_genai import ChatGoogleGenerativeAI
    from pydantic import BaseModel, Field

    class TriageDecision(BaseModel):
        severity: str = Field(description="Una de P0, P1, P2, P3.")
        component: str = Field(description="Componente afectado, p.ej. payments-gateway.")
        recommended_team: str = Field(
            description="Uno de Backend-Core, Platform-SRE, Data-DBA, Security-IAM."
        )
        rationale: str = Field(default="", description="Justificación breve.")

    modelo = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    llm = ChatGoogleGenerativeAI(
        model=modelo,
        google_api_key=os.environ.get("GEMINI_API_KEY"),
        temperature=0,
    )
    return llm.with_structured_output(TriageDecision)


class LangGraphTriageAgent:
    """Agente de triaje sobre un `StateGraph` con recuperación semántica y fallback."""

    def __init__(
        self,
        semantic_store: IncidentSemanticSearchPort | None = None,
        llm_factory: Any | None = None,
    ) -> None:
        self._semantic_store = semantic_store
        self._llm_factory = llm_factory
        self._fallback = RuleBasedTriageClassifier(strategy=STRATEGY_FALLBACK)
        self._graph = self._build_graph()

    # --- Construcción del grafo -------------------------------------------------

    def _build_graph(self) -> Any:
        grafo = StateGraph(_TriageState)
        grafo.add_node("retrieve_similar_incidents", self._retrieve_similar)
        grafo.add_node("reason_triage", self._reason_triage)
        grafo.add_node("fallback_rule_based", self._fallback_rule_based)
        grafo.set_entry_point("retrieve_similar_incidents")
        grafo.add_conditional_edges(
            "retrieve_similar_incidents",
            self._route_after_retrieval,
            {"reason": "reason_triage", "fallback": "fallback_rule_based"},
        )
        grafo.add_edge("reason_triage", END)
        grafo.add_edge("fallback_rule_based", END)
        return grafo.compile()

    # --- Nodos ------------------------------------------------------------------

    def _retrieve_similar(self, state: _TriageState) -> _TriageState:
        """Recupera hasta 3 incidentes similares del historial como contexto.

        No aborta si el store está vacío o falla: el agente clasifica igual.
        """
        if self._semantic_store is None:
            return {"similar_ids": [], "similar_context": ""}
        try:
            matches = self._semantic_store.search_similar(
                query_text=state["raw_text"],
                limit=_MAX_SIMILAR,
                only_open=False,
                exclude_incident_id=state.get("incident_id"),
                min_similarity=_MIN_SIMILARITY,
            )
        except Exception as exc:  # noqa: BLE001
            print(
                f"[LangGraphTriageAgent] recuperación semántica no disponible: {exc}",
                file=sys.stderr,
            )
            return {"similar_ids": [], "similar_context": ""}

        ids = [m.incident_id for m in matches][:_MAX_SIMILAR]
        contexto = "\n".join(
            f"- {m.incident_id} [{m.component}] {m.title}: {m.snippet}" for m in matches
        )
        return {"similar_ids": ids, "similar_context": contexto}

    def _route_after_retrieval(self, state: _TriageState) -> str:
        """Enruta a razonamiento LLM si hay credenciales/fábrica; si no, a fallback."""
        if self._tiene_llm():
            return "reason"
        return "fallback"

    def _reason_triage(self, state: _TriageState) -> _TriageState:
        """Clasifica con el LLM; valida literales y cae a fallback si algo no cuadra."""
        try:
            llm = self._llm_factory() if self._llm_factory else _default_llm_factory()
            decision = llm.invoke(self._construir_prompt(state))
            severity = str(_get(decision, "severity")).strip().upper()
            component = str(_get(decision, "component")).strip()
            team = str(_get(decision, "recommended_team")).strip()
            rationale = str(_get(decision, "rationale") or "").strip()

            if severity not in _VALID_SEVERITIES or team not in _VALID_TEAMS:
                print(
                    "[LangGraphTriageAgent] resultado LLM fuera de literales válidos; "
                    f"fallback (sev={severity!r}, team={team!r})",
                    file=sys.stderr,
                )
                return {"result": self._fallback_result(state)}

            # La clave de duplicados y el componente canónico los deriva el dominio
            # (baseline) para mantener coherencia; el agente aporta severidad/equipo.
            base = classify_incident_report(state["incident_id"], state["raw_text"])
            comp_final = component or base.component
            clave = base.duplicate_group_key
            return {
                "result": TriageResult(
                    incident_id=state["incident_id"],
                    severity=severity,  # type: ignore[arg-type]
                    component=comp_final,
                    rationale=rationale or base.rationale,
                    recommended_team=team,  # type: ignore[arg-type]
                    duplicate_group_key=clave,
                    strategy=STRATEGY_AGENT,
                    similar_incident_ids=tuple(state.get("similar_ids", [])),
                )
            }
        except Exception as exc:  # noqa: BLE001
            print(
                f"[LangGraphTriageAgent] LLM no disponible, fallback determinista: {exc}",
                file=sys.stderr,
            )
            return {"result": self._fallback_result(state)}

    def _fallback_rule_based(self, state: _TriageState) -> _TriageState:
        """Nodo de respaldo determinista."""
        return {"result": self._fallback_result(state)}

    # --- Auxiliares -------------------------------------------------------------

    def _fallback_result(self, state: _TriageState) -> TriageResult:
        base = self._fallback.classify(state["incident_id"], state["raw_text"])
        return TriageResult(
            incident_id=base.incident_id,
            severity=base.severity,
            component=base.component,
            rationale=base.rationale,
            recommended_team=base.recommended_team,
            duplicate_group_key=base.duplicate_group_key,
            consistency_ratio=base.consistency_ratio,
            strategy=STRATEGY_FALLBACK,
            similar_incident_ids=tuple(state.get("similar_ids", [])),
        )

    def _tiene_llm(self) -> bool:
        if self._llm_factory is not None:
            return True
        return bool(os.environ.get("GEMINI_API_KEY"))

    @staticmethod
    def _construir_prompt(state: _TriageState) -> str:
        lineas = [
            "Eres un SRE que clasifica incidentes de IncidentOps por IMPACTO REAL,",
            "no por palabras sueltas como 'hoy' o 'urgente'.",
            "Severidad: P0 caída/indisponibilidad global de un servicio crítico;",
            "P1 degradación grave o riesgo de seguridad amplio (p. ej. fuga de datos",
            "entre organizaciones); P2 degradación perceptible pero funcional;",
            "P3 individual, cosmético o preventivo.",
            "Equipos válidos: Backend-Core, Platform-SRE, Data-DBA, Security-IAM.",
            "",
            f"REPORTE ({state['incident_id']}): {state['raw_text']}",
        ]
        contexto = state.get("similar_context")
        if contexto:
            lineas += ["", "INCIDENTES HISTÓRICOS SIMILARES (referencia):", contexto]
        lineas += ["", "Devuelve severity, component, recommended_team y rationale."]
        return "\n".join(lineas)

    # --- Puerto -----------------------------------------------------------------

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Ejecuta el grafo de triaje y devuelve el resultado clasificado."""
        estado_final = self._graph.invoke(
            {"incident_id": incident_id, "raw_text": raw_text}
        )
        return estado_final["result"]


def _get(obj: Any, campo: str) -> Any:
    """Lee un campo de una salida LLM (Pydantic, dict o atributo)."""
    if isinstance(obj, dict):
        return obj.get(campo)
    return getattr(obj, campo, None)
