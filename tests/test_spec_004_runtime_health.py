"""Pruebas BDD de la feature 004: salud de conectividad, fábrica y runtime.

Cubre los escenarios de `specs/004-postgres-container-runtime/spec.md`:
- US1: `GET /health` 200/503 y propagación de errores ajenos a la conectividad.
- US2: comando CLI `health` con JSON por stdout, diagnóstico por stderr y exit 0/1.
- US3: `create_repository()` según `DATABASE_URL` y contrato de `IncidentRepositoryPort`
  parametrizado para SQLite y PostgreSQL opt-in (`TEST_POSTGRES_URL`).
- US4: estructura de `Dockerfile`, `.dockerignore` y `docker-compose.yml`.

La suite completa corre con SQLite en memoria, sin Docker ni servidor PostgreSQL.
"""

import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import app as cli_app
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentRepositoryPort, RepositoryUnavailableError
from src.application.services import IncidentService
from src.domain.models import Incident

RAIZ = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# Dobles de prueba compartidos
# --------------------------------------------------------------------------- #


class RepositorioSaludFalso:
    """Doble que devuelve un valor booleano fijo o una secuencia en `check_health`."""

    def __init__(self, salud: bool | list[bool] = True) -> None:
        self._secuencia = salud if isinstance(salud, list) else None
        self._valor = salud if isinstance(salud, bool) else True

    def check_health(self) -> bool:
        if self._secuencia is not None:
            return self._secuencia.pop(0)
        return self._valor

    # Métodos del puerto no ejercitados en estas pruebas de salud.
    def save_incident(self, incident, duplicate_group_key=None) -> None: ...
    def get_incident(self, incident_id):  # noqa: ANN001
        return None

    def find_open_duplicates(self, duplicate_group_key):  # noqa: ANN001
        return []

    def list_active_incidents(self, component_filter=None):  # noqa: ANN001
        return []


class RepositorioSaludConError:
    """Doble que lanza una excepción al comprobar la salud."""

    def __init__(self, excepcion: Exception) -> None:
        self._excepcion = excepcion

    def check_health(self) -> bool:
        raise self._excepcion

    def save_incident(self, incident, duplicate_group_key=None) -> None: ...
    def get_incident(self, incident_id):  # noqa: ANN001
        return None

    def find_open_duplicates(self, duplicate_group_key):  # noqa: ANN001
        return []

    def list_active_incidents(self, component_filter=None):  # noqa: ANN001
        return []


# --------------------------------------------------------------------------- #
# Foundational: caso de uso de salud (T006)
# --------------------------------------------------------------------------- #


def test_check_health_true_es_disponible() -> None:
    servicio = IncidentService(RepositorioSaludFalso(True))
    assert servicio.check_health() == {"status": "ok", "database": "connected"}


def test_check_health_false_es_no_disponible() -> None:
    servicio = IncidentService(RepositorioSaludFalso(False))
    assert servicio.check_health() == {"status": "error", "database": "unavailable"}


def test_check_health_error_de_conectividad_es_no_disponible() -> None:
    servicio = IncidentService(
        RepositorioSaludConError(RepositoryUnavailableError("sin conexión"))
    )
    assert servicio.check_health() == {"status": "error", "database": "unavailable"}


def test_check_health_error_ajeno_se_propaga() -> None:
    servicio = IncidentService(RepositorioSaludConError(RuntimeError("bug ajeno")))
    with pytest.raises(RuntimeError, match="bug ajeno"):
        servicio.check_health()


# --------------------------------------------------------------------------- #
# US1: GET /health por HTTP
# --------------------------------------------------------------------------- #


def test_bdd_health_http_200_con_sqlite_en_memoria() -> None:
    cliente = TestClient(create_app(SQLiteIncidentRepository("sqlite:///:memory:")))
    respuesta = cliente.get("/health")
    assert respuesta.status_code == 200
    assert respuesta.json() == {"status": "ok", "database": "connected"}


def test_bdd_health_http_503_cuando_check_health_es_false() -> None:
    cliente = TestClient(create_app(RepositorioSaludFalso(False)))
    respuesta = cliente.get("/health")
    assert respuesta.status_code == 503
    assert respuesta.json() == {"status": "error", "database": "unavailable"}


def test_bdd_health_http_503_ante_error_de_conectividad() -> None:
    doble = RepositorioSaludConError(RepositoryUnavailableError("timeout 5s"))
    cliente = TestClient(create_app(doble))
    respuesta = cliente.get("/health")
    assert respuesta.status_code == 503
    assert respuesta.json() == {"status": "error", "database": "unavailable"}


def test_bdd_health_http_refleja_cambio_de_disponibilidad() -> None:
    cliente = TestClient(create_app(RepositorioSaludFalso([True, False])))
    assert cliente.get("/health").status_code == 200
    assert cliente.get("/health").status_code == 503


def test_bdd_health_http_500_ante_error_ajeno_no_se_enmascara() -> None:
    doble = RepositorioSaludConError(RuntimeError("fallo no relacionado"))
    cliente = TestClient(create_app(doble), raise_server_exceptions=False)
    respuesta = cliente.get("/health")
    assert respuesta.status_code == 500


# --------------------------------------------------------------------------- #
# US2: comando CLI health
# --------------------------------------------------------------------------- #


def _runner() -> CliRunner:
    return CliRunner()


def test_bdd_cli_health_exito_con_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    resultado = _runner().invoke(cli_app, ["health"])
    assert resultado.exit_code == 0
    assert json.loads(resultado.stdout) == {
        "status": "ok",
        "database": "connected",
    }
    assert resultado.stderr == ""


def test_bdd_cli_health_fallo_emite_json_y_stderr_exit_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.adapters.inbound.cli.get_incident_repository",
        lambda: RepositorioSaludFalso(False),
    )
    resultado = _runner().invoke(cli_app, ["health"])
    assert resultado.exit_code == 1
    assert json.loads(resultado.stdout) == {
        "status": "error",
        "database": "unavailable",
    }
    assert "Error" in resultado.stderr


def test_bdd_cli_health_error_de_conectividad_exit_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.adapters.inbound.cli.get_incident_repository",
        lambda: RepositorioSaludConError(RepositoryUnavailableError("sin db")),
    )
    resultado = _runner().invoke(cli_app, ["health"])
    assert resultado.exit_code == 1
    assert json.loads(resultado.stdout)["database"] == "unavailable"


def test_bdd_cli_health_error_ajeno_no_se_enmascara(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.adapters.inbound.cli.get_incident_repository",
        lambda: RepositorioSaludConError(RuntimeError("bug ajeno")),
    )
    resultado = _runner().invoke(cli_app, ["health"])
    assert resultado.exit_code != 0
    assert isinstance(resultado.exception, RuntimeError)


# --------------------------------------------------------------------------- #
# US3: selección de motor por create_repository
# --------------------------------------------------------------------------- #


def test_bdd_factory_ausencia_usa_sqlite_en_memoria() -> None:
    repo = create_repository(None)
    assert isinstance(repo, SQLiteIncidentRepository)
    assert repo.database_url == "sqlite:///:memory:"


def test_bdd_factory_sqlite_url_selecciona_sqlite() -> None:
    repo = create_repository("sqlite:///:memory:")
    assert isinstance(repo, SQLiteIncidentRepository)


def test_bdd_factory_postgres_url_selecciona_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    creados: list[str] = []

    class PostgresDoble:
        def __init__(self, database_url: str) -> None:
            creados.append(database_url)

    monkeypatch.setattr(
        "src.adapters.outbound.factory.PostgresIncidentRepository", PostgresDoble
    )
    repo = create_repository("postgresql://user:pass@db:5432/incidentops")
    assert isinstance(repo, PostgresDoble)
    assert creados == ["postgresql://user:pass@db:5432/incidentops"]


def test_bdd_factory_cadena_vacia_falla() -> None:
    with pytest.raises(ValueError, match="vac"):
        create_repository("")


def test_bdd_factory_esquema_no_admitido_falla() -> None:
    with pytest.raises(ValueError, match="no admitido"):
        create_repository("mysql://user:pass@host/db")


# --------------------------------------------------------------------------- #
# US3: contrato de IncidentRepositoryPort parametrizado (SQLite + PostgreSQL opt-in)
# --------------------------------------------------------------------------- #


def _incidente(incident_id: str, status: str, clave: str, minuto: int) -> Incident:
    return Incident(
        incident_id=incident_id,
        title=f"Incidente {incident_id}",
        component="payments-gateway",
        severity="P2",
        status=status,  # type: ignore[arg-type]
        created_at=datetime(2026, 11, 6, 12, minuto, 0),
        resolved_at=None,
        raw_text="texto de prueba",
        recommended_team="Backend-Core",
        duplicate_group_key=clave,
    )


def _repositorios_contrato() -> list[IncidentRepositoryPort]:
    repos: list[IncidentRepositoryPort] = [
        SQLiteIncidentRepository("sqlite:///:memory:")
    ]
    url_pg = os.environ.get("TEST_POSTGRES_URL")
    if url_pg:
        from src.adapters.outbound.postgres_repository import (
            PostgresIncidentRepository,
        )

        candidato = PostgresIncidentRepository(url_pg)
        try:
            candidato.check_health()
        except RepositoryUnavailableError:
            pytest.skip("TEST_POSTGRES_URL definido pero el servidor no responde")
        repos.append(candidato)
    return repos


@pytest.fixture(params=_repositorios_contrato(), ids=lambda r: type(r).__name__)
def repositorio(request: pytest.FixtureRequest) -> IncidentRepositoryPort:
    return request.param


def test_contrato_check_health_true(repositorio: IncidentRepositoryPort) -> None:
    assert repositorio.check_health() is True


def test_contrato_save_y_get_con_paridad_temporal(
    repositorio: IncidentRepositoryPort,
) -> None:
    incidente = _incidente("INC-aaaa0001", "OPEN", "payments-gateway:http-502", 0)
    repositorio.save_incident(incidente, incidente.duplicate_group_key)
    recuperado = repositorio.get_incident("INC-aaaa0001")
    assert recuperado is not None
    assert recuperado.created_at.isoformat() == incidente.created_at.isoformat()
    assert recuperado.recommended_team == "Backend-Core"


def test_contrato_find_open_duplicates_excluye_resueltos(
    repositorio: IncidentRepositoryPort,
) -> None:
    clave = "payments-gateway:http-502"
    repositorio.save_incident(_incidente("INC-bbbb0002", "OPEN", clave, 1), clave)
    repositorio.save_incident(_incidente("INC-bbbb0001", "RESOLVED", clave, 2), clave)
    repositorio.save_incident(
        _incidente("INC-bbbb0003", "ESCALATION_REQUIRED", clave, 3), clave
    )
    abiertos = repositorio.find_open_duplicates(clave)
    ids = [inc.incident_id for inc in abiertos]
    assert "INC-bbbb0001" not in ids
    assert ids == sorted(ids)
    assert {"INC-bbbb0002", "INC-bbbb0003"}.issubset(set(ids))


def test_contrato_list_active_orden_determinista(
    repositorio: IncidentRepositoryPort,
) -> None:
    repositorio.save_incident(_incidente("INC-cccc0002", "OPEN", "k:c2", 20), "k:c2")
    repositorio.save_incident(_incidente("INC-cccc0001", "OPEN", "k:c1", 10), "k:c1")
    activos = repositorio.list_active_incidents("payments-gateway")
    minutos = [inc.created_at for inc in activos]
    assert minutos == sorted(minutos)


# --------------------------------------------------------------------------- #
# US4: estructura de los archivos de contenedores
# --------------------------------------------------------------------------- #


def test_bdd_dockerfile_usa_python312_uv_y_copia_src_y_data() -> None:
    contenido = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12-slim" in contenido
    assert "uv sync" in contenido
    assert "COPY src/" in contenido
    assert "COPY data/" in contenido
    assert "8000" in contenido


def test_bdd_dockerignore_excluye_artefactos_y_conserva_data() -> None:
    contenido = (RAIZ / ".dockerignore").read_text(encoding="utf-8")
    for patron in (".git", ".venv", "__pycache__", ".env", "specs/", "tests/"):
        assert patron in contenido
    assert "\ndata/" not in contenido and not contenido.startswith("data/")


def test_bdd_compose_define_db_y_api_con_dependencia_de_salud() -> None:
    contenido = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
    # Semana 3: la imagen db evolucionó a pgvector/pgvector:pg16 (sigue siendo
    # PostgreSQL 16, ahora con la extensión vector para búsqueda semántica).
    assert "pgvector/pgvector:pg16" in contenido or "postgres:16-alpine" in contenido
    assert "pg_isready" in contenido
    assert "service_healthy" in contenido
    assert "/health" in contenido
    assert "incidentops_pgdata" in contenido
    assert "db:" in contenido and "api:" in contenido
