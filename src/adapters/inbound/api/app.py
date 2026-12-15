"""Adaptador REST para el triaje y el resumen de incidentes.

Endurecimiento de seguridad (V4, OWASP API Security):
- Autenticación opcional por cabecera `X-API-Key` leyendo `INCIDENTOPS_API_KEY`
  (comparación en tiempo constante). Si la variable está vacía, la API queda abierta
  (compatibilidad); si tiene valor, las rutas `/api/v1/incidents*` exigen la clave.
- Manejador global de excepciones que devuelve 500 genérico sin filtrar trazas ni
  cadenas de conexión. `GET /health` permanece público.
"""

import hmac
import os
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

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

_GENERIC_500_MESSAGE = "Error interno inesperado al procesar la solicitud."


def _verify_optional_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Exige `X-API-Key` válida solo si `INCIDENTOPS_API_KEY` tiene valor.

    Comparación en tiempo constante con `hmac.compare_digest` para evitar ataques de
    temporización. Con la variable vacía/ausente, la API mantiene compatibilidad abierta.
    """
    esperada = os.environ.get("INCIDENTOPS_API_KEY", "")
    if not esperada:
        return
    if x_api_key is None or not hmac.compare_digest(str(x_api_key), esperada):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="X-API-Key ausente o inválida",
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

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        """Devuelve 500 genérico sin filtrar trazas, mensajes internos ni DSN."""
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": _GENERIC_500_MESSAGE},
        )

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
        dependencies=[Depends(_verify_optional_api_key)],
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
        dependencies=[Depends(_verify_optional_api_key)],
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

    @app.get(
        "/api/v1/incidents/summary",
        response_model=ActiveIncidentsSummaryResponse,
        dependencies=[Depends(_verify_optional_api_key)],
    )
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
