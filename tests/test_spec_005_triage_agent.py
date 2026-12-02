"""Pruebas BDD offline de la Feature 005: agente de triaje LangGraph con fallback.

100% deterministas y sin red/Docker. Usan un doble en memoria de
`IncidentSemanticSearchPort` y un LLM falso con decisión fija inyectado vía
`llm_factory`. Cubren: triaje agéntico de reporte parafraseado, enriquecimiento con
incidentes históricos similares, fallback automático (sin clave / error / resultado
inválido), rechazo de entradas vacías y paridad multi-adaptador (REST, CLI y MCP).
"""

import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import app as cli_app
from src.adapters.inbound.mcp_server import build_server
from src.adapters.outbound.langgraph_triage_agent import (
    STRATEGY_AGENT,
    STRATEGY_FALLBACK,
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.services import IncidentService, ValidationError
from src.domain.models import SimilarIncidentMatch


# --------------------------------------------------------------------------- #
# Dobles de prueba
# --------------------------------------------------------------------------- #


class FakeSemanticStore:
    """Store semántico en memoria: devuelve coincidencias predefinidas."""

    def __init__(self, matches=None, fail=False) -> None:
        self._matches = matches or []
        self.fail = fail
        self.indexados: list[str] = []

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.indexados.append(incident_id)

    def search_similar(
        self, query_text, limit=5, only_open=True, exclude_incident_id=None,
        min_similarity=0.45,
    ):
        if self.fail:
            raise RuntimeError("store semántico no disponible (simulado)")
        return [m for m in self._matches if m.incident_id != exclude_incident_id][:limit]


class _Decision:
    def __init__(self, severity, component, recommended_team, rationale="ok"):
        self.severity = severity
        self.component = component
        self.recommended_team = recommended_team
        self.rationale = rationale


class FakeLLM:
    """LLM determinista con una decisión fija y conteo de llamadas."""

    def __init__(self, decision):
        self._decision = decision
        self.llamadas = 0

    def invoke(self, prompt):
        self.llamadas += 1
        return self._decision


class FailingLLM:
    def invoke(self, prompt):
        raise RuntimeError("timeout del LLM (simulado)")


def _match(iid, title, component="payments-gateway"):
    return SimilarIncidentMatch(
        incident_id=iid, title=title, component=component, status="OPEN",
        similarity_score=0.9, snippet=title,
    )


# --------------------------------------------------------------------------- #
# Escenario 1: triaje agéntico de reporte parafraseado
# --------------------------------------------------------------------------- #


def test_bdd_triaje_parafraseado_clasifica_p0_payments() -> None:
    store = FakeSemanticStore()
    decision = _Decision("P0", "payments-gateway", "Backend-Core",
                         "Caída total de cobros en checkout.")
    agente = LangGraphTriageAgent(semantic_store=store, llm_factory=lambda: FakeLLM(decision))

    r = agente.classify(
        "INC-0000a001",
        "Los usuarios no logran finalizar compras con tarjeta en el checkout; "
        "toda la facturación está caída desde hace 15 minutos.",
    )
    assert r.severity == "P0"
    assert r.component == "payments-gateway"
    assert r.recommended_team == "Backend-Core"
    assert r.strategy == STRATEGY_AGENT


# --------------------------------------------------------------------------- #
# Escenario 2: enriquecimiento con incidentes históricos similares
# --------------------------------------------------------------------------- #


def test_bdd_enriquecimiento_con_historial_similar() -> None:
    store = FakeSemanticStore(matches=[
        _match("INC-0000b001", "Error 502 en pasarela de pagos"),
        _match("INC-0000b002", "Fallo al finalizar compra en checkout"),
    ])
    decision = _Decision("P0", "payments-gateway", "Backend-Core")
    agente = LangGraphTriageAgent(semantic_store=store, llm_factory=lambda: FakeLLM(decision))

    r = agente.classify("INC-0000b003", "Sigue fallando el cobro en el carrito.")
    assert r.strategy == STRATEGY_AGENT
    assert list(r.similar_incident_ids) == ["INC-0000b001", "INC-0000b002"]
    assert len(r.similar_incident_ids) <= 3


def test_bdd_agente_continua_si_el_store_falla() -> None:
    store = FakeSemanticStore(fail=True)
    decision = _Decision("P0", "payments-gateway", "Backend-Core")
    agente = LangGraphTriageAgent(semantic_store=store, llm_factory=lambda: FakeLLM(decision))

    r = agente.classify("INC-0000b004", "Cobros con tarjeta caídos en checkout.")
    # No aborta: clasifica igual aunque la recuperación semántica falle.
    assert r.severity == "P0"
    assert r.strategy == STRATEGY_AGENT
    assert r.similar_incident_ids == ()


# --------------------------------------------------------------------------- #
# Escenario 3: fallback automático
# --------------------------------------------------------------------------- #


def test_bdd_fallback_sin_credenciales(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # Sin llm_factory y sin GEMINI_API_KEY -> el router va directo a fallback.
    agente = LangGraphTriageAgent(semantic_store=FakeSemanticStore())
    r = agente.classify(
        "INC-0000c001",
        "URGENTE: El gateway de pagos devuelve HTTP 502 en todas las transacciones.",
    )
    assert r.strategy == STRATEGY_FALLBACK
    assert r.severity == "P0"  # la regla determinista también lo detecta


def test_bdd_fallback_ante_error_del_llm() -> None:
    agente = LangGraphTriageAgent(
        semantic_store=FakeSemanticStore(), llm_factory=lambda: FailingLLM()
    )
    r = agente.classify("INC-0000c002", "HTTP 502 Bad Gateway en pasarela de pagos.")
    assert r.strategy == STRATEGY_FALLBACK
    assert r.severity == "P0"


def test_bdd_fallback_ante_resultado_fuera_de_literales() -> None:
    # El LLM responde una severidad y equipo inválidos -> se descarta y cae a fallback.
    decision = _Decision("CRÍTICO", "pagos", "Equipo-Inventado")
    agente = LangGraphTriageAgent(
        semantic_store=FakeSemanticStore(), llm_factory=lambda: FakeLLM(decision)
    )
    r = agente.classify("INC-0000c003", "HTTP 502 Bad Gateway en pasarela de pagos.")
    assert r.strategy == STRATEGY_FALLBACK
    assert r.severity in ("P0", "P1", "P2", "P3")
    assert r.recommended_team in (
        "Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM",
    )


def test_bdd_rule_based_classifier_marca_heuristic() -> None:
    clf = RuleBasedTriageClassifier()
    r = clf.classify("INC-0000c004", "URGENTE: HTTP 502 en pasarela de pagos con tarjeta.")
    assert r.strategy == "heuristic"
    assert r.severity == "P0"


# --------------------------------------------------------------------------- #
# Escenario 4: rechazo de entradas vacías
# --------------------------------------------------------------------------- #


def test_bdd_rechaza_entradas_vacias_antes_de_clasificar() -> None:
    store = FakeSemanticStore()
    agente = LangGraphTriageAgent(
        semantic_store=store, llm_factory=lambda: FakeLLM(_Decision("P0", "x", "Backend-Core"))
    )
    service = IncidentService(
        repository=SQLiteIncidentRepository("sqlite:///:memory:"),
        triage_classifier=agente,
    )
    with pytest.raises(ValidationError):
        service.triage_incident("INC-0000d001", "   ")
    with pytest.raises(ValidationError):
        service.triage_incident("   ", "texto válido")


# --------------------------------------------------------------------------- #
# Escenario 5: paridad multi-adaptador (REST, CLI y MCP)
# --------------------------------------------------------------------------- #


def test_bdd_triage_result_se_propaga_por_el_servicio() -> None:
    store = FakeSemanticStore(matches=[_match("INC-0000e001", "502 pasarela")])
    agente = LangGraphTriageAgent(
        semantic_store=store,
        llm_factory=lambda: FakeLLM(_Decision("P0", "payments-gateway", "Backend-Core")),
    )
    service = IncidentService(
        repository=SQLiteIncidentRepository("sqlite:///:memory:"),
        triage_classifier=agente,
    )
    r = service.triage_incident("INC-0000e002", "Cobros con tarjeta caídos en checkout.")
    assert r.strategy == STRATEGY_AGENT
    assert r.similar_incident_ids == ("INC-0000e001",)


def test_bdd_rest_triage_expone_strategy_y_similares() -> None:
    # Sin GEMINI_API_KEY (fixture offline), create_app usa el baseline determinista.
    cliente = TestClient(create_app(SQLiteIncidentRepository("sqlite:///:memory:")))
    resp = cliente.post(
        "/v1/triage",
        json={"incident_id": "INC-0000e003", "raw_text": "HTTP 502 en pasarela de pagos."},
    )
    assert resp.status_code == 200
    cuerpo = resp.json()
    assert cuerpo["strategy"] == "heuristic"
    assert cuerpo["similar_incident_ids"] == []
    assert cuerpo["severity"] == "P0"


def test_bdd_cli_triage_expone_strategy() -> None:
    resultado = CliRunner().invoke(
        cli_app,
        ["triage", "--incident-id", "INC-0000e004",
         "--raw-text", "HTTP 502 Bad Gateway en pasarela de pagos con tarjeta."],
    )
    assert resultado.exit_code == 0
    payload = json.loads(resultado.stdout)
    assert payload["strategy"] in ("heuristic", "heuristic_fallback")
    assert "similar_incident_ids" in payload


def test_bdd_mcp_triage_incident_expone_campos_nuevos() -> None:
    store = FakeSemanticStore(matches=[_match("INC-0000e005", "502 pasarela")])
    agente = LangGraphTriageAgent(
        semantic_store=store,
        llm_factory=lambda: FakeLLM(_Decision("P0", "payments-gateway", "Backend-Core")),
    )
    service = IncidentService(
        repository=SQLiteIncidentRepository("sqlite:///:memory:"),
        semantic_store=store,
        triage_classifier=agente,
    )
    # Verifica que el servicio que arma el MCP expone los campos nuevos en triaje.
    build_server(service)  # no debe lanzar al registrar las tools
    r = service.triage_incident("INC-0000e006", "Cobros con tarjeta caídos en checkout.")
    assert r.strategy == STRATEGY_AGENT
    assert list(r.similar_incident_ids) == ["INC-0000e005"]


def test_bdd_mcp_create_incident_incluye_triage_strategy() -> None:
    store = FakeSemanticStore()
    agente = LangGraphTriageAgent(
        semantic_store=store,
        llm_factory=lambda: FakeLLM(_Decision("P0", "payments-gateway", "Backend-Core")),
    )
    service = IncidentService(
        repository=SQLiteIncidentRepository("sqlite:///:memory:"),
        semantic_store=store,
        triage_classifier=agente,
    )
    creado = service.create_incident(
        title="Caída de cobros",
        raw_text="No se puede finalizar la compra con tarjeta en el checkout.",
        incident_id="INC-0000e007",
    )
    assert creado["triage_strategy"] == STRATEGY_AGENT
    assert "similar_incident_ids" in creado
