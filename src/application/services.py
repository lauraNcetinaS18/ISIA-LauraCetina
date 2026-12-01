"""Casos de uso compartidos de IncidentOps."""

import re
import secrets
from datetime import datetime
from typing import Any, get_args

from src.application.ports import IncidentRepositoryPort, RepositoryUnavailableError
from src.domain.models import Incident, IncidentStatus, TriageResult
from src.domain.sla_calculator import evaluate_sla_status, normalize_naive_datetime
from src.domain.triage_rules import classify_incident_report

_ID_PATTERN = re.compile(r"^INC-[0-9a-f]{8}$")
_VALID_STATUSES = frozenset(get_args(IncidentStatus))


class ValidationError(ValueError):
    """Error de validación de entrada compartido por los adaptadores."""


class IncidentNotFoundError(LookupError):
    """El identificador solicitado no existe en el repositorio."""


class IncidentService:
    """Orquesta los casos de uso de incidentes sin depender de adaptadores."""

    def __init__(self, repository: IncidentRepositoryPort | None = None) -> None:
        self._repository = repository

    def triage_incident(self, incident_id: str, raw_text: str) -> TriageResult:
        """Valida la entrada y clasifica el reporte usando el dominio."""
        if not incident_id or not incident_id.strip():
            raise ValidationError("incident_id no puede estar vacío")
        if not raw_text or not raw_text.strip():
            raise ValidationError("raw_text no puede estar vacío")
        return classify_incident_report(incident_id.strip(), raw_text)

    def create_incident(
        self,
        title: str | None,
        raw_text: str | None,
        incident_id: str | None = None,
        created_at: datetime | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Crea un incidente clasificándolo y detectando duplicados activos."""
        if self._repository is None:
            raise ValidationError("Repositorio de incidentes no configurado")
        if title is None or not title.strip():
            raise ValidationError("title no puede estar vacío")
        if raw_text is None or not raw_text.strip():
            raise ValidationError("raw_text no puede estar vacío")

        estado = "OPEN" if status is None else status
        if estado not in _VALID_STATUSES:
            raise ValidationError(f"status no válido: {estado}")

        if created_at is None:
            momento = datetime.now()
        else:
            momento = normalize_naive_datetime(created_at, "created_at")

        if incident_id is None:
            incident_id = self._generate_unique_id()
        else:
            if not _ID_PATTERN.fullmatch(incident_id):
                raise ValidationError("incident_id debe cumplir el patrón INC-[0-9a-f]{8}")
            if self._repository.get_incident(incident_id) is not None:
                raise ValidationError("incident_id ya está registrado")

        triage = classify_incident_report(incident_id, raw_text)
        clave = triage.duplicate_group_key or ""
        duplicados = sorted(
            {
                incidente.incident_id
                for incidente in self._repository.find_open_duplicates(clave)
                if incidente.incident_id != incident_id
            }
        )
        incidente = Incident(
            incident_id=incident_id,
            title=title,
            component=triage.component,
            severity=triage.severity,
            status=estado,
            created_at=momento,
            resolved_at=None,
            raw_text=raw_text,
            recommended_team=triage.recommended_team,
            duplicate_group_key=triage.duplicate_group_key,
        )
        self._repository.save_incident(incidente, triage.duplicate_group_key)

        return {
            "incident_id": incidente.incident_id,
            "title": incidente.title,
            "component": incidente.component,
            "severity": incidente.severity,
            "recommended_team": incidente.recommended_team,
            "rationale": triage.rationale,
            "duplicate_group_key": incidente.duplicate_group_key,
            "status": incidente.status,
            "created_at": incidente.created_at.isoformat(),
            "is_duplicate": bool(duplicados),
            "duplicate_of": duplicados,
        }

    def evaluate_incident_sla(
        self, incident_id: str, reference_time: datetime | None = None
    ) -> dict[str, Any]:
        """Evalúa el SLA de un incidente o falla si el identificador no existe."""
        if self._repository is None:
            raise ValidationError("Repositorio de incidentes no configurado")

        incidente = self._repository.get_incident(incident_id)
        if incidente is None:
            raise IncidentNotFoundError(f"Incidente no encontrado: {incident_id}")

        momento = reference_time if reference_time is not None else datetime.now()
        evaluacion = evaluate_sla_status(incidente, momento)

        return {
            "incident_id": evaluacion.incident_id,
            "severity": evaluacion.severity,
            "elapsed_minutes": evaluacion.elapsed_minutes,
            "allowed_minutes": evaluacion.allowed_minutes,
            "remaining_minutes": evaluacion.remaining_minutes,
            "is_breached": evaluacion.is_breached,
            "requires_escalation": evaluacion.requires_escalation,
        }

    def get_active_incidents_summary(
        self,
        component_filter: str | None = None,
        reference_time: datetime | None = None,
    ) -> dict[str, Any]:
        """Devuelve el resumen de activos usando solo reglas del dominio."""
        if self._repository is None:
            raise ValidationError("Repositorio de incidentes no configurado")

        filtro = component_filter.strip() if component_filter is not None else None
        if filtro == "":
            raise ValidationError("component no puede estar vacío")

        momento = reference_time if reference_time is not None else datetime.now()
        incidentes = self._repository.list_active_incidents(filtro)
        detalles = []

        for incidente in incidentes:
            evaluacion = evaluate_sla_status(incidente, momento)
            detalles.append(
                {
                    "incident_id": incidente.incident_id,
                    "title": incidente.title,
                    "component": incidente.component,
                    "severity": evaluacion.severity,
                    "status": incidente.status,
                    "elapsed_minutes": evaluacion.elapsed_minutes,
                    "is_breached": evaluacion.is_breached,
                    "requires_escalation": evaluacion.requires_escalation,
                }
            )

        return {
            "total_active": len(detalles),
            "breached_count": sum(1 for detalle in detalles if detalle["is_breached"]),
            "incidents": detalles,
        }

    def check_health(self) -> dict[str, str]:
        """Devuelve el informe de salud consultando la conectividad real del motor.

        Clasifica como no disponible tanto `check_health()` en `False` como
        `RepositoryUnavailableError`. Cualquier otra excepción se propaga para no
        enmascarar errores ajenos a la conectividad (`HealthReport.status`,
        `HealthReport.database`).
        """
        if self._repository is None:
            raise ValidationError("Repositorio de incidentes no configurado")

        try:
            disponible = self._repository.check_health()
        except RepositoryUnavailableError:
            disponible = False

        if disponible:
            return {"status": "ok", "database": "connected"}
        return {"status": "error", "database": "unavailable"}

    def _generate_unique_id(self) -> str:
        while True:
            candidato = f"INC-{secrets.token_hex(4)}"
            if self._repository.get_incident(candidato) is None:
                return candidato
