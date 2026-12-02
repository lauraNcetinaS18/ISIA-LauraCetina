"""Puertos de aplicación de IncidentOps."""

from typing import Protocol, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)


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


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Contrato de búsqueda semántica de incidentes por similitud de embeddings.

    Lo implementa un adaptador outbound (p. ej. PostgreSQL + pgvector). El dominio y
    la aplicación no conocen el motor vectorial ni el proveedor de embeddings.
    """

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Calcula el embedding del incidente y lo indexa (upsert) para búsquedas."""
        ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Devuelve los incidentes más cercanos a `query_text` por similitud coseno.

        Filtra por estados abiertos cuando `only_open=True`, excluye
        `exclude_incident_id` y descarta coincidencias con puntaje inferior a
        `min_similarity`. El orden es por `similarity_score` descendente.
        """
        ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Contrato de detección de duplicados abiertos de un incidente recién creado.

    Una implementación puede ser puramente heurística (igualdad de
    `duplicate_group_key`) o agéntica (recuperación semántica + verificación con LLM
    y fallback determinista). `IncidentService.create_incident` lo consume si está
    inyectado; si no, conserva el comportamiento de la Semana 2.
    """

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Decide si el incidente duplica a otros abiertos y explica la estrategia."""
        ...


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Contrato de clasificación de triaje consumido por `IncidentService`.

    Lo implementan un clasificador determinista (`RuleBasedTriageClassifier`) y un
    agente de IA (`LangGraphTriageAgent`), ambos en `src/adapters/outbound/`. Devuelven
    el mismo `TriageResult`, con `strategy` indicando el camino usado
    (`heuristic`, `langgraph_agent` o `heuristic_fallback`) y `similar_incident_ids`
    con hasta 3 incidentes históricos de referencia. El dominio y la aplicación no
    importan LangGraph ni SDKs de LLM.
    """

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica el reporte y devuelve severidad, componente, equipo y metadatos."""
        ...
