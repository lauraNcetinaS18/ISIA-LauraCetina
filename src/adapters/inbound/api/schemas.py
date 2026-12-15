"""Esquemas Pydantic del adaptador REST."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from src.domain.models import IncidentStatus, SeverityLevel, TeamName


class HealthResponse(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["connected", "unavailable"]


# V4 (OWASP API4 — Unrestricted Resource Consumption): límites estrictos de entrada.
MAX_INCIDENT_ID = 64
MAX_TITLE = 200
MAX_RAW_TEXT = 4000


class TriageRequest(BaseModel):
    incident_id: str = Field(min_length=1, max_length=MAX_INCIDENT_ID)
    raw_text: str = Field(min_length=1, max_length=MAX_RAW_TEXT)

    @field_validator("incident_id", "raw_text")
    @classmethod
    def no_vacio(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("El campo no puede contener solo espacios en blanco")
        return value


class TriageResponse(BaseModel):
    incident_id: str
    severity: SeverityLevel
    component: str
    recommended_team: TeamName
    rationale: str
    duplicate_group_key: str
    strategy: str = "heuristic"
    similar_incident_ids: list[str] = []


class CreateIncidentRequest(BaseModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    raw_text: str = Field(min_length=1, max_length=MAX_RAW_TEXT)
    incident_id: str | None = Field(
        default=None, max_length=MAX_INCIDENT_ID, pattern=r"^INC-[0-9a-f]{8}$"
    )
    created_at: datetime | None = None
    status: IncidentStatus = "OPEN"

    @field_validator("title", "raw_text")
    @classmethod
    def no_vacio(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("El campo no puede contener solo espacios en blanco")
        return value


class IncidentCreatedResponse(BaseModel):
    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    recommended_team: TeamName
    rationale: str
    duplicate_group_key: str
    status: IncidentStatus
    created_at: datetime
    is_duplicate: bool
    duplicate_of: list[str]
    triage_strategy: str = "heuristic"
    similar_incident_ids: list[str] = []


class SLAEvaluationResponse(BaseModel):
    incident_id: str
    severity: SeverityLevel
    elapsed_minutes: int = Field(ge=0)
    allowed_minutes: int = Field(gt=0)
    remaining_minutes: int
    is_breached: bool
    requires_escalation: bool


class ActiveIncidentItem(BaseModel):
    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    status: IncidentStatus
    elapsed_minutes: int = Field(ge=0)
    is_breached: bool
    requires_escalation: bool

    @field_validator("status")
    @classmethod
    def solo_activos(cls, value: IncidentStatus) -> IncidentStatus:
        if value not in ("OPEN", "IN_PROGRESS"):
            raise ValueError("El resumen solo admite incidentes OPEN o IN_PROGRESS")
        return value


class ActiveIncidentsSummaryResponse(BaseModel):
    total_active: int = Field(ge=0)
    breached_count: int = Field(ge=0)
    incidents: list[ActiveIncidentItem]

    @model_validator(mode="after")
    def validar_totales(self) -> "ActiveIncidentsSummaryResponse":
        if self.total_active != len(self.incidents):
            raise ValueError("total_active no coincide con incidents")
        if self.breached_count > self.total_active:
            raise ValueError("breached_count no puede superar total_active")
        return self
