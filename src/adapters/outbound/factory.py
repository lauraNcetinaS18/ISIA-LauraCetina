"""Selección del adaptador outbound activo según `DATABASE_URL`."""

import os
from typing import TYPE_CHECKING

from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentRepositoryPort

if TYPE_CHECKING:
    from src.application.services import IncidentService

DEFAULT_DATABASE_URL = "sqlite:///:memory:"


def create_repository(database_url: str | None) -> IncidentRepositoryPort:
    """Selecciona el adaptador según `database_url` (único punto de selección).

    - `None` (variable ausente): SQLite en memoria para desarrollo y pruebas.
    - `sqlite:///...`: SQLite de la biblioteca estándar.
    - `postgresql://...`: PostgreSQL mediante `psycopg`.
    - Cadena vacía o esquema no admitido: `ValueError` de configuración explícito.
    """
    if database_url is None:
        return SQLiteIncidentRepository(DEFAULT_DATABASE_URL)
    if database_url == "":
        raise ValueError(
            "DATABASE_URL vacía no es válida; omite la variable para usar SQLite "
            "en memoria o indica un esquema sqlite:/// o postgresql://"
        )
    if database_url.startswith("sqlite:///"):
        return SQLiteIncidentRepository(database_url)
    if database_url.startswith("postgresql://"):
        return PostgresIncidentRepository(database_url)
    raise ValueError(
        f"Esquema de DATABASE_URL no admitido: {database_url!r}; "
        "solo se aceptan sqlite:/// y postgresql://"
    )


def get_incident_repository() -> IncidentRepositoryPort:
    """Lee `DATABASE_URL` del entorno y delega en `create_repository`.

    Distingue la ausencia total de la variable (SQLite en memoria) de una cadena
    vacía (configuración inválida).
    """
    database_url = os.environ.get("DATABASE_URL")
    return create_repository(database_url)


def create_incident_service() -> "IncidentService":
    """Construye `IncidentService` con los adaptadores adecuados al entorno.

    - Repositorio: según `DATABASE_URL` (SQLite o PostgreSQL).
    - Si `DATABASE_URL` apunta a PostgreSQL y existe `GEMINI_API_KEY`, conecta el
      store semántico pgvector y el agente LangGraph de duplicados.
    - En cualquier otro caso (SQLite, o sin clave Gemini) usa solo el detector
      heurístico determinista y no indexa embeddings, preservando el comportamiento
      de la Semana 2.
    """
    from src.adapters.outbound.observability import configure_mlflow_tracing
    from src.application.services import IncidentService

    # Trazabilidad opt-in (no-op con MLFLOW_TRACING_ENABLED=false): habilita trazas
    # en peticiones reales por FastAPI, CLI o MCP sin afectar pruebas offline ni CI.
    configure_mlflow_tracing()

    database_url = os.environ.get("DATABASE_URL")
    repository = create_repository(database_url)

    es_postgres = bool(database_url) and database_url.startswith("postgresql://")
    tiene_gemini = bool(os.environ.get("GEMINI_API_KEY"))

    from src.adapters.outbound.langgraph_triage_agent import LangGraphTriageAgent

    if es_postgres and tiene_gemini:
        from src.adapters.outbound.langgraph_duplicate_detector import (
            LangGraphDuplicateDetector,
        )
        from src.adapters.outbound.pgvector_semantic_store import (
            PgVectorIncidentSemanticStore,
        )

        semantic_store = PgVectorIncidentSemanticStore(database_url)
        detector = LangGraphDuplicateDetector(semantic_store, repository)
        triage_classifier = LangGraphTriageAgent(semantic_store=semantic_store)
        return IncidentService(
            repository=repository,
            semantic_store=semantic_store,
            duplicate_detector=detector,
            triage_classifier=triage_classifier,
        )

    from src.adapters.outbound.langgraph_duplicate_detector import (
        HeuristicDuplicateDetector,
    )

    # Con Gemini pero sin PostgreSQL, el agente aporta razonamiento LLM sin memoria
    # semántica. Sin Gemini, se inyecta igualmente `LangGraphTriageAgent`: su grafo
    # enruta directo al nodo de respaldo y marca `strategy="heuristic_fallback"`,
    # evidenciando la degradación determinista (en vez de usar el baseline a secas).
    triage_classifier = LangGraphTriageAgent(semantic_store=None)
    return IncidentService(
        repository=repository,
        semantic_store=None,
        duplicate_detector=HeuristicDuplicateDetector(repository),
        triage_classifier=triage_classifier,
    )
