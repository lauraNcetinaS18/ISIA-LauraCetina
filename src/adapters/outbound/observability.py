"""Trazabilidad opt-in de agentes con MLflow 3 (solo en la capa de adaptadores).

Mitiga el riesgo STRIDE de *Repudiation* (no poder auditar qué recuperó ni por qué
decidió un agente) sin contaminar las pruebas offline ni violar las fronteras
hexagonales: MLflow solo se importa aquí, en `src/adapters/outbound/`, donde Ruff
`TID251` lo permite. Todo queda apagado por defecto (`MLFLOW_TRACING_ENABLED=false`)
y las tres funciones son no-op e idempotentes cuando la trazabilidad está apagada,
de modo que `pytest` y CI no se ven afectados y los evals de semanas previas (que
instancian los agentes directamente) pueden activar trazas detalladas con solo
exportar la variable.
"""

import os
import sys
from typing import Any

_TRUTHY = frozenset({"1", "true", "t", "yes", "y", "on"})

# Estado de módulo para garantizar que el autolog se configura una sola vez.
_tracing_configured = False


def is_mlflow_tracing_enabled() -> bool:
    """Indica si la trazabilidad MLflow está activa (`MLFLOW_TRACING_ENABLED`).

    Apagada por defecto: cualquier valor distinto de los *truthy* reconocidos
    (`1/true/yes/on/...`) deja la trazabilidad desactivada.
    """
    valor = os.environ.get("MLFLOW_TRACING_ENABLED", "false").strip().lower()
    return valor in _TRUTHY


def configure_mlflow_tracing(
    tracking_uri: str | None = None, experiment_name: str | None = None
) -> bool:
    """Configura el autolog de LangChain en MLflow una sola vez (si está activa).

    No-op si `MLFLOW_TRACING_ENABLED` está apagada. Si está activa, importa `mlflow`
    de forma perezosa, fija el `tracking_uri`/experimento (si se indican) y llama a
    `mlflow.langchain.autolog(log_traces=True, silent=True)`. Es idempotente: tras la
    primera configuración exitosa no vuelve a actuar. Nunca propaga errores: si algo
    falla (MLflow ausente, servidor caído), avisa por `stderr` y sigue.

    Returns:
        `True` si la trazabilidad quedó configurada en esta o una llamada previa;
        `False` si está apagada o la configuración falló.
    """
    global _tracing_configured

    if not is_mlflow_tracing_enabled():
        return False
    if _tracing_configured:
        return True

    try:
        import mlflow

        uri = tracking_uri or os.environ.get("MLFLOW_TRACKING_URI")
        if uri:
            mlflow.set_tracking_uri(uri)
        if experiment_name:
            mlflow.set_experiment(experiment_name)
        mlflow.langchain.autolog(log_traces=True, silent=True)
        _tracing_configured = True
        return True
    except Exception as exc:  # noqa: BLE001 - la observabilidad nunca debe romper el flujo.
        print(
            f"[observability] trazabilidad MLflow no disponible, se continúa sin ella: {exc}",
            file=sys.stderr,
        )
        return False


def record_trace_attributes(attributes: dict[str, Any]) -> None:
    """Adjunta atributos serializables al span MLflow activo, si existe.

    No-op silencioso cuando la trazabilidad está apagada, cuando no hay span activo o
    si MLflow no está disponible. Pensada para registrar metadatos de seguridad
    (`guardrail.injection_detected`, `guardrail.flags`, `guardrail.candidate_ids`,
    `agent.name`, `agent.strategy`, `dedup.is_duplicate`, ...) como evidencia
    anti-*Repudiation* sin que un fallo de observabilidad afecte la decisión del agente.
    """
    if not is_mlflow_tracing_enabled():
        return
    if not attributes:
        return
    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is None:
            return
        for clave, valor in attributes.items():
            span.set_attribute(str(clave), valor)
    except Exception as exc:  # noqa: BLE001 - nunca romper por observabilidad.
        print(
            f"[observability] no se pudieron registrar atributos de traza: {exc}",
            file=sys.stderr,
        )
