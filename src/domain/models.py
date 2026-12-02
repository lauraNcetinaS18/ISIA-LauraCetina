"""Entidades de dominio y tipos de datos para IncidentOps."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Optional

SeverityLevel = Literal["P0", "P1", "P2", "P3"]
IncidentStatus = Literal["OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED", "RESOLVED"]
TeamName = Literal["Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"]


@dataclass(frozen=True)
class SimilarIncidentMatch:
    """Coincidencia de incidente similar recuperada por búsqueda semántica.

    Representa un candidato devuelto por `IncidentSemanticSearchPort.search_similar`:
    un incidente abierto cuyo texto es cercano al de la consulta según similitud
    coseno en el espacio de embeddings. Es un modelo puro de dominio: no conoce
    `pgvector`, `psycopg` ni el proveedor de embeddings.
    """

    incident_id: str
    title: str
    component: str
    status: IncidentStatus
    similarity_score: float
    snippet: str


@dataclass(frozen=True)
class DuplicateDetectionResult:
    """Resultado de la detección de duplicados abiertos de un incidente.

    Lo produce un `DuplicateDetectorPort` (heurístico o agéntico). `strategy`
    documenta qué camino decidió el resultado (p. ej. `heuristic`,
    `heuristic_fallback`, `semantic_short_circuit`, `llm_verified`) para trazabilidad,
    y `candidate_ids` lista los incidentes evaluados antes de decidir.
    """

    is_duplicate: bool
    duplicate_of: list[str]
    strategy: str
    rationale: str
    candidate_ids: list[str]


@dataclass(frozen=True)
class SLARule:
    """Define el acuerdo de nivel de servicio (SLA) para un nivel de severidad."""

    severity: SeverityLevel
    max_resolution_minutes: int
    operates_24x7: bool
    escalation_threshold_ratio: float = 0.75


@dataclass
class Incident:
    """Representa un incidente registrado en la plataforma IncidentOps."""

    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    status: IncidentStatus
    created_at: datetime
    resolved_at: Optional[datetime] = None
    raw_text: str = field(default="", compare=False)
    recommended_team: Optional[TeamName] = field(default=None, compare=False)
    duplicate_group_key: Optional[str] = field(default=None, compare=False)


@dataclass(frozen=True)
class SLAEvaluation:
    """Resultado determinista de la evaluación de SLA de un incidente."""

    incident_id: str
    severity: SeverityLevel
    elapsed_minutes: int
    allowed_minutes: int
    remaining_minutes: int
    is_breached: bool
    requires_escalation: bool


@dataclass(frozen=True)
class TriageResult:
    """Resultado estructurado producido por el clasificador de triaje con IA.

    Campos añadidos en la refactorización de la Semana 1 (Reto 1):
    - recommended_team: equipo de guardia responsable, restringido a 4 valores válidos.
    - duplicate_group_key: clave normalizada `<component>:<symptom_category>` para
      detectar incidentes duplicados del mismo problema subyacente.
    """

    incident_id: str
    severity: SeverityLevel
    component: str
    rationale: str
    recommended_team: Optional[TeamName] = None
    duplicate_group_key: Optional[str] = None
    consistency_ratio: float = 1.0
    strategy: str = "heuristic"
    similar_incident_ids: tuple[str, ...] = ()

