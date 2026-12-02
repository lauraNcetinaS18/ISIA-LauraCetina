"""Adaptador CLI para el triaje y el resumen de incidentes."""

import json
from datetime import datetime

import typer

from src.adapters.outbound.factory import (
    create_incident_service,
    get_incident_repository,
)
from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    ValidationError,
)

app = typer.Typer()


@app.callback()
def main() -> None:
    """Expone los comandos de IncidentOps."""


@app.command("triage")
def triage(
    incident_id: str = typer.Option(..., "--incident-id"),
    raw_text: str = typer.Option(..., "--raw-text"),
) -> None:
    """Clasifica un reporte desde terminal y emite JSON."""
    service = create_incident_service()
    try:
        result = service.triage_incident(incident_id, raw_text)
    except ValidationError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    payload = {
        "incident_id": result.incident_id,
        "severity": result.severity,
        "component": result.component,
        "recommended_team": result.recommended_team,
        "rationale": result.rationale,
        "duplicate_group_key": result.duplicate_group_key,
        "strategy": result.strategy,
        "similar_incident_ids": list(result.similar_incident_ids),
    }
    typer.echo(json.dumps(payload, ensure_ascii=False))


@app.command("summary")
def summary(
    component: str | None = typer.Option(None, "--component"),
    reference_time: str | None = typer.Option(None, "--reference-time"),
) -> None:
    """Muestra el resumen de incidentes activos en JSON."""
    momento = None
    if reference_time is not None:
        try:
            momento = datetime.fromisoformat(reference_time)
        except ValueError as exc:
            typer.echo("Error: reference_time no es ISO 8601 válido", err=True)
            raise typer.Exit(code=1) from exc

    service = IncidentService(get_incident_repository())
    try:
        resultado = service.get_active_incidents_summary(component, momento)
    except (ValidationError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(resultado, ensure_ascii=False))


@app.command("create")
def create(
    title: str | None = typer.Option(None, "--title"),
    raw_text: str | None = typer.Option(None, "--raw-text"),
    incident_id: str | None = typer.Option(None, "--incident-id"),
    created_at: str | None = typer.Option(None, "--created-at"),
    status: str | None = typer.Option(None, "--status"),
) -> None:
    """Crea un incidente desde terminal y emite JSON."""
    service = IncidentService(get_incident_repository())
    try:
        momento = (
            datetime.fromisoformat(created_at) if created_at is not None else None
        )
        resultado = service.create_incident(
            title=title,
            raw_text=raw_text,
            incident_id=incident_id,
            created_at=momento,
            status=status,
        )
    except (ValidationError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(resultado, ensure_ascii=False))


@app.command("sla")
def sla(
    incident_id: str = typer.Option(..., "--incident-id"),
    reference_time: str | None = typer.Option(None, "--reference-time"),
) -> None:
    """Evalúa el SLA de un incidente y emite JSON."""
    momento = None
    if reference_time is not None:
        try:
            momento = datetime.fromisoformat(reference_time)
        except ValueError as exc:
            typer.echo("Error: reference_time no es ISO 8601 válido", err=True)
            raise typer.Exit(code=1) from exc

    service = IncidentService(get_incident_repository())
    try:
        resultado = service.evaluate_incident_sla(incident_id, momento)
    except (IncidentNotFoundError, ValidationError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(resultado, ensure_ascii=False))


@app.command("health")
def health() -> None:
    """Consulta la conectividad real con la base configurada y emite JSON."""
    service = IncidentService(get_incident_repository())
    resultado = service.check_health()
    typer.echo(json.dumps(resultado, ensure_ascii=False))
    if resultado["database"] != "connected":
        typer.echo(
            "Error: la base de datos configurada no está disponible", err=True
        )
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
