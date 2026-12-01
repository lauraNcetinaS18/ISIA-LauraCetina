"""Selección del adaptador outbound activo según `DATABASE_URL`."""

import os

from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentRepositoryPort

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
