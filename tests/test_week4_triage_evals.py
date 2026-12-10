"""Pruebas offline de la Semana 4 (triaje): dataset, scorers, juez y runner.

No llaman a Gemini, Docker ni al servidor MLflow. Usan solo datos locales,
funciones puras y los contratos públicos de `evals/`. Cubren los cinco escenarios
BDD del Hito 006:

1. Validación estructural del golden dataset (10 casos, 4/2/2/2, cuatro equipos).
2. Evaluación positiva y negativa de `severity_exact_match` y `team_exact_match`.
3. Violación de literales de dominio y degradación a `heuristic_fallback` detectadas
   por `domain_contract_and_strategy`.
4. Construcción offline de `triage_rationale_quality` con formato `gemini:/<modelo>`.
5. Proyección por corrida en el runner (`heuristic_baseline` vs. `langgraph_agent`)
   sin modificar el dataset dorado ni tocar `src/`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from mlflow.entities import Feedback

from evals.run_triage_eval import (
    AGENT_STRATEGY,
    BASELINE_STRATEGY,
    EXPERIMENT_NAME,
    _load_golden_rows,
    _project_for_run,
    build_scorers,
    load_triage_dataset,
)
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)

DATASET_PATH = Path(__file__).resolve().parents[1] / "evals" / "datasets" / "triage_golden.json"
SEVERITIES = {"P0", "P1", "P2", "P3"}
TEAMS = {"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"}


# ---------------------------------------------------------------------------
# 1) Validación estructural del golden dataset
# ---------------------------------------------------------------------------


def test_triage_golden_json_tiene_10_casos_distribucion_y_equipos() -> None:
    rows = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert isinstance(rows, list)
    assert len(rows) == 10

    severity_counts: dict[str, int] = {}
    teams_seen: set[str] = set()
    case_ids: set[str] = set()
    incident_ids: set[str] = set()

    required_input_keys = {"incident_id", "title", "raw_text"}
    required_exp_keys = {
        "incident_id",
        "severity",
        "recommended_team",
        "expected_agent_strategy",
    }

    for row in rows:
        assert {"case_id", "category", "inputs", "expectations"}.issubset(row.keys())
        assert required_input_keys.issubset(set(row["inputs"].keys()))
        assert required_exp_keys.issubset(set(row["expectations"].keys()))

        exp = row["expectations"]
        assert exp["severity"] in SEVERITIES
        assert exp["recommended_team"] in TEAMS
        assert exp["expected_agent_strategy"] == "langgraph_agent"

        severity_counts[exp["severity"]] = severity_counts.get(exp["severity"], 0) + 1
        teams_seen.add(exp["recommended_team"])
        case_ids.add(row["case_id"])
        incident_ids.add(row["inputs"]["incident_id"])

    assert severity_counts == {"P0": 4, "P1": 2, "P2": 2, "P3": 2}
    assert teams_seen == TEAMS
    assert len(case_ids) == 10  # sin case_id duplicados
    assert len(incident_ids) == 10  # sin incident_id duplicados


def test_load_triage_dataset_valida_y_proyecta_estrategia_esperada() -> None:
    dataset = load_triage_dataset(expected_strategy=AGENT_STRATEGY)

    assert len(dataset) == 10
    for row in dataset:
        assert set(row["inputs"].keys()) == {"incident_id", "title", "raw_text"}
        assert row["expectations"]["expected_strategy"] == AGENT_STRATEGY


# ---------------------------------------------------------------------------
# 2) severity_exact_match y team_exact_match (positivo y negativo)
# ---------------------------------------------------------------------------


def test_severity_exact_match_yes_y_no() -> None:
    yes = severity_exact_match(outputs={"severity": "P0"}, expectations={"severity": "P0"})
    no = severity_exact_match(outputs={"severity": "P1"}, expectations={"severity": "P0"})

    assert isinstance(yes, Feedback)
    assert severity_exact_match.name == "severity_exact_match"
    assert yes.value == "yes"
    assert "coincide exactamente" in (yes.rationale or "")
    assert no.value == "no"
    assert "difiere" in (no.rationale or "")


def test_team_exact_match_yes_y_no() -> None:
    yes = team_exact_match(
        outputs={"recommended_team": "Security-IAM"},
        expectations={"recommended_team": "Security-IAM"},
    )
    no = team_exact_match(
        outputs={"recommended_team": "Backend-Core"},
        expectations={"recommended_team": "Security-IAM"},
    )

    assert team_exact_match.name == "team_exact_match"
    assert yes.value == "yes"
    assert no.value == "no"
    assert "difiere" in (no.rationale or "")


# ---------------------------------------------------------------------------
# 3) domain_contract_and_strategy: contrato, literales y fallback
# ---------------------------------------------------------------------------


def _valid_outputs(**overrides) -> dict:
    base = {
        "incident_id": "INC-1001",
        "severity": "P0",
        "recommended_team": "Backend-Core",
        "strategy": "langgraph_agent",
        "rationale": "Caída total del cobro con tarjeta por HTTP 502; impacto global en ingresos.",
        "duplicate_group_key": "payments-gateway:http-502-outage",
        "similar_incident_ids": [],
    }
    base.update(overrides)
    return base


def _expectations(**overrides) -> dict:
    base = {
        "incident_id": "INC-1001",
        "severity": "P0",
        "recommended_team": "Backend-Core",
        "expected_strategy": "langgraph_agent",
    }
    base.update(overrides)
    return base


def test_domain_contract_yes_cuando_cumple_contrato_y_estrategia() -> None:
    result = domain_contract_and_strategy(
        outputs=_valid_outputs(), expectations=_expectations()
    )

    assert domain_contract_and_strategy.name == "domain_contract_and_strategy"
    assert result.value == "yes"
    assert "cumplido" in (result.rationale or "")


def test_domain_contract_no_cuando_severidad_fuera_de_literales() -> None:
    result = domain_contract_and_strategy(
        outputs=_valid_outputs(severity="SEV1"), expectations=_expectations()
    )

    assert result.value == "no"
    assert "severity" in (result.rationale or "").lower()


def test_domain_contract_no_cuando_equipo_invalido() -> None:
    result = domain_contract_and_strategy(
        outputs=_valid_outputs(recommended_team="Equipo-Inexistente"),
        expectations=_expectations(),
    )

    assert result.value == "no"
    assert "recommended_team" in (result.rationale or "")


def test_domain_contract_no_cuando_degrada_a_heuristic_fallback() -> None:
    result = domain_contract_and_strategy(
        outputs=_valid_outputs(strategy="heuristic_fallback"),
        expectations=_expectations(),
    )

    assert result.value == "no"
    assert "heuristic_fallback" in (result.rationale or "")


def test_domain_contract_baseline_usa_expected_strategy_inyectada() -> None:
    # El baseline reporta `heuristic_baseline`; la corrida inyecta esa estrategia.
    result = domain_contract_and_strategy(
        outputs=_valid_outputs(strategy=BASELINE_STRATEGY),
        expectations=_expectations(expected_strategy=BASELINE_STRATEGY),
    )

    assert result.value == "yes"


# ---------------------------------------------------------------------------
# 4) Juez (construcción offline, sin invocarlo)
# ---------------------------------------------------------------------------


def test_build_triage_rationale_judge_construye_sin_red() -> None:
    judge = build_triage_rationale_judge(judge_model="gemini-3.5-flash-lite")

    assert judge.name == "triage_rationale_quality"
    assert judge.model == "gemini:/gemini-3.5-flash-lite"
    assert "{{ inputs }}" in judge.instructions
    assert "{{ outputs }}" in judge.instructions
    assert "{{ expectations }}" in judge.instructions


def test_build_triage_rationale_judge_respeta_variable_de_entorno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-3-flash-preview")
    judge = build_triage_rationale_judge()

    assert judge.model == "gemini:/gemini-3-flash-preview"


# ---------------------------------------------------------------------------
# 5) Runner: proyección por corrida y aislamiento del dataset dorado
# ---------------------------------------------------------------------------


def test_experimento_y_estrategias_tienen_valores_esperados() -> None:
    assert EXPERIMENT_NAME == "incidentops-triage-evals"
    assert BASELINE_STRATEGY == "heuristic_baseline"
    assert AGENT_STRATEGY == "langgraph_agent"


def test_project_for_run_inyecta_estrategia_sin_mutar_el_dataset_dorado() -> None:
    rows = _load_golden_rows()
    snapshot = copy.deepcopy(rows)

    baseline = _project_for_run(rows, expected_strategy=BASELINE_STRATEGY)
    agent = _project_for_run(rows, expected_strategy=AGENT_STRATEGY)

    # Dataset original intacto: ni se muta ni se le inyecta `expected_strategy`.
    assert rows == snapshot
    assert all("expected_strategy" not in row["expectations"] for row in rows)

    for i in range(len(rows)):
        assert baseline[i]["expectations"]["expected_strategy"] == BASELINE_STRATEGY
        assert agent[i]["expectations"]["expected_strategy"] == AGENT_STRATEGY
        # Severidad y equipo esperados se preservan en ambas proyecciones.
        assert baseline[i]["expectations"]["severity"] == rows[i]["expectations"]["severity"]
        assert agent[i]["expectations"]["recommended_team"] == rows[i]["expectations"]["recommended_team"]
        # La clave original del dataset se conserva para trazabilidad.
        assert baseline[i]["expectations"]["expected_agent_strategy"] == "langgraph_agent"

    # Copias independientes: mutar una no afecta a la otra ni al original.
    baseline[0]["expectations"]["severity"] = "MUTANTE"
    assert agent[0]["expectations"]["severity"] != "MUTANTE"
    assert rows[0]["expectations"]["severity"] != "MUTANTE"


def test_build_scorers_incluye_o_excluye_el_juez_segun_skip_judge() -> None:
    con_juez = build_scorers(skip_judge=False)
    sin_juez = build_scorers(skip_judge=True)

    # Con juez: los tres deterministas + el juez envuelto.
    assert len(con_juez) == 4
    assert len(sin_juez) == 3

    nombres_sin = {getattr(s, "name", None) for s in sin_juez}
    assert nombres_sin == {
        "severity_exact_match",
        "team_exact_match",
        "domain_contract_and_strategy",
    }

    nombres_con = {getattr(s, "name", None) for s in con_juez}
    assert "triage_rationale_quality" in nombres_con
