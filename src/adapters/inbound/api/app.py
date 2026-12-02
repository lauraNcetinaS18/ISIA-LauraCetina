"""Adaptador REST para el triaje y el resumen de incidentes."""

from datetime import datetime

from fastapi import FastAPI, HTTPException, Response, status

from src.adapters.inbound.api.schemas import (
    ActiveIncidentsSummaryResponse,
    CreateIncidentRequest,
    HealthResponse,
    IncidentCreatedResponse,
    SLAEvaluationResponse,
    TriageRequest,
    TriageResponse,
)
from src.adapters.outbound.factory import create_incident_service
from src.application.ports import IncidentRepositoryPort
from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    ValidationError,
)


def create_app(repository: IncidentRepositoryPort | None = None) -> FastAPI:
    """Construye la aplicación FastAPI con el caso de uso de triaje.

    El parámetro `repository` solo se usa en pruebas para inyectar un doble o un
    adaptador concreto; en ejecución normal se obtiene de la fábrica según
    `DATABASE_URL`.
    """
    app = FastAPI(title="IncidentOps Triage", version="1.0.0")
    if repository is not None:
        service = IncidentService(repository)
    else:
        service = create_incident_service()

    @app.get("/health", response_model=HealthResponse)
    def health(response: Response) -> HealthResponse:
        informe = service.check_health()
        if informe["database"] != "connected":
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(**informe)

    @app.post("/v1/triage", response_model=TriageResponse)
    def triage(request: TriageRequest) -> TriageResponse:
        try:
            result = service.triage_incident(request.incident_id, request.raw_text)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        return TriageResponse(
            incident_id=result.incident_id,
            severity=result.severity,
            component=result.component,
            recommended_team=result.recommended_team,
            rationale=result.rationale,
            duplicate_group_key=result.duplicate_group_key,
            strategy=result.strategy,
            similar_incident_ids=list(result.similar_incident_ids),
        )

    @app.post(
        "/api/v1/incidents",
        response_model=IncidentCreatedResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def crear_incidente(request: CreateIncidentRequest) -> IncidentCreatedResponse:
        try:
            resultado = service.create_incident(
                title=request.title,
                raw_text=request.raw_text,
                incident_id=request.incident_id,
                created_at=request.created_at,
                status=request.status,
            )
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        return IncidentCreatedResponse(**resultado)

    @app.get(
        "/api/v1/incidents/{incident_id}/sla",
        response_model=SLAEvaluationResponse,
    )
    def evaluar_sla(
        incident_id: str, reference_time: str | None = None
    ) -> SLAEvaluationResponse:
        momento = None
        if reference_time is not None:
            try:
                momento = datetime.fromisoformat(reference_time)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="reference_time no es una marca ISO 8601 válida",
                ) from exc
        try:
            resultado = service.evaluate_incident_sla(incident_id, momento)
        except IncidentNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        return SLAEvaluationResponse(**resultado)

    @app.get("/api/v1/incidents/summary", response_model=ActiveIncidentsSummaryResponse)
    def resumen_activos(component: str | None = None) -> ActiveIncidentsSummaryResponse:
        try:
            resultado = service.get_active_incidents_summary(component_filter=component)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        return ActiveIncidentsSummaryResponse(**resultado)

    return app
