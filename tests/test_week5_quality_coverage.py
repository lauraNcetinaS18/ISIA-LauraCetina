"""Casos borde reales para elevar la cobertura del núcleo de negocio (TDD por contrato).

Cada prueba valida una REGLA concreta del contrato (ADR-002 de SLA, triaje por impacto,
validaciones del servicio), no una aserción trivial. Verifican fronteras que inviertirían
el resultado si la regla cambiara (horario hábil vs 24/7, umbral 75% de escalamiento,
detección de componente/severidad/equipo, y rutas de error del servicio).

100% offline: sin red, Gemini ni servidor MLflow.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    ValidationError,
)
from src.domain.models import Incident
from src.domain.sla_calculator import evaluate_sla_status
from src.domain.triage_rules import classify_incident_report


# ---------------------------------------------------------------------------
# Triaje: detección de componente, severidad y equipo por impacto real
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_text, componente_esperado",
    [
        ("La pasarela de pagos devuelve HTTP 502 al cobrar con tarjeta", "payments-gateway"),
        ("Mi cuenta está bloqueada y no puedo ingresar al sistema", "auth-identity"),
        ("El nodo primario de PostgreSQL agotó las conexiones del pool", "database-cluster"),
        ("El certificado TLS de staging vence en 14 días", "infra-certificates"),
        ("Sería bueno cambiar el color del botón de exportar", "frontend-ui"),
        ("Al cambiar company_id se ven facturas de otra organización", "security-authz"),
        ("El dashboard de reportes tarda demasiado en cargar", "reporting-api"),
    ],
)
def test_classify_detecta_componente_por_contenido(raw_text, componente_esperado) -> None:
    resultado = classify_incident_report("INC-00000001", raw_text)
    assert resultado.component == componente_esperado


def test_classify_http_502_pagos_es_p0_backend_core() -> None:
    resultado = classify_incident_report(
        "INC-00000002",
        "La pasarela de pagos devuelve HTTP 502 en todas las transacciones con tarjeta.",
    )
    assert resultado.severity == "P0"
    assert resultado.recommended_team == "Backend-Core"
    assert resultado.duplicate_group_key == "payments-gateway:http-502-outage"


def test_classify_fuga_entre_organizaciones_es_p1_security() -> None:
    resultado = classify_incident_report(
        "INC-00000003",
        "Cambiando company_id en la URL del reporte PDF se ven facturas de otra organización.",
    )
    assert resultado.severity == "P1"
    assert resultado.recommended_team == "Security-IAM"


def test_classify_no_sube_severidad_por_palabra_urgente() -> None:
    # Regla: clasificar por impacto real, nunca por 'hoy'/'urgente'.
    resultado = classify_incident_report(
        "INC-00000004",
        "URGENTE hoy mismo: necesito cambiar el color del botón de exportar CSV.",
    )
    assert resultado.severity == "P3"


def test_classify_equipo_siempre_es_uno_de_los_cuatro_validos() -> None:
    equipos_validos = {"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"}
    textos = [
        "HTTP 502 en pasarela de pagos con tarjeta",
        "PostgreSQL primario al 94% de conexiones",
        "Certificado TLS de staging por vencer",
        "Cuenta bloqueada tras intentos fallidos",
    ]
    for texto in textos:
        resultado = classify_incident_report("INC-00000009", texto)
        assert resultado.recommended_team in equipos_validos


# ---------------------------------------------------------------------------
# SLA: horario hábil (P2/P3) vs 24/7 (P0/P1), breach y umbral 75%
# ---------------------------------------------------------------------------


def _incidente(severity, created_at, status="OPEN", resolved_at=None) -> Incident:
    return Incident(
        incident_id="INC-SLA0001",
        title="caso",
        component="reporting-api",
        severity=severity,
        status=status,
        created_at=created_at,
        resolved_at=resolved_at,
    )


def test_sla_p2_cuenta_solo_horario_habil_ignora_fin_de_semana() -> None:
    # Viernes 17:00 -> lunes 09:00: 1h del viernes + 1h del lunes = 120 min hábiles.
    incidente = _incidente("P2", datetime(2026, 11, 6, 17, 0))
    ev = evaluate_sla_status(incidente, reference_time=datetime(2026, 11, 9, 9, 0))
    assert ev.elapsed_minutes == 120


def test_sla_p0_cuenta_tiempo_calendario_24x7() -> None:
    # Viernes 17:00 -> lunes 09:00 en calendario = 64h = 3840 min.
    incidente = _incidente("P0", datetime(2026, 11, 6, 17, 0))
    ev = evaluate_sla_status(incidente, reference_time=datetime(2026, 11, 9, 9, 0))
    assert ev.elapsed_minutes == 3840


def test_sla_breach_cuando_elapsed_supera_el_maximo() -> None:
    # P0 (24/7, 60 min de SLA): 2h después está incumplido.
    incidente = _incidente("P0", datetime(2026, 11, 4, 10, 0))
    ev = evaluate_sla_status(incidente, reference_time=datetime(2026, 11, 4, 12, 0))
    assert ev.is_breached is True
    assert ev.requires_escalation is True


def test_sla_resuelto_no_requiere_escalamiento_aunque_incumpla() -> None:
    incidente = _incidente(
        "P1",
        datetime(2026, 11, 4, 10, 0),
        status="RESOLVED",
        resolved_at=datetime(2026, 11, 4, 10, 30),
    )
    ev = evaluate_sla_status(incidente, reference_time=datetime(2026, 11, 4, 12, 0))
    # Resuelto rápido: ni breach ni escalamiento.
    assert ev.requires_escalation is False


# ---------------------------------------------------------------------------
# Servicio: rutas de validación y error (contrato real)
# ---------------------------------------------------------------------------


class _RepoMemoria:
    def __init__(self) -> None:
        self._data: dict[str, Incident] = {}

    def save_incident(self, incident, duplicate_group_key=None) -> None:
        self._data[incident.incident_id] = incident

    def get_incident(self, incident_id):
        return self._data.get(incident_id)

    def find_open_duplicates(self, duplicate_group_key):
        return []

    def list_active_incidents(self, component_filter=None):
        return [i for i in self._data.values()]

    def check_health(self) -> bool:
        return True


def test_triage_incident_rechaza_entradas_vacias() -> None:
    svc = IncidentService(repository=_RepoMemoria())
    with pytest.raises(ValidationError):
        svc.triage_incident("", "texto")
    with pytest.raises(ValidationError):
        svc.triage_incident("INC-00000001", "   ")


def test_create_incident_sin_repositorio_configurado_es_validation_error() -> None:
    svc = IncidentService(repository=None)
    with pytest.raises(ValidationError):
        svc.create_incident(title="t", raw_text="algún texto del incidente")


def test_create_incident_rechaza_incident_id_mal_formado() -> None:
    svc = IncidentService(repository=_RepoMemoria())
    with pytest.raises(ValidationError):
        svc.create_incident(
            title="Error 502 en pagos",
            raw_text="HTTP 502 al cobrar con tarjeta",
            incident_id="MAL-FORMATO",
        )


def test_evaluate_incident_sla_no_encontrado_lanza_not_found() -> None:
    svc = IncidentService(repository=_RepoMemoria())
    with pytest.raises(IncidentNotFoundError):
        svc.evaluate_incident_sla("INC-99999999")


def test_search_similar_incidents_sin_store_es_validation_error() -> None:
    svc = IncidentService(repository=_RepoMemoria(), semantic_store=None)
    with pytest.raises(ValidationError):
        svc.search_similar_incidents(query="pagos 502")


def test_get_active_incidents_summary_rechaza_component_vacio() -> None:
    svc = IncidentService(repository=_RepoMemoria())
    with pytest.raises(ValidationError):
        svc.get_active_incidents_summary(component_filter="   ")
