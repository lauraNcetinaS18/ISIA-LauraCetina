"""Fixtures compartidas para las pruebas de aceptación."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app


@pytest.fixture(autouse=True)
def _suite_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Garantiza que la suite corra 100% offline y determinista.

    Elimina toda credencial de Gemini del entorno para que la fábrica inyecte el
    clasificador y el detector deterministas en lugar de intentar llamadas reales al
    LLM. Las pruebas del agente inyectan dobles/LLM falso explícitamente y no dependen
    de estas variables.
    """
    for var in (
        "GEMINI_API_KEY",
        "GOOGLE_GENERATIVE_AI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def cli_runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def entorno_h003(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path.joinpath('h003.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    return url


@pytest.fixture
def cliente_h003(entorno_h003: str) -> TestClient:
    return TestClient(create_app())
