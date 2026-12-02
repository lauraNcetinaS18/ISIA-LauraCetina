"""Pruebas BDD de aceptación para `specs/003-incident-lifecycle-sla`."""

import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import src.application.services as servicios
from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import app as cli_app
from src.adapters.outbound.factory import get_incident_repository
from src.domain.models import Incident

AHORA = datetime(2026, 11, 9, 9, 0)
PATRON_ID = re.compile(r"^INC-[0-9a-f]{8}$")
TEXTO_PAGOS = "HTTP 502 Bad Gateway en pasarela de pagos"
CLAVE_PAGOS = "payments-gateway:http-502-outage"

ORDEN_CREADO = [
    "incident_id",
    "title",
    "component",
    "severity",
    "recommended_team",
    "rationale",
    "duplicate_group_key",
    "status",
    "created_at",
    "is_duplicate",
    "duplicate_of",
    "triage_strategy",
    "similar_incident_ids",
]

ORDEN_SLA = [
    "incident_id",
    "severity",
    "elapsed_minutes",
    "allowed_minutes",
    "remaining_minutes",
    "is_breached",
    "requires_escalation",
]


class RelojFijo(datetime):
    @classmethod
    def now(cls, tz=None):
        return AHORA


@pytest.fixture
def reloj_fijo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(servicios, "datetime", RelojFijo)


def _url(tmp_path: Path, name: str) -> str:
    return f"sqlite:///{tmp_path.joinpath(name).as_posix()}"


def _configurar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> str:
    url = _url(tmp_path, name)
    monkeypatch.setenv("DATABASE_URL", url)
    return url


def _sembrar(*incidentes: Incident) -> None:
    repository = get_incident_repository()
    for incidente in incidentes:
        repository.save_incident(incidente, incidente.duplicate_group_key)
    repository.close()


def _payload(**extra: object) -> dict[str, object]:
    datos: dict[str, object] = {"title": "Fallo pasarela", "raw_text": TEXTO_PAGOS}
    datos.update(extra)
    return datos


def _incidente_p2(incident_id: str = "INC-44444444") -> Incident:
    return Incident(
        incident_id=incident_id,
        title="Latencia en reportes",
        component="reporting-api",
        severity="P2",
        status="OPEN",
        created_at=datetime(2026, 11, 6, 17, 0),
        raw_text="latencia alta en reportes",
        recommended_team="Backend-Core",
        duplicate_group_key="reporting-api:latency-high",
    )


def test_bdd_crear_incidente_sin_duplicado(
    cliente_h003: TestClient, reloj_fijo: None
) -> None:
    respuesta = cliente_h003.post("/api/v1/incidents", json=_payload())

    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert list(cuerpo) == ORDEN_CREADO
    assert PATRON_ID.fullmatch(cuerpo["incident_id"])
    assert cuerpo == {
        "incident_id": cuerpo["incident_id"],
        "title": "Fallo pasarela",
        "component": "payments-gateway",
        "severity": "P0",
        "recommended_team": "Backend-Core",
        "rationale": cuerpo["rationale"],
        "duplicate_group_key": CLAVE_PAGOS,
        "status": "OPEN",
        "created_at": AHORA.isoformat(),
        "is_duplicate": False,
        "duplicate_of": [],
        "triage_strategy": "heuristic_fallback",
        "similar_incident_ids": [],
    }
    assert cuerpo["rationale"]


def test_bdd_crear_detecta_duplicado_abierto(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(
        Incident(
            incident_id="INC-11111111",
            title="Incidente previo",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=datetime(2026, 11, 9, 8, 0),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        )
    )

    respuesta = cliente_h003.post("/api/v1/incidents", json=_payload())

    assert respuesta.status_code == 201
    assert respuesta.json()["is_duplicate"] is True
    assert respuesta.json()["duplicate_of"] == ["INC-11111111"]


def test_bdd_duplicado_ignora_resuelto_y_conserva_escalado(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(
        Incident(
            incident_id="INC-22222222",
            title="Resuelto",
            component="payments-gateway",
            severity="P0",
            status="RESOLVED",
            created_at=datetime(2026, 11, 9, 7, 0),
            resolved_at=datetime(2026, 11, 9, 7, 30),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        ),
        Incident(
            incident_id="INC-33333333",
            title="Escalado",
            component="payments-gateway",
            severity="P0",
            status="ESCALATION_REQUIRED",
            created_at=datetime(2026, 11, 9, 7, 45),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        ),
    )

    respuesta = cliente_h003.post("/api/v1/incidents", json=_payload())

    assert respuesta.status_code == 201
    assert respuesta.json()["duplicate_of"] == ["INC-33333333"]


def test_bdd_duplicados_se_ordenan_por_identificador(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(
        Incident(
            incident_id="INC-99999999",
            title="Abierto",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=datetime(2026, 11, 9, 8, 0),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        ),
        Incident(
            incident_id="INC-00000001",
            title="En progreso",
            component="payments-gateway",
            severity="P0",
            status="IN_PROGRESS",
            created_at=datetime(2026, 11, 9, 8, 30),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        ),
    )

    respuesta = cliente_h003.post("/api/v1/incidents", json=_payload())

    assert respuesta.json()["duplicate_of"] == ["INC-00000001", "INC-99999999"]


def test_bdd_duplicado_requiere_clave_exacta(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(
        Incident(
            incident_id="INC-77777777",
            title="Otra clave",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=datetime(2026, 11, 9, 8, 0),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key="payments-gateway:otra-clave",
        )
    )

    respuesta = cliente_h003.post("/api/v1/incidents", json=_payload())

    assert respuesta.json()["is_duplicate"] is False
    assert respuesta.json()["duplicate_of"] == []


@pytest.mark.parametrize("campo", ["title", "raw_text"])
def test_bdd_rechaza_campos_vacios_sin_persistir(
    cliente_h003: TestClient, campo: str
) -> None:
    datos = _payload()
    datos[campo] = "   "

    respuesta = cliente_h003.post("/api/v1/incidents", json=datos)

    assert respuesta.status_code == 422
    assert cliente_h003.get("/api/v1/incidents/summary").json()["total_active"] == 0


def test_bdd_rechaza_identificador_con_formato_invalido(
    cliente_h003: TestClient,
) -> None:
    respuesta = cliente_h003.post(
        "/api/v1/incidents", json=_payload(incident_id="INC-XYZ")
    )

    assert respuesta.status_code == 422


def test_bdd_rechaza_created_at_aware(cliente_h003: TestClient) -> None:
    respuesta = cliente_h003.post(
        "/api/v1/incidents",
        json=_payload(created_at="2026-11-09T09:00:00+00:00"),
    )

    assert respuesta.status_code == 422


def test_bdd_rechaza_identificador_duplicado(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(
        Incident(
            incident_id="INC-a1b2c3d4",
            title="Existente",
            component="payments-gateway",
            severity="P0",
            status="OPEN",
            created_at=datetime(2026, 11, 9, 8, 0),
            raw_text=TEXTO_PAGOS,
            duplicate_group_key=CLAVE_PAGOS,
        )
    )

    respuesta = cliente_h003.post(
        "/api/v1/incidents", json=_payload(incident_id="INC-a1b2c3d4")
    )

    assert respuesta.status_code == 422


def test_bdd_conserva_status_proporcionado(cliente_h003: TestClient) -> None:
    respuesta = cliente_h003.post(
        "/api/v1/incidents", json=_payload(status="IN_PROGRESS")
    )

    assert respuesta.status_code == 201
    assert respuesta.json()["status"] == "IN_PROGRESS"


def test_bdd_rechaza_status_invalido(cliente_h003: TestClient) -> None:
    respuesta = cliente_h003.post(
        "/api/v1/incidents", json=_payload(status="CERRADO")
    )

    assert respuesta.status_code == 422


def test_bdd_sla_respeta_horario_habil(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(_incidente_p2())

    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-44444444/sla",
        params={"reference_time": "2026-11-09T09:00:00"},
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert list(cuerpo) == ORDEN_SLA
    assert cuerpo == {
        "incident_id": "INC-44444444",
        "severity": "P2",
        "elapsed_minutes": 120,
        "allowed_minutes": 480,
        "remaining_minutes": 360,
        "is_breached": False,
        "requires_escalation": False,
    }


def test_bdd_sla_reference_time_igual_a_creacion(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(_incidente_p2())

    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-44444444/sla",
        params={"reference_time": "2026-11-06T17:00:00"},
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["elapsed_minutes"] == 0
    assert cuerpo["remaining_minutes"] == 480
    assert cuerpo["is_breached"] is False
    assert cuerpo["requires_escalation"] is False


def test_bdd_sla_incidente_inexistente(cliente_h003: TestClient) -> None:
    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-99999999/sla",
        params={"reference_time": "2026-11-09T09:00:00"},
    )

    assert respuesta.status_code == 404


def test_bdd_sla_rechaza_referencia_anterior_a_creacion(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(_incidente_p2())

    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-44444444/sla",
        params={"reference_time": "2026-11-06T16:00:00"},
    )

    assert respuesta.status_code == 422


def test_bdd_sla_usa_ahora_si_omite_reference_time(
    entorno_h003: str, cliente_h003: TestClient, reloj_fijo: None
) -> None:
    _sembrar(_incidente_p2())

    respuesta = cliente_h003.get("/api/v1/incidents/INC-44444444/sla")

    assert respuesta.status_code == 200
    assert respuesta.json()["elapsed_minutes"] == 120


def test_bdd_sla_escala_al_75_sin_incumplir(
    entorno_h003: str, cliente_h003: TestClient
) -> None:
    _sembrar(_incidente_p2("INC-55555555"))

    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-55555555/sla",
        params={"reference_time": "2026-11-09T13:00:00"},
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["elapsed_minutes"] == 360
    assert cuerpo["remaining_minutes"] == 120
    assert cuerpo["is_breached"] is False
    assert cuerpo["requires_escalation"] is True


@pytest.mark.parametrize(
    "reference_time", ["2026-11-09T09:00:00+00:00", "no-es-iso"]
)
def test_bdd_sla_rechaza_reference_time_invalido(
    entorno_h003: str, cliente_h003: TestClient, reference_time: str
) -> None:
    _sembrar(_incidente_p2())

    respuesta = cliente_h003.get(
        "/api/v1/incidents/INC-44444444/sla",
        params={"reference_time": reference_time},
    )

    assert respuesta.status_code == 422


def test_bdd_cli_y_rest_crean_el_mismo_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reloj_fijo: None
) -> None:
    url_http = _configurar(tmp_path, monkeypatch, "http-create.db")
    cliente = TestClient(create_app())
    datos = _payload(
        incident_id="INC-a1b2c3d4", created_at="2026-11-09T09:00:00"
    )

    respuesta_http = cliente.post("/api/v1/incidents", json=datos)

    _configurar(tmp_path, monkeypatch, "cli-create.db")
    resultado_cli = CliRunner().invoke(
        cli_app,
        [
            "create",
            "--title",
            "Fallo pasarela",
            "--raw-text",
            TEXTO_PAGOS,
            "--incident-id",
            "INC-a1b2c3d4",
            "--created-at",
            "2026-11-09T09:00:00",
        ],
    )

    assert respuesta_http.status_code == 201
    assert resultado_cli.exit_code == 0
    assert json.loads(resultado_cli.output) == respuesta_http.json()
    assert url_http != ""


def test_bdd_cli_y_rest_evaluan_el_mismo_sla(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configurar(tmp_path, monkeypatch, "paridad-sla.db")
    _sembrar(_incidente_p2())
    cliente = TestClient(create_app())

    respuesta_http = cliente.get(
        "/api/v1/incidents/INC-44444444/sla",
        params={"reference_time": "2026-11-09T09:00:00"},
    )
    resultado_cli = CliRunner().invoke(
        cli_app,
        [
            "sla",
            "--incident-id",
            "INC-44444444",
            "--reference-time",
            "2026-11-09T09:00:00",
        ],
    )

    assert respuesta_http.status_code == 200
    assert resultado_cli.exit_code == 0
    assert json.loads(resultado_cli.output) == respuesta_http.json()


def test_bdd_cli_sla_omite_reference_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reloj_fijo: None
) -> None:
    _configurar(tmp_path, monkeypatch, "cli-ahora.db")
    _sembrar(_incidente_p2())
    cliente = TestClient(create_app())

    respuesta_http = cliente.get("/api/v1/incidents/INC-44444444/sla")
    resultado_cli = CliRunner().invoke(
        cli_app, ["sla", "--incident-id", "INC-44444444"]
    )

    assert resultado_cli.exit_code == 0
    assert json.loads(resultado_cli.output) == respuesta_http.json()


def test_bdd_cli_devuelve_1_ante_datos_invalidos(
    entorno_h003: str, reloj_fijo: None
) -> None:
    _sembrar(_incidente_p2())
    runner = CliRunner()
    casos = [
        ["create", "--raw-text", TEXTO_PAGOS],
        ["create", "--title", "Fallo pasarela"],
        [
            "create",
            "--title",
            "Fallo pasarela",
            "--raw-text",
            TEXTO_PAGOS,
            "--incident-id",
            "INC-XYZ",
        ],
        [
            "create",
            "--title",
            "Fallo pasarela",
            "--raw-text",
            TEXTO_PAGOS,
            "--status",
            "CERRADO",
        ],
        [
            "create",
            "--title",
            "Fallo pasarela",
            "--raw-text",
            TEXTO_PAGOS,
            "--status",
            "",
        ],
        [
            "create",
            "--title",
            "Fallo pasarela",
            "--raw-text",
            TEXTO_PAGOS,
            "--incident-id",
            "INC-44444444",
        ],
        ["sla", "--incident-id", "INC-99999999"],
        [
            "sla",
            "--incident-id",
            "INC-44444444",
            "--reference-time",
            "no-es-iso",
        ],
        [
            "sla",
            "--incident-id",
            "INC-44444444",
            "--reference-time",
            "2026-11-06T16:00:00",
        ],
        [
            "sla",
            "--incident-id",
            "INC-44444444",
            "--reference-time",
            "2026-11-09T09:00:00+00:00",
        ],
    ]

    for argumentos in casos:
        resultado = runner.invoke(cli_app, argumentos)
        assert resultado.exit_code == 1, (argumentos, resultado.output)
        assert "Error:" in resultado.output


def test_bdd_cli_triage_y_summary_devuelven_1_ante_errores(
    entorno_h003: str,
) -> None:
    runner = CliRunner()
    casos = [
        ["triage", "--incident-id", "INC-a1b2c3d4", "--raw-text", "   "],
        ["summary", "--reference-time", "no-es-iso"],
        ["summary", "--component", ""],
    ]

    for argumentos in casos:
        resultado = runner.invoke(cli_app, argumentos)
        assert resultado.exit_code == 1, (argumentos, resultado.output)
        assert "Error:" in resultado.output
