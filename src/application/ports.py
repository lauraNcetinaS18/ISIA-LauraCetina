"""Puertos de aplicación de IncidentOps."""

from typing import Protocol

from src.domain.models import Incident


class RepositoryUnavailableError(RuntimeError):
    """Indica un fallo de conectividad o timeout del motor de persistencia.

    Es neutral respecto al driver: los adaptadores la lanzan con `raise ... from exc`
    solo ante fallos de conexión o tiempo agotado, de modo que `IncidentService`
    pueda clasificarlos como base no disponible sin importar `sqlite3` ni `psycopg`.
    Cualquier otra excepción se propaga sin enmascararse.
    """


class IncidentRepositoryPort(Protocol):
    """Contrato de persistencia consumido por los casos de uso."""

    def save_incident(
        self, incident: Incident, duplicate_group_key: str | None = None
    ) -> None:
        """Persiste el incidente y su clave de duplicado en `incidents`."""
        ...

    def get_incident(self, incident_id: str) -> Incident | None:
        """Reconstruye el incidente con los campos ampliados o devuelve `None`."""
        ...

    def find_open_duplicates(self, duplicate_group_key: str) -> list[Incident]:
        """Devuelve OPEN/IN_PROGRESS/ESCALATION_REQUIRED con la clave exacta.

        La búsqueda usa `incidents.duplicate_group_key` y ordena por `incident_id`
        ascendente. RESOLVED se excluye siempre.
        """
        ...

    def list_active_incidents(
        self, component_filter: str | None = None
    ) -> list[Incident]:
        """Lista solo OPEN e IN_PROGRESS; el resumen de H002 no cambia."""
        ...

    def check_health(self) -> bool:
        """Ejecuta una consulta real de ida y vuelta sobre la base configurada.

        Devuelve `True` si la consulta respondió, `False` si el adaptador determina
        que no hay conectividad y lanza `RepositoryUnavailableError` ante un fallo de
        conexión o timeout que deba clasificarse como no disponible.
        """
        ...
