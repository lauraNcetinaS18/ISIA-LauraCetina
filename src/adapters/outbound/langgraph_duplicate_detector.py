"""Detectores de duplicados: heurístico determinista y agente LangGraph.

`HeuristicDuplicateDetector` encapsula la búsqueda clásica por `duplicate_group_key`
(fallback determinista de la Semana 2). `LangGraphDuplicateDetector` construye un
`StateGraph` que recupera candidatos semánticos, cortocircuita cuando no hay ninguno,
verifica con un LLM los casos ambiguos y cae al heurístico ante fallos o ausencia de
`GEMINI_API_KEY`. Toda la dependencia de LangGraph/LangChain vive en este adaptador.
"""

import os
import sys
from collections.abc import Callable, Sequence
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from src.application.ports import (
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
)
from src.domain.models import DuplicateDetectionResult, SimilarIncidentMatch

# Estrategias registradas en DuplicateDetectionResult.strategy
STRATEGY_HEURISTIC = "heuristic"
STRATEGY_FALLBACK = "heuristic_fallback"
STRATEGY_SHORT_CIRCUIT = "semantic_short_circuit"
STRATEGY_LLM = "llm_verified"


class HeuristicDuplicateDetector:
    """Detector determinista por igualdad exacta de `duplicate_group_key`."""

    def __init__(self, repository: IncidentRepositoryPort) -> None:
        self._repository = repository

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Busca duplicados abiertos con la misma clave, excluyendo el propio ID."""
        duplicados = sorted(
            {
                otro.incident_id
                for otro in self._repository.find_open_duplicates(duplicate_group_key)
                if otro.incident_id != incident_id
            }
        )
        return DuplicateDetectionResult(
            is_duplicate=bool(duplicados),
            duplicate_of=duplicados,
            strategy=STRATEGY_HEURISTIC,
            rationale=(
                "Coincidencia exacta de duplicate_group_key"
                if duplicados
                else "Sin incidentes abiertos con la misma clave de duplicado"
            ),
            candidate_ids=duplicados,
        )


class _VerificationDecision(TypedDict):
    """Forma de la salida estructurada esperada del LLM verificador."""

    duplicate_ids: list[str]
    rationale: str


class _AgentState(TypedDict, total=False):
    incident_id: str
    title: str
    raw_text: str
    duplicate_group_key: str
    candidates: list[SimilarIncidentMatch]
    error: bool
    result: DuplicateDetectionResult


# Un fabricante de LLM devuelve algo con `.invoke(prompt) -> _VerificationDecision`.
LLMInvoker = Any
LLMFactory = Callable[[], LLMInvoker]


def _default_llm_factory() -> LLMInvoker:
    """Construye el LLM Gemini con salida estructurada (solo si hay clave)."""
    from langchain_google_genai import ChatGoogleGenerativeAI
    from pydantic import BaseModel, Field

    class VerificationSchema(BaseModel):
        duplicate_ids: list[str] = Field(
            default_factory=list,
            description="IDs de los candidatos que comparten causa raíz real.",
        )
        rationale: str = Field(
            default="", description="Explicación breve de la decisión."
        )

    modelo = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    llm = ChatGoogleGenerativeAI(
        model=modelo,
        google_api_key=os.environ.get("GEMINI_API_KEY"),
        temperature=0,
    )
    return llm.with_structured_output(VerificationSchema)


class LangGraphDuplicateDetector:
    """Agente de duplicados sobre un `StateGraph` con verificación LLM y fallback."""

    def __init__(
        self,
        semantic_store: IncidentSemanticSearchPort,
        repository: IncidentRepositoryPort,
        llm_factory: LLMFactory | None = None,
        min_similarity: float = 0.50,
        candidate_limit: int = 5,
    ) -> None:
        self._semantic_store = semantic_store
        self._fallback = HeuristicDuplicateDetector(repository)
        self._llm_factory = llm_factory
        self._min_similarity = min_similarity
        self._candidate_limit = candidate_limit
        self._graph = self._build_graph()

    # --- Construcción del grafo -------------------------------------------------

    def _build_graph(self) -> Any:
        grafo = StateGraph(_AgentState)
        grafo.add_node("retrieve_candidates", self._retrieve_candidates)
        grafo.add_node("short_circuit", self._short_circuit)
        grafo.add_node("verify_duplicates", self._verify_duplicates)
        grafo.add_node("fallback_heuristic", self._fallback_heuristic)
        grafo.set_entry_point("retrieve_candidates")
        grafo.add_conditional_edges(
            "retrieve_candidates",
            self._route_after_retrieval,
            {
                "fallback": "fallback_heuristic",
                "verify": "verify_duplicates",
                "short_circuit": "short_circuit",
            },
        )
        grafo.add_edge("short_circuit", END)
        grafo.add_edge("verify_duplicates", END)
        grafo.add_edge("fallback_heuristic", END)
        return grafo.compile()

    # --- Nodos ------------------------------------------------------------------

    def _retrieve_candidates(self, state: _AgentState) -> _AgentState:
        """Recupera candidatos abiertos similares desde el store semántico."""
        try:
            candidatos = self._semantic_store.search_similar(
                query_text=f"{state['title']}\n{state['raw_text']}",
                limit=self._candidate_limit,
                only_open=True,
                exclude_incident_id=state["incident_id"],
                min_similarity=self._min_similarity,
            )
            return {"candidates": candidatos, "error": False}
        except Exception as exc:  # noqa: BLE001
            print(
                f"[LangGraphDuplicateDetector] Error recuperando candidatos: {exc}",
                file=sys.stderr,
            )
            return {"candidates": [], "error": True}

    def _route_after_retrieval(self, state: _AgentState) -> str:
        """Enruta según la recuperación; solo devuelve el nombre de la rama.

        error -> fallback; sin candidatos -> short_circuit; con candidatos -> verify.
        No muta el estado: los routers de LangGraph no persisten cambios.
        """
        if state.get("error"):
            return "fallback"
        if not state.get("candidates"):
            return "short_circuit"
        return "verify"

    def _short_circuit(self, state: _AgentState) -> _AgentState:
        """Cierra sin llamar al LLM cuando no hay candidatos semánticos cercanos."""
        return {
            "result": DuplicateDetectionResult(
                is_duplicate=False,
                duplicate_of=[],
                strategy=STRATEGY_SHORT_CIRCUIT,
                rationale="Sin candidatos semánticos cercanos; no se consulta al LLM.",
                candidate_ids=[],
            )
        }

    def _verify_duplicates(self, state: _AgentState) -> _AgentState:
        """Verifica con el LLM qué candidatos son duplicados reales."""
        candidatos: Sequence[SimilarIncidentMatch] = state["candidates"]
        candidate_ids = [c.incident_id for c in candidatos]

        if not self._tiene_llm():
            return {"result": self._fallback_result(state)}

        try:
            llm = self._llm_factory() if self._llm_factory else _default_llm_factory()
            decision = llm.invoke(self._construir_prompt(state, candidatos))
            ids_validos = set(candidate_ids)
            duplicados = sorted(
                {did for did in _extraer_ids(decision) if did in ids_validos}
            )
            rationale = _extraer_rationale(decision) or (
                "El verificador LLM evaluó los candidatos semánticos."
            )
            return {
                "result": DuplicateDetectionResult(
                    is_duplicate=bool(duplicados),
                    duplicate_of=duplicados,
                    strategy=STRATEGY_LLM,
                    rationale=rationale,
                    candidate_ids=candidate_ids,
                )
            }
        except Exception as exc:  # noqa: BLE001
            print(
                f"[LangGraphDuplicateDetector] LLM no disponible, fallback: {exc}",
                file=sys.stderr,
            )
            return {"result": self._fallback_result(state)}

    def _fallback_heuristic(self, state: _AgentState) -> _AgentState:
        """Ejecuta la heurística determinista y marca la estrategia de fallback."""
        return {"result": self._fallback_result(state)}

    # --- Auxiliares -------------------------------------------------------------

    def _fallback_result(self, state: _AgentState) -> DuplicateDetectionResult:
        base = self._fallback.detect_open_duplicates(
            incident_id=state["incident_id"],
            title=state["title"],
            raw_text=state["raw_text"],
            duplicate_group_key=state["duplicate_group_key"],
        )
        return DuplicateDetectionResult(
            is_duplicate=base.is_duplicate,
            duplicate_of=base.duplicate_of,
            strategy=STRATEGY_FALLBACK,
            rationale=base.rationale,
            candidate_ids=[c.incident_id for c in state.get("candidates", [])]
            or base.candidate_ids,
        )

    def _tiene_llm(self) -> bool:
        if self._llm_factory is not None:
            return True
        return bool(os.environ.get("GEMINI_API_KEY"))

    @staticmethod
    def _construir_prompt(
        state: _AgentState, candidatos: Sequence[SimilarIncidentMatch]
    ) -> str:
        lineas = [
            "Eres un SRE que decide si un incidente nuevo es duplicado de otros abiertos.",
            "Dos incidentes son duplicados solo si comparten la MISMA causa raíz,",
            "no por pertenecer al mismo componente ni por parecerse superficialmente.",
            "",
            "INCIDENTE NUEVO:",
            f"- id: {state['incident_id']}",
            f"- título: {state['title']}",
            f"- texto: {state['raw_text']}",
            "",
            "CANDIDATOS ABIERTOS:",
        ]
        for c in candidatos:
            lineas.append(
                f"- id={c.incident_id} | comp={c.component} | sim={c.similarity_score:.3f}"
                f" | {c.title}: {c.snippet}"
            )
        lineas.append("")
        lineas.append(
            "Devuelve duplicate_ids con los IDs que comparten causa raíz y un rationale."
        )
        return "\n".join(lineas)

    # --- Puerto -----------------------------------------------------------------

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Ejecuta el grafo de estados y devuelve el resultado de duplicados."""
        estado_final = self._graph.invoke(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "duplicate_group_key": duplicate_group_key,
            }
        )
        return estado_final["result"]


def _extraer_ids(decision: Any) -> list[str]:
    """Extrae duplicate_ids de una salida LLM (Pydantic, dict o atributo)."""
    if isinstance(decision, dict):
        return list(decision.get("duplicate_ids", []))
    return list(getattr(decision, "duplicate_ids", []) or [])


def _extraer_rationale(decision: Any) -> str:
    if isinstance(decision, dict):
        return str(decision.get("rationale", ""))
    return str(getattr(decision, "rationale", "") or "")
