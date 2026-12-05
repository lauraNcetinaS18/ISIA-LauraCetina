"""Pruebas offline de la Semana 4: corpus, scorers, juez e inspector de evals.

No llaman a Gemini, Docker ni al servidor MLflow. Usan solo datos locales,
dobles en memoria y funciones puras.
"""

from __future__ import annotations

import json

import pytest
from mlflow.entities import Feedback

from evals.inspect_eval import render_experiment_markdown, select_latest_runs
from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    CANONICAL_IDS,
    EXCLUDED_DUPLICATE_QUERY_IDS,
    SAMPLE_PATH,
    resolve_eval_database_url,
    seed_eval_corpus,
)


class FakeRepo:
    """Repositorio mínimo en memoria para seed_eval_corpus (sin DB)."""

    def __init__(self) -> None:
        self.saved: list[dict] = []

    def save_incident(self, incident, duplicate_group_key=None) -> None:
        self.saved.append(
            {
                "incident_id": incident.incident_id,
                "duplicate_group_key": duplicate_group_key,
                "incident": incident,
            }
        )

    def get_incident(self, incident_id):
        for row in self.saved:
            if row["incident_id"] == incident_id:
                return row["incident"]
        return None

    def find_open_duplicates(self, duplicate_group_key):
        return []

    def list_active_incidents(self, component_filter=None):
        return []

    def check_health(self) -> bool:
        return True


class FakeSemanticStore:
    """Store semántico mínimo en memoria (sin pgvector/Gemini)."""

    def __init__(self) -> None:
        self.indexed: list[dict] = []

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.indexed.append(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "component": component,
                "status": status,
            }
        )

    def search_similar(
        self,
        query_text,
        limit=5,
        only_open=True,
        exclude_incident_id=None,
        min_similarity=0.45,
    ):
        return []


# ---------------------------------------------------------------------------
# 1) Corpus canónico / carga (contrato real de seed_eval_corpus)
# ---------------------------------------------------------------------------


def test_corpus_canonico_define_8_ids_y_excluye_1006_1008() -> None:
    assert len(CANONICAL_IDS) == 8
    assert CANONICAL_IDS == (
        "INC-1001",
        "INC-1002",
        "INC-1003",
        "INC-1004",
        "INC-1005",
        "INC-1007",
        "INC-1009",
        "INC-1010",
    )
    assert EXCLUDED_DUPLICATE_QUERY_IDS == {"INC-1006", "INC-1008"}
    assert "INC-1006" not in CANONICAL_IDS
    assert "INC-1008" not in CANONICAL_IDS


def test_seed_eval_corpus_carga_y_siembra_exactamente_8_sin_excluidos() -> None:
    repo = FakeRepo()
    store = FakeSemanticStore()

    seeded = seed_eval_corpus(repo, semantic_store=store, sample_path=SAMPLE_PATH)

    assert seeded == list(CANONICAL_IDS)
    assert len(seeded) == 8
    assert "INC-1006" not in seeded
    assert "INC-1008" not in seeded
    assert [row["incident_id"] for row in repo.saved] == list(CANONICAL_IDS)
    assert [row["incident_id"] for row in store.indexed] == list(CANONICAL_IDS)
    assert len(repo.saved) == 8
    assert len(store.indexed) == 8


# ---------------------------------------------------------------------------
# 2) seed_eval_corpus con dobles en memoria
# ---------------------------------------------------------------------------


def test_seed_eval_corpus_funciona_con_dobles_en_memoria() -> None:
    repo = FakeRepo()
    store = FakeSemanticStore()

    seeded = seed_eval_corpus(repo, semantic_store=store)

    assert len(seeded) == 8
    # Sin conexiones externas: dobles en memoria reciben los datos esperados.
    assert repo.saved[0]["duplicate_group_key"] == "payments-gateway:http-502-outage"
    assert repo.saved[0]["incident"].status == "OPEN"
    assert store.indexed[0]["component"] == "payments-gateway"
    assert store.indexed[-1]["incident_id"] == "INC-1010"


# ---------------------------------------------------------------------------
# 3) resolve_eval_database_url()
# ---------------------------------------------------------------------------


def test_resolve_eval_database_url_acepta_db_eval_5433(monkeypatch: pytest.MonkeyPatch) -> None:
    eval_url = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
    monkeypatch.setenv("EVAL_DATABASE_URL", eval_url)
    monkeypatch.setenv("DATABASE_URL", "postgresql://incidentops:incidentops@localhost:5432/incidentops")

    assert resolve_eval_database_url() == eval_url


def test_resolve_eval_database_url_rechaza_url_operativa(monkeypatch: pytest.MonkeyPatch) -> None:
    operativa = "postgresql://incidentops:incidentops@localhost:5432/incidentops"

    # Mismo DSN que DATABASE_URL.
    monkeypatch.setenv("DATABASE_URL", operativa)
    monkeypatch.setenv("EVAL_DATABASE_URL", operativa)
    with pytest.raises(ValueError):
        resolve_eval_database_url()

    # Apunta a DB operativa (sin sufijo _eval).
    monkeypatch.setenv("EVAL_DATABASE_URL", operativa)
    monkeypatch.setenv("DATABASE_URL", "postgresql://incidentops:incidentops@localhost:5432/otra")
    with pytest.raises(ValueError):
        resolve_eval_database_url()


def test_resolve_eval_database_url_rechaza_vacia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_DATABASE_URL", "")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError):
        resolve_eval_database_url()

    monkeypatch.setenv("EVAL_DATABASE_URL", "   ")
    with pytest.raises(ValueError):
        resolve_eval_database_url()

    monkeypatch.delenv("EVAL_DATABASE_URL", raising=False)
    with pytest.raises(ValueError):
        resolve_eval_database_url()


# ---------------------------------------------------------------------------
# 4) dedup_golden.json
# ---------------------------------------------------------------------------


def test_dedup_golden_json_estructura_y_expectativas() -> None:
    dataset_path = SAMPLE_PATH.parents[1] / "evals" / "datasets" / "dedup_golden.json"
    rows = json.loads(dataset_path.read_text(encoding="utf-8"))

    assert isinstance(rows, list)
    assert len(rows) == 8

    categories = [row["category"] for row in rows]
    assert set(categories) == {
        "duplicado_lexico",
        "duplicado_parafraseado",
        "trampa_falso_positivo",
        "incidente_unico",
    }
    for category in {
        "duplicado_lexico",
        "duplicado_parafraseado",
        "trampa_falso_positivo",
        "incidente_unico",
    }:
        assert categories.count(category) == 2

    required_input_keys = {"incident_id", "title", "raw_text", "duplicate_group_key"}
    for row in rows:
        assert {"case_id", "category", "inputs", "expectations"}.issubset(row.keys())
        assert required_input_keys == set(row["inputs"].keys())
        assert {"is_duplicate", "duplicate_of", "expected_agent_strategy", "notes"}.issubset(
            row["expectations"].keys()
        )

    by_id = {row["case_id"]: row for row in rows}
    assert by_id["DEDUP-01"]["expectations"] == {
        "is_duplicate": True,
        "duplicate_of": ["INC-1001"],
        "expected_agent_strategy": "langgraph_semantic_agent",
        "notes": "Duplicado léxico de INC-1001: mismo síntoma (HTTP 502 en pasarela/gateway de pagos con tarjeta) y misma causa raíz de indisponibilidad del cobro.",
    }
    assert by_id["DEDUP-02"]["expectations"]["is_duplicate"] is True
    assert by_id["DEDUP-02"]["expectations"]["duplicate_of"] == ["INC-1001"]
    assert by_id["DEDUP-02"]["expectations"]["expected_agent_strategy"] == "langgraph_semantic_agent"

    assert by_id["DEDUP-03"]["expectations"]["is_duplicate"] is True
    assert by_id["DEDUP-03"]["expectations"]["duplicate_of"] == ["INC-1003"]
    assert by_id["DEDUP-03"]["expectations"]["expected_agent_strategy"] == "langgraph_semantic_agent"

    assert by_id["DEDUP-04"]["expectations"]["is_duplicate"] is True
    assert by_id["DEDUP-04"]["expectations"]["duplicate_of"] == ["INC-1001"]
    assert by_id["DEDUP-04"]["expectations"]["expected_agent_strategy"] == "langgraph_semantic_agent"

    for case_id in ("DEDUP-05", "DEDUP-06"):
        assert by_id[case_id]["expectations"]["is_duplicate"] is False
        assert by_id[case_id]["expectations"]["duplicate_of"] == []
        assert by_id[case_id]["expectations"]["expected_agent_strategy"] == "langgraph_semantic_agent"

    for case_id in ("DEDUP-07", "DEDUP-08"):
        assert by_id[case_id]["expectations"]["is_duplicate"] is False
        assert by_id[case_id]["expectations"]["duplicate_of"] == []
        assert by_id[case_id]["expectations"]["expected_agent_strategy"] == "semantic_short_circuit"


# ---------------------------------------------------------------------------
# 5) Scorers
# ---------------------------------------------------------------------------


def test_duplicate_decision_exact_devuelve_yes_cuando_coincide() -> None:
    result = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )

    assert isinstance(result, Feedback)
    assert duplicate_decision_exact.name == "duplicate_decision_exact"
    assert result.value == "yes"
    assert "coincide exactamente" in (result.rationale or "")


def test_duplicate_decision_exact_devuelve_no_cuando_no_coincide() -> None:
    result = duplicate_decision_exact(
        outputs={"is_duplicate": True, "duplicate_of": ["INC-1002"]},
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
    )

    assert isinstance(result, Feedback)
    assert result.value == "no"
    assert "mismatch" in (result.rationale or "")
    assert "duplicate_of" in (result.rationale or "")


def test_short_circuit_strategy_yes_y_no_segun_esperado() -> None:
    yes_short = short_circuit_strategy(
        outputs={"strategy": "semantic_short_circuit"},
        expectations={"expected_agent_strategy": "semantic_short_circuit"},
    )
    yes_agent = short_circuit_strategy(
        outputs={"strategy": "langgraph_semantic_agent"},
        expectations={"expected_agent_strategy": "langgraph_semantic_agent"},
    )
    no_mismatch = short_circuit_strategy(
        outputs={"strategy": "langgraph_semantic_agent"},
        expectations={"expected_agent_strategy": "semantic_short_circuit"},
    )
    no_fallback = short_circuit_strategy(
        outputs={"strategy": "heuristic_fallback"},
        expectations={"expected_agent_strategy": "langgraph_semantic_agent"},
    )

    assert yes_short.value == "yes"
    assert yes_agent.value == "yes"
    assert no_mismatch.value == "no"
    assert no_fallback.value == "no"
    assert "fallback" in (no_fallback.rationale or "").lower()


# ---------------------------------------------------------------------------
# 6) Juez (construcción offline)
# ---------------------------------------------------------------------------


def test_build_dedup_rationale_judge_construye_sin_red() -> None:
    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")

    assert judge.name == "dedup_rationale_groundedness"
    assert judge.model == "gemini:/gemini-2.5-flash"
    # No se invoca el juez: solo se valida su construcción/configuración.
    assert "{{ inputs }}" in judge.instructions
    assert "{{ outputs }}" in judge.instructions
    assert "{{ expectations }}" in judge.instructions


# ---------------------------------------------------------------------------
# 7) Inspector (render puro)
# ---------------------------------------------------------------------------


def test_render_experiment_markdown_genera_tabla_y_detalle_con_feedback() -> None:
    selected_runs = select_latest_runs(
        [
            {
                "run_id": "run-baseline-2",
                "run_name": "dedup_heuristic_baseline",
                "start_time": "2026-05-01T10:00:00Z",
                "metrics": {"duplicate_decision_exact/mean": 0.5},
            },
            {
                "run_id": "run-agent-1",
                "run_name": "dedup_langgraph_agent",
                "start_time": "2026-05-01T10:05:00Z",
                "metrics": {
                    "duplicate_decision_exact/mean": 0.875,
                    "short_circuit_strategy/mean": 1.0,
                    "dedup_rationale_groundedness/mean": 0.75,
                },
            },
            {
                "run_id": "run-baseline-1",
                "run_name": "dedup_heuristic_baseline",
                "start_time": "2026-05-01T09:00:00Z",
                "metrics": {"duplicate_decision_exact/mean": 0.1},
            },
        ]
    )

    markdown = render_experiment_markdown(
        experiment={"name": "incidentops-dedup-evals", "experiment_id": "99"},
        selected_runs=selected_runs,
        cases_by_run={
            "run-baseline-2": [],
            "run-agent-1": [
                {
                    "incident_id": "INC-1006",
                    "trace_id": "tr-1",
                    "inputs": {
                        "incident_id": "INC-1006",
                        "title": "Pasarela de cobros con error 502 al pagar",
                        "raw_text": "Error 502 al pagar con tarjeta.",
                        "duplicate_group_key": None,
                    },
                    "outputs": {
                        "is_duplicate": True,
                        "duplicate_of": ["INC-1001"],
                        "strategy": "langgraph_semantic_agent",
                        "rationale": "Mismo síntoma de 502 en pasarela de pagos.",
                        "candidate_ids": ["INC-1001"],
                    },
                    "rationale": "Mismo síntoma de 502 en pasarela de pagos.",
                    "expectations": {
                        "is_duplicate": True,
                        "duplicate_of": ["INC-1001"],
                        "expected_agent_strategy": "langgraph_semantic_agent",
                    },
                    "expectations_source": "trace",
                    "feedbacks": [
                        {
                            "name": "duplicate_decision_exact",
                            "value": "yes",
                            "rationale": "is_duplicate ok; duplicate_of ok.",
                        },
                        {
                            "name": "short_circuit_strategy",
                            "value": "yes",
                            "rationale": "Estrategia agéntica esperada.",
                        },
                        {
                            "name": "dedup_rationale_groundedness",
                            "value": "yes",
                            "rationale": "Cita síntomas reales y no inventa causas.",
                        },
                    ],
                }
            ],
        },
        notes=["nota de prueba"],
    )

    # Tabla comparativa /mean.
    assert "## Comparativa de m" in markdown and "/mean)" in markdown
    assert "| run_name | run_id |" in markdown
    assert "duplicate_decision_exact/mean" in markdown
    assert "dedup_heuristic_baseline" in markdown
    assert "dedup_langgraph_agent" in markdown
    assert "run-baseline-2" in markdown  # la más reciente del baseline

    # Detalle por caso.
    assert "### INC-1006" in markdown
    assert "#### Inputs" in markdown
    assert "#### Outputs" in markdown
    assert "#### Rationale del agente" in markdown
    assert "#### Expectations" in markdown
    assert "Mismo síntoma de 502 en pasarela de pagos." in markdown

    # Feedback de scorers/juez.
    assert "#### Feedback / scorers" in markdown
    assert "duplicate_decision_exact" in markdown
    assert "short_circuit_strategy" in markdown
    assert "dedup_rationale_groundedness" in markdown
    assert "Cita síntomas reales y no inventa causas." in markdown

    # Corrida sin traces.
    assert "_Esta corrida no tiene traces._" in markdown
