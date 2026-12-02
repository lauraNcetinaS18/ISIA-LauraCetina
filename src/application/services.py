"""Casos de uso compartidos de IncidentOps."""

import re
import secrets
import sys
from datetime import datetime
from typing import Any, get_args

from src.application.ports import (
    DuplicateDetectorPort,
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    RepositoryUnavailableError,
    TriageClassifierPort,
)
from src.domain.models import (
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)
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

    def __init__(
        self,
        repository: IncidentRepositoryPort | None = None,
        semantic_store: IncidentSemanticSearchPort | None = None,
        duplicate_detector: DuplicateDetectorPort | None = None,
        triage_classifier: TriageClassifierPort | None = None,
    ) -> None:
        self._repository = repository
        self._semantic_store = semantic_store
        self._duplicate_detector = duplicate_detector
        self._triage_classifier = triage_classifier

    def _classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica con el clasificador inyectado o con el dominio si no hay uno.

        Centraliza el triaje para que `triage_incident` y `create_incident` compartan
        el mismo motor (agéntico con fallback, o determinista del dominio).
        """
        if self._triage_classifier is not None:
            return self._triage_classifier.classify(incident_id, raw_text)
        return classify_incident_report(incident_id, raw_text)

    def triage_incident(self, incident_id: str, raw_text: str) -> TriageResult:
        """Valida la entrada y clasifica el reporte (agéntico con fallback o dominio)."""
        if not incident_id or not incident_id.strip():
            raise ValidationError("incident_id no puede estar vacío")
        if not raw_text or not raw_text.strip():
            raise ValidationError("raw_text no puede estar vacío")
        return self._classify(incident_id.strip(), raw_text)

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

        triage = self._classify(incident_id, raw_text)
        clave = triage.duplicate_group_key or ""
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

        # Detección de duplicados: agéntica si hay un detector inyectado, o la
        # heurística clásica de la Semana 2 si no lo hay (retrocompatible).
        if self._duplicate_detector is not None:
            deteccion = self._duplicate_detector.detect_open_duplicates(
                incident_id=incident_id,
                title=title,
                raw_text=raw_text,
                duplicate_group_key=clave,
            )
            duplicados = sorted(
                {dup for dup in deteccion.duplicate_of if dup != incident_id}
            )
            es_duplicado = deteccion.is_duplicate
        else:
            duplicados = sorted(
                {
                    otro.incident_id
                    for otro in self._repository.find_open_duplicates(clave)
                    if otro.incident_id != incident_id
                }
            )
            es_duplicado = bool(duplicados)

        # Indexado semántico tras persistir; un fallo de cuota/red no aborta el alta.
        if self._semantic_store is not None:
            try:
                self._semantic_store.index_incident(
                    incident_id=incident_id,
                    title=title,
                    raw_text=raw_text,
                    component=incidente.component,
                    status=incidente.status,
                )
            except Exception as exc:  # noqa: BLE001
                print(
                    f"[IncidentService] Aviso: no se pudo indexar {incident_id} "
                    f"en el store semántico: {exc}",
                    file=sys.stderr,
                )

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
            "is_duplicate": es_duplicado,
            "duplicate_of": duplicados,
            "triage_strategy": triage.strategy,
            "similar_incident_ids": list(triage.similar_incident_ids),
        }

    def search_similar_incidents(
        self,
        query: str | None,
        limit: int = 5,
        only_open: bool = True,
    ) -> dict[str, Any]:
        """Busca incidentes semánticamente similares a `query` por similitud coseno.

        Requiere un `IncidentSemanticSearchPort` configurado. Valida que la consulta
        no esté vacía y que `limit` sea positivo antes de delegar en el store.
        """
        if self._semantic_store is None:
            raise ValidationError("La búsqueda semántica no está configurada")
        if query is None or not query.strip():
            raise ValidationError("query no puede estar vacío")
        if limit <= 0:
            raise ValidationError("limit debe ser un entero positivo")

        coincidencias: list[SimilarIncidentMatch] = self._semantic_store.search_similar(
            query_text=query.strip(),
            limit=limit,
            only_open=only_open,
        )
        return {
            "query": query.strip(),
            "count": len(coincidencias),
            "matches": [
                {
                    "incident_id": m.incident_id,
                    "title": m.title,
                    "component": m.component,
                    "status": m.status,
                    "similarity_score": round(m.similarity_score, 6),
                    "snippet": m.snippet,
                }
                for m in coincidencias
            ],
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
