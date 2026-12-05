"""Siembra reproducible del corpus de evaluación en la base aislada db-eval.

No modifica código de `src/`; reutiliza los puertos y adaptadores existentes.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import psycopg

from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import Incident

CANONICAL_IDS: tuple[str, ...] = (
    "INC-1001",
    "INC-1002",
    "INC-1003",
    "INC-1004",
    "INC-1005",
    "INC-1007",
    "INC-1009",
    "INC-1010",
)

EXCLUDED_DUPLICATE_QUERY_IDS: frozenset[str] = frozenset({"INC-1006", "INC-1008"})

SAMPLE_PATH = Path(__file__).resolve().parents[1] / "data" / "sample_incidents.json"

CANONICAL_METADATA: dict[str, dict[str, str]] = {
    "INC-1001": {
        "title": "Pasarela de pagos devuelve HTTP 502",
        "component": "payments-gateway",
        "severity": "P0",
        "recommended_team": "Backend-Core",
        "duplicate_group_key": "payments-gateway:http-502-outage",
        "status": "OPEN",
    },
    "INC-1002": {
        "title": "Cuenta bloqueada por intentos fallidos",
        "component": "auth-login",
        "severity": "P2",
        "recommended_team": "Security-IAM",
        "duplicate_group_key": "auth-login:account-locked",
        "status": "OPEN",
    },
    "INC-1003": {
        "title": "Dashboard de reportes lento con alto volumen",
        "component": "reporting-api",
        "severity": "P2",
        "recommended_team": "Platform-SRE",
        "duplicate_group_key": "reporting-api:latency-high",
        "status": "OPEN",
    },
    "INC-1004": {
        "title": "Ajuste cosmético en botón de exportación",
        "component": "ui-reports",
        "severity": "P3",
        "recommended_team": "Backend-Core",
        "duplicate_group_key": "ui-reports:cosmetic-ui",
        "status": "OPEN",
    },
    "INC-1005": {
        "title": "Saturación de conexiones en PostgreSQL primario",
        "component": "postgresql-primary",
        "severity": "P1",
        "recommended_team": "Data-DBA",
        "duplicate_group_key": "postgresql-primary:connections-saturation",
        "status": "OPEN",
    },
    "INC-1007": {
        "title": "Exposición de facturas por IDOR en reporte PDF",
        "component": "reports-pdf",
        "severity": "P1",
        "recommended_team": "Security-IAM",
        "duplicate_group_key": "reports-pdf:data-exposure",
        "status": "OPEN",
    },
    "INC-1009": {
        "title": "Exportación mensual lenta pero completa",
        "component": "reporting-api",
        "severity": "P2",
        "recommended_team": "Platform-SRE",
        "duplicate_group_key": "reporting-api:latency-high",
        "status": "OPEN",
    },
    "INC-1010": {
        "title": "Certificado TLS de staging próximo a vencer",
        "component": "staging-edge",
        "severity": "P3",
        "recommended_team": "Platform-SRE",
        "duplicate_group_key": "staging-edge:certificate-expiry",
        "status": "OPEN",
    },
}


def _normalized_db_target(database_url: str) -> tuple[str, str, int | None, str]:
    parsed = urlsplit(database_url)
    host = (parsed.hostname or "").lower()
    port = parsed.port
    db_name = parsed.path.lstrip("/")
    scheme = parsed.scheme.lower()
    return (scheme, host, port, db_name)


def _assert_safe_eval_dsn(eval_dsn: str, operational_dsn: str | None) -> str:
    if not eval_dsn or not eval_dsn.strip():
        raise ValueError("EVAL_DATABASE_URL es obligatoria y no puede estar vacía.")

    parsed = urlsplit(eval_dsn)
    scheme = parsed.scheme.lower()
    if scheme not in {"postgresql", "postgres"}:
        raise ValueError(
            "EVAL_DATABASE_URL debe usar esquema PostgreSQL (postgresql://...); "
            f"se recibió esquema {scheme!r}."
        )

    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValueError("EVAL_DATABASE_URL debe incluir un nombre de base de datos.")
    if not db_name.endswith("_eval"):
        raise ValueError(
            "EVAL_DATABASE_URL debe apuntar a una base de datos cuyo nombre termine en '_eval' "
            f"(recibido: {db_name!r})."
        )

    if operational_dsn:
        if eval_dsn.strip() == operational_dsn.strip():
            raise ValueError(
                "EVAL_DATABASE_URL no puede coincidir con DATABASE_URL; usa la base aislada db-eval."
            )
        eval_target = _normalized_db_target(eval_dsn)
        op_target = _normalized_db_target(operational_dsn)
        if eval_target[1:] == op_target[1:] and op_target[3]:
            raise ValueError(
                "EVAL_DATABASE_URL apunta al mismo destino que DATABASE_URL; "
                "usa la base aislada db-eval."
            )

    return eval_dsn


def resolve_eval_database_url() -> str:
    """Lee y valida EVAL_DATABASE_URL garantizando aislamiento frente a DATABASE_URL."""
    eval_dsn = os.getenv("EVAL_DATABASE_URL")
    operational_dsn = os.getenv("DATABASE_URL")
    if eval_dsn is None:
        raise ValueError("EVAL_DATABASE_URL no está definida.")
    return _assert_safe_eval_dsn(eval_dsn, operational_dsn)


def reset_eval_tables(eval_dsn: str) -> None:
    """Trunca tablas de evaluación en db-eval si existen; no toca la BD operativa."""
    safe_dsn = _assert_safe_eval_dsn(eval_dsn, os.getenv("DATABASE_URL"))
    with psycopg.connect(safe_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.incident_embeddings')")
            embeddings_exists = cur.fetchone()[0] is not None
            cur.execute("SELECT to_regclass('public.incidents')")
            incidents_exists = cur.fetchone()[0] is not None

            tables_to_truncate: list[str] = []
            if embeddings_exists:
                tables_to_truncate.append("public.incident_embeddings")
            if incidents_exists:
                tables_to_truncate.append("public.incidents")

            if tables_to_truncate:
                cur.execute(
                    f"TRUNCATE TABLE {', '.join(tables_to_truncate)} RESTART IDENTITY CASCADE"
                )
        conn.commit()


def _load_sample_incidents(sample_path: Path) -> dict[str, dict[str, object]]:
    with sample_path.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise ValueError("El archivo de incidentes de muestra debe contener una lista JSON.")
    incidents: dict[str, dict[str, object]] = {}
    for row in rows:
        if not isinstance(row, dict) or "id" not in row:
            raise ValueError("Cada incidente de muestra debe ser un objeto con campo 'id'.")
        incidents[str(row["id"])] = row
    return incidents


def _build_canonical_incident(
    incident_id: str, sample: dict[str, object]
) -> Incident:
    metadata = CANONICAL_METADATA[incident_id]
    raw_text = str(sample.get("raw_text", ""))
    created_at_raw = str(sample.get("created_at", ""))
    if not raw_text:
        raise ValueError(f"El incidente {incident_id} no tiene raw_text en la muestra.")
    if not created_at_raw:
        raise ValueError(f"El incidente {incident_id} no tiene created_at en la muestra.")
    return Incident(
        incident_id=incident_id,
        title=metadata["title"],
        component=metadata["component"],
        severity=metadata["severity"],  # type: ignore[arg-type]
        status="OPEN",
        created_at=datetime.fromisoformat(created_at_raw),
        resolved_at=None,
        raw_text=raw_text,
        recommended_team=metadata["recommended_team"],  # type: ignore[arg-type]
        duplicate_group_key=metadata["duplicate_group_key"],
    )


def seed_eval_corpus(
    repository: IncidentRepositoryPort,
    semantic_store: IncidentSemanticSearchPort | None = None,
    sample_path: str | Path | None = None,
) -> list[str]:
    """Siembra los 8 incidentes canónicos en los puertos inyectados.

    Permite usar dobles en memoria para pruebas offline. No importa detalles de
    infraestructura más allá de los contratos de aplicación.
    """
    path = Path(sample_path) if sample_path is not None else SAMPLE_PATH
    samples = _load_sample_incidents(path)

    missing = [incident_id for incident_id in CANONICAL_IDS if incident_id not in samples]
    if missing:
        raise ValueError(
            "Faltan incidentes canónicos en el archivo de muestra: " + ", ".join(missing)
        )

    seeded_ids: list[str] = []
    for incident_id in CANONICAL_IDS:
        if incident_id in EXCLUDED_DUPLICATE_QUERY_IDS:
            continue
        incident = _build_canonical_incident(incident_id, samples[incident_id])
        repository.save_incident(incident, duplicate_group_key=incident.duplicate_group_key)
        if semantic_store is not None:
            semantic_store.index_incident(
                incident_id=incident.incident_id,
                title=incident.title,
                raw_text=incident.raw_text,
                component=incident.component,
                status=incident.status,
            )
        seeded_ids.append(incident_id)

    excluded_present = [i for i in seeded_ids if i in EXCLUDED_DUPLICATE_QUERY_IDS]
    if excluded_present:
        raise ValueError(
            "Se intentó sembrar incidentes excluidos: " + ", ".join(excluded_present)
        )
    return seeded_ids


def prepare_eval_environment() -> list[str]:
    """Valida, limpia y siembra el corpus en db-eval usando adaptadores reales."""
    eval_dsn = resolve_eval_database_url()
    repository = create_repository(eval_dsn)
    semantic_store = PgVectorIncidentSemanticStore(dsn=eval_dsn)

    # Asegura esquemas en db-eval (adaptadores reales) y luego deja estado limpio.
    repository.check_health()  # fuerza conexión + init schema del repositorio
    semantic_store.check_health()  # fuerza conexión + init schema pgvector/tabla
    reset_eval_tables(eval_dsn)
    return seed_eval_corpus(repository, semantic_store=semantic_store)


def main() -> None:
    """Punto de entrada CLI para sembrar el corpus de evaluación."""
    gemini_api_key = os.getenv("GEMINI_API_KEY")
    if not gemini_api_key or not gemini_api_key.strip():
        print(
            "ERROR: GEMINI_API_KEY es obligatoria para indexar embeddings en db-eval.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        resolve_eval_database_url()
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        seeded_ids = prepare_eval_environment()
    except Exception as exc:  # pragma: no cover - superficie CLI
        print(f"ERROR: no se pudo sembrar el corpus de evaluación: {exc}", file=sys.stderr)
        sys.exit(1)

    print("Corpus de evaluación sembrado en db-eval:")
    for incident_id in seeded_ids:
        print(f"- {incident_id}")


if __name__ == "__main__":
    main()
