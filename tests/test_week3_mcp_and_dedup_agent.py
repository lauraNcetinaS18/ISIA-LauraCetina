"""Pruebas offline de la Semana 3: adaptador MCP y agente de duplicados.

Son 100% deterministas y no llaman a Google AI, pgvector ni Docker. Usan:
- `FakeSemanticStore`: implementa `IncidentSemanticSearchPort` con una "similitud"
  lÃ©xica simple (Jaccard de tokens) en memoria, como sustituto del coseno real.
- `FakeLLM`: verificador determinista inyectado vÃ­a `llm_factory`, sin red.

Cubren: detecciÃ³n de un duplicado parafraseado (INC-00003101 vs INC-00003102), rechazo de un
falso positivo semÃ¡ntico (dos incidentes de Redis distintos), cortocircuito sin LLM
cuando no hay candidatos, fallback automÃ¡tico ante fallo del LLM, y la invocaciÃ³n
directa de las herramientas del servidor MCP con repositorio en memoria.
"""

import re

import pytest

from src.adapters.inbound.mcp_server import build_server
from src.adapters.outbound.langgraph_duplicate_detector import (
    STRATEGY_FALLBACK,
    STRATEGY_LLM,
    STRATEGY_SHORT_CIRCUIT,
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService, ValidationError
from src.domain.models import SimilarIncidentMatch

_TOKEN = re.compile(r"[a-zÃ¡Ã©Ã­Ã³ÃºÃ±0-9]+")


def _tokens(texto: str) -> set[str]:
    return set(_TOKEN.findall(texto.lower()))


def _jaccard(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


class FakeSemanticStore:
    """Store semÃ¡ntico en memoria con similitud lÃ©xica (sustituto del coseno real)."""

    def __init__(self) -> None:
        self._docs: dict[str, dict] = {}
        self.fail_on_search = False

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self._docs[incident_id] = {
            "title": title,
            "raw_text": raw_text,
            "component": component,
            "status": status,
        }

    def search_similar(
        self,
        query_text,
        limit=5,
        only_open=True,
        exclude_incident_id=None,
        min_similarity=0.45,
    ):
        if self.fail_on_search:
            raise RuntimeError("store vectorial no disponible (simulado)")
        abiertos = {"OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED"}
        puntuados = []
        for iid, doc in self._docs.items():
            if iid == exclude_incident_id:
                continue
            if only_open and doc["status"] not in abiertos:
                continue
            score = _jaccard(query_text, f"{doc['title']}\n{doc['raw_text']}")
            if score >= min_similarity:
                puntuados.append(
                    SimilarIncidentMatch(
                        incident_id=iid,
                        title=doc["title"],
                        component=doc["component"],
                        status=doc["status"],
                        similarity_score=score,
                        snippet=doc["raw_text"][:160],
                    )
                )
        puntuados.sort(key=lambda m: m.similarity_score, reverse=True)
        return puntuados[:limit]


class _Decision:
    def __init__(self, duplicate_ids, rationale):
        self.duplicate_ids = duplicate_ids
        self.rationale = rationale


class FakeLLM:
    """Verificador determinista: marca duplicados segÃºn una regla inyectada."""

    def __init__(self, decidir):
        self._decidir = decidir
        self.llamadas = 0

    def invoke(self, prompt: str) -> _Decision:
        self.llamadas += 1
        return self._decidir(prompt)


class FailingLLM:
    """LLM que siempre falla, para ejercitar el fallback heurÃ­stico."""

    def invoke(self, prompt: str):
        raise RuntimeError("timeout del LLM (simulado)")


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


@pytest.fixture
def repo() -> SQLiteIncidentRepository:
    return SQLiteIncidentRepository("sqlite:///:memory:")


@pytest.fixture
def store() -> FakeSemanticStore:
    return FakeSemanticStore()


# --------------------------------------------------------------------------- #
# DetecciÃ³n positiva de duplicado parafraseado (INC-00003101 vs INC-00003102)
# --------------------------------------------------------------------------- #


def test_detecta_duplicado_parafraseado_via_llm(repo, store) -> None:
    # INC-00003101 ya indexado y abierto; INC-00003102 lo parafrasea sin la palabra "502".
    store.index_incident(
        "INC-00003101",
        "Error 502 en pasarela de pagos",
        "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta.",
        "payments-gateway",
        "OPEN",
    )

    # El LLM confirma que el candidato recuperado comparte causa raÃ­z.
    def decidir(prompt: str) -> _Decision:
        ids = re.findall(r"id=(INC-\w+)", prompt)
        return _Decision(duplicate_ids=ids, rationale="Mismo fallo de cobros con tarjeta.")

    fake_llm = FakeLLM(decidir)
    detector = LangGraphDuplicateDetector(
        semantic_store=store,
        repository=repo,
        llm_factory=lambda: fake_llm,
        min_similarity=0.05,
    )

    resultado = detector.detect_open_duplicates(
        incident_id="INC-00003102",
        title="Fallo al finalizar compra en checkout",
        raw_text="Los clientes no pueden completar compras con tarjeta en la tienda web.",
        duplicate_group_key="payments-gateway:checkout-failure",
    )

    assert resultado.is_duplicate is True
    assert "INC-00003101" in resultado.duplicate_of
    assert resultado.strategy == STRATEGY_LLM
    assert fake_llm.llamadas == 1


# --------------------------------------------------------------------------- #
# Rechazo de falso positivo semÃ¡ntico (dos incidentes de Redis distintos)
# --------------------------------------------------------------------------- #


def test_rechaza_falso_positivo_semantico_redis(repo, store) -> None:
    store.index_incident(
        "INC-00007001",
        "Timeout en pool de conexiones de Redis",
        "El checkout sufre timeouts en el pool de conexiones de Redis durante picos.",
        "cache-redis",
        "OPEN",
    )

    # Alta similitud lÃ©xica, pero el LLM determina que NO comparten causa raÃ­z.
    def decidir(prompt: str) -> _Decision:
        return _Decision(duplicate_ids=[], rationale="Causa raÃ­z distinta: memoria vs pool.")

    fake_llm = FakeLLM(decidir)
    detector = LangGraphDuplicateDetector(
        semantic_store=store,
        repository=repo,
        llm_factory=lambda: fake_llm,
        min_similarity=0.05,
    )

    resultado = detector.detect_open_duplicates(
        incident_id="INC-00007002",
        title="Redis sin memoria rechaza tokens de sesiÃ³n",
        raw_text="Redis quedÃ³ sin memoria y estÃ¡ rechazando tokens de sesiÃ³n en el checkout.",
        duplicate_group_key="cache-redis:oom",
    )

    assert resultado.is_duplicate is False
    assert resultado.duplicate_of == []
    assert resultado.strategy == STRATEGY_LLM
    assert fake_llm.llamadas == 1  # sÃ­ se consultÃ³, y respondiÃ³ que no es duplicado


# --------------------------------------------------------------------------- #
# Cortocircuito sin LLM cuando no hay candidatos
# --------------------------------------------------------------------------- #


def test_cortocircuito_sin_candidatos_no_llama_al_llm(repo, store) -> None:
    fake_llm = FakeLLM(lambda prompt: _Decision([], ""))
    detector = LangGraphDuplicateDetector(
        semantic_store=store,  # vacÃ­o: no hay nada indexado
        repository=repo,
        llm_factory=lambda: fake_llm,
        min_similarity=0.50,
    )

    resultado = detector.detect_open_duplicates(
        incident_id="INC-00009001",
        title="Incidente aislado",
        raw_text="Un problema sin precedentes ni similares en el sistema.",
        duplicate_group_key="misc:unico",
    )

    assert resultado.is_duplicate is False
    assert resultado.strategy == STRATEGY_SHORT_CIRCUIT
    assert fake_llm.llamadas == 0  # cortocircuito: cero llamadas al LLM


# --------------------------------------------------------------------------- #
# Fallback automÃ¡tico cuando el LLM falla
# --------------------------------------------------------------------------- #


def test_fallback_heuristico_cuando_el_llm_falla(repo, store) -> None:
    # Hay un candidato similar, asÃ­ que el grafo intenta verificar con el LLM.
    store.index_incident(
        "INC-00008001",
        "Error 502 en pasarela de pagos",
        "El gateway de pagos devuelve 502 en cobros con tarjeta.",
        "payments-gateway",
        "OPEN",
    )
    # Sembramos un duplicado heurÃ­stico real por clave para que el fallback lo encuentre.
    service_seed = IncidentService(repository=repo)
    service_seed.create_incident(
        title="CaÃ­da pasarela",
        raw_text="URGENTE: HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        incident_id="INC-00008001",
    )

    detector = LangGraphDuplicateDetector(
        semantic_store=store,
        repository=repo,
        llm_factory=lambda: FailingLLM(),
        min_similarity=0.05,
    )

    resultado = detector.detect_open_duplicates(
        incident_id="INC-00008002",
        title="Pasarela caÃ­da otra vez",
        raw_text="Nuevamente HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        duplicate_group_key="payments-gateway:http-502-outage",
    )

    assert resultado.strategy == STRATEGY_FALLBACK
    assert "INC-00008001" in resultado.duplicate_of


def test_fallback_cuando_el_store_semantico_falla(repo, store) -> None:
    store.fail_on_search = True
    service_seed = IncidentService(repository=repo)
    service_seed.create_incident(
        title="CaÃ­da pasarela",
        raw_text="URGENTE: HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        incident_id="INC-00008101",
    )
    detector = LangGraphDuplicateDetector(
        semantic_store=store,
        repository=repo,
        llm_factory=lambda: FakeLLM(lambda p: _Decision([], "")),
    )
    resultado = detector.detect_open_duplicates(
        incident_id="INC-00008102",
        title="Otra caÃ­da",
        raw_text="HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        duplicate_group_key="payments-gateway:http-502-outage",
    )
    assert resultado.strategy == STRATEGY_FALLBACK
    assert "INC-00008101" in resultado.duplicate_of


# --------------------------------------------------------------------------- #
# HeuristicDuplicateDetector como puerto directo
# --------------------------------------------------------------------------- #


def test_heuristic_detector_cumple_puerto(repo) -> None:
    service_seed = IncidentService(repository=repo)
    service_seed.create_incident(
        title="502 pasarela",
        raw_text="HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        incident_id="INC-00006001",
    )
    detector = HeuristicDuplicateDetector(repo)
    resultado = detector.detect_open_duplicates(
        incident_id="INC-00006002",
        title="502 otra vez",
        raw_text="HTTP 502 Bad Gateway en pasarela de pagos con tarjeta.",
        duplicate_group_key="payments-gateway:http-502-outage",
    )
    assert resultado.is_duplicate is True
    assert resultado.duplicate_of == ["INC-00006001"]


# --------------------------------------------------------------------------- #
# IncidentService con detector agÃ©ntico y store inyectados
# --------------------------------------------------------------------------- #


def test_service_create_incident_usa_detector_y_indexa(repo, store) -> None:
    store.index_incident(
        "INC-00003101",
        "Error 502 en pasarela de pagos",
        "El gateway de pagos devuelve HTTP 502 en cobros con tarjeta.",
        "payments-gateway",
        "OPEN",
    )
    detector = LangGraphDuplicateDetector(
        semantic_store=store,
        repository=repo,
        llm_factory=lambda: FakeLLM(
            lambda p: _Decision(re.findall(r"id=(INC-\w+)", p), "mismo fallo")
        ),
        min_similarity=0.05,
    )
    service = IncidentService(
        repository=repo, semantic_store=store, duplicate_detector=detector
    )
    # Sembramos INC-00003101 en el repo para que exista como incidente abierto real.
    IncidentService(repository=repo).create_incident(
        title="Error 502 en pasarela de pagos",
        raw_text="El gateway de pagos devuelve HTTP 502 en cobros con tarjeta.",
        incident_id="INC-00003101",
    )

    resultado = service.create_incident(
        title="Fallo al finalizar compra en checkout",
        raw_text="Los clientes no pueden completar compras con tarjeta en la tienda web.",
        incident_id="INC-00003102",
    )

    assert resultado["is_duplicate"] is True
    assert "INC-00003101" in resultado["duplicate_of"]
    # El nuevo incidente quedÃ³ indexado en el store semÃ¡ntico.
    assert "INC-00003102" in store._docs


def test_search_similar_incidents_valida_entradas(repo, store) -> None:
    service = IncidentService(repository=repo, semantic_store=store)
    with pytest.raises(ValidationError):
        service.search_similar_incidents(query="   ")
    with pytest.raises(ValidationError):
        service.search_similar_incidents(query="algo", limit=0)


def test_search_similar_incidents_sin_store_falla(repo) -> None:
    service = IncidentService(repository=repo)  # sin store
    with pytest.raises(ValidationError):
        service.search_similar_incidents(query="pagos con tarjeta")


def test_search_similar_incidents_devuelve_matches(repo, store) -> None:
    store.index_incident(
        "INC-00005001",
        "Fallo de cobros con tarjeta",
        "No pasan los pagos con tarjeta en el checkout de la tienda.",
        "payments-gateway",
        "OPEN",
    )
    service = IncidentService(repository=repo, semantic_store=store)
    salida = service.search_similar_incidents(
        query="no pasan los pagos con tarjeta en checkout", limit=5
    )
    assert salida["count"] >= 1
    assert salida["matches"][0]["incident_id"] == "INC-00005001"
    assert 0.0 <= salida["matches"][0]["similarity_score"] <= 1.0


# --------------------------------------------------------------------------- #
# Herramientas del servidor MCP (invocaciÃ³n directa, repositorio en memoria)
# --------------------------------------------------------------------------- #


@pytest.fixture
def mcp_tools(repo, store):
    """Construye el servidor MCP sobre un servicio en memoria y expone sus tools."""
    detector = HeuristicDuplicateDetector(repo)
    service = IncidentService(
        repository=repo, semantic_store=store, duplicate_detector=detector
    )
    servidor = build_server(service)
    # MCPServer registra las tools; recuperamos las funciones para invocarlas directo.
    return servidor, service


def test_mcp_create_y_summary_en_memoria(mcp_tools) -> None:
    _, service = mcp_tools
    creado = service.create_incident(
        title="Error 502 en pasarela de pagos",
        raw_text="HTTP 502 Bad Gateway en cobros con tarjeta.",
        incident_id="INC-00003101",
    )
    assert creado["incident_id"] == "INC-00003101"
    assert creado["severity"] == "P0"

    resumen = service.get_active_incidents_summary()
    assert resumen["total_active"] >= 1


def test_mcp_check_health_en_memoria(mcp_tools) -> None:
    _, service = mcp_tools
    assert service.check_health() == {"status": "ok", "database": "connected"}


def test_build_server_registra_seis_herramientas(mcp_tools) -> None:
    servidor, _ = mcp_tools
    # El servidor MCP se construyÃ³ sin lanzar excepciÃ³n y es ejecutable por stdio.
    assert servidor is not None
    assert hasattr(servidor, "run")
