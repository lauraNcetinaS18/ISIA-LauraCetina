"""Adaptador PostgreSQL que implementa `IncidentRepositoryPort` con `psycopg`."""

from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.application.ports import IncidentRepositoryPort, RepositoryUnavailableError
from src.domain.models import Incident
from src.domain.sla_calculator import SLA_POLICY_TABLE

_HEALTH_BUDGET_SECONDS = 5


class PostgresIncidentRepository(IncidentRepositoryPort):
    """Persistencia PostgreSQL sin ORM, con SQL parametrizado `%s` y `dict_row`."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._conn: psycopg.Connection | None = None

    def _connection(self) -> psycopg.Connection:
        """Conexión perezosa que crea el esquema en el primer uso real."""
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self.database_url, row_factory=dict_row)
            self._init_schema(self._conn)
        return self._conn

    @staticmethod
    def _init_schema(conn: psycopg.Connection) -> None:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sla_policies (
                    severity TEXT PRIMARY KEY,
                    max_resolution_minutes INTEGER NOT NULL,
                    operates_24x7 INTEGER NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT,
                    component TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    recommended_team TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT,
                    duplicate_group_key TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incidents_dup_key
                ON incidents (duplicate_group_key, status)
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS incident_duplicates (
                    incident_id TEXT PRIMARY KEY,
                    duplicate_group_key TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incidents_component_status
                ON incidents (component, status)
                """
            )
            for rule in SLA_POLICY_TABLE.values():
                cur.execute(
                    """
                    INSERT INTO sla_policies
                        (severity, max_resolution_minutes, operates_24x7)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (severity) DO UPDATE SET
                        max_resolution_minutes = EXCLUDED.max_resolution_minutes,
                        operates_24x7 = EXCLUDED.operates_24x7
                    """,
                    (rule.severity, rule.max_resolution_minutes, int(rule.operates_24x7)),
                )
        conn.commit()

    def save_incident(
        self, incident: Incident, duplicate_group_key: str | None = None
    ) -> None:
        """Inserta o actualiza el incidente y, si llega, su clave de duplicado."""
        clave = (
            duplicate_group_key
            if duplicate_group_key is not None
            else incident.duplicate_group_key
        )
        conn = self._connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO incidents
                    (incident_id, title, raw_text, component, severity,
                     recommended_team, status, created_at, resolved_at,
                     duplicate_group_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (incident_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_text = EXCLUDED.raw_text,
                    component = EXCLUDED.component,
                    severity = EXCLUDED.severity,
                    recommended_team = EXCLUDED.recommended_team,
                    status = EXCLUDED.status,
                    created_at = EXCLUDED.created_at,
                    resolved_at = EXCLUDED.resolved_at,
                    duplicate_group_key = EXCLUDED.duplicate_group_key
                """,
                (
                    incident.incident_id,
                    incident.title,
                    incident.raw_text,
                    incident.component,
                    incident.severity,
                    incident.recommended_team,
                    incident.status,
                    incident.created_at.isoformat(),
                    incident.resolved_at.isoformat() if incident.resolved_at else None,
                    clave,
                ),
            )
            if clave is not None:
                cur.execute(
                    """
                    INSERT INTO incident_duplicates (incident_id, duplicate_group_key)
                    VALUES (%s, %s)
                    ON CONFLICT (incident_id) DO UPDATE SET
                        duplicate_group_key = EXCLUDED.duplicate_group_key
                    """,
                    (incident.incident_id, clave),
                )
        conn.commit()

    def get_incident(self, incident_id: str) -> Incident | None:
        """Devuelve el incidente reconstruido o `None` si no existe."""
        conn = self._connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT incident_id, title, raw_text, component, severity,
                       recommended_team, status, created_at, resolved_at,
                       duplicate_group_key
                FROM incidents WHERE incident_id = %s
                """,
                (incident_id,),
            )
            fila = cur.fetchone()
        return self._fila_a_incidente(fila) if fila else None

    def find_open_duplicates(self, duplicate_group_key: str) -> list[Incident]:
        """Devuelve los incidentes abiertos asociados a una clave de duplicado."""
        conn = self._connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT incident_id, title, raw_text, component, severity,
                       recommended_team, status, created_at, resolved_at,
                       duplicate_group_key
                FROM incidents
                WHERE duplicate_group_key = %s
                  AND status IN ('OPEN', 'IN_PROGRESS', 'ESCALATION_REQUIRED')
                ORDER BY incident_id ASC
                """,
                (duplicate_group_key,),
            )
            filas = cur.fetchall()
        return [self._fila_a_incidente(fila) for fila in filas]

    def list_active_incidents(
        self, component_filter: str | None = None
    ) -> list[Incident]:
        """Lista activos con `JOIN`, filtro exacto opcional y orden determinista."""
        consulta = """
            SELECT i.incident_id, i.title, i.raw_text, i.component, i.severity,
                   i.recommended_team, i.status, i.created_at, i.resolved_at,
                   i.duplicate_group_key
            FROM incidents AS i
            INNER JOIN sla_policies AS sp ON sp.severity = i.severity
            WHERE i.status IN ('OPEN', 'IN_PROGRESS')
        """
        parametros: list[Any] = []
        if component_filter is not None:
            consulta += " AND i.component = %s"
            parametros.append(component_filter)
        consulta += " ORDER BY i.created_at ASC, i.incident_id ASC"

        conn = self._connection()
        with conn.cursor() as cur:
            cur.execute(consulta, parametros)
            filas = cur.fetchall()
        return [self._fila_a_incidente(fila) for fila in filas]

    def check_health(self) -> bool:
        """Consulta `SELECT 1 AS ok` sobre una conexión dedicada con presupuesto 5 s.

        El presupuesto total se reparte entre `connect_timeout` y un `statement_timeout`
        fijado por conexión mediante la opción `-c` del servidor (el valor es un entero
        calculado internamente, no entrada externa; `SET` no admite parámetros enlazados).
        """
        conn: psycopg.Connection | None = None
        try:
            restante_ms = max(1, int(_HEALTH_BUDGET_SECONDS * 1000))
            conn = psycopg.connect(
                self.database_url,
                row_factory=dict_row,
                connect_timeout=_HEALTH_BUDGET_SECONDS,
                options=f"-c statement_timeout={restante_ms}",
            )
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                fila = cur.fetchone()
            return fila is not None and fila["ok"] == 1
        except psycopg.Error as exc:
            raise RepositoryUnavailableError(
                "PostgreSQL no respondió a la consulta de salud dentro del presupuesto"
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def close(self) -> None:
        """Cierra la conexión perezosa si está abierta."""
        if self._conn is not None and not self._conn.closed:
            self._conn.close()

    @staticmethod
    def _fila_a_incidente(fila: dict[str, Any]) -> Incident:
        return Incident(
            incident_id=fila["incident_id"],
            title=fila["title"],
            component=fila["component"],
            severity=fila["severity"],
            status=fila["status"],
            created_at=datetime.fromisoformat(fila["created_at"]),
            resolved_at=(
                datetime.fromisoformat(fila["resolved_at"])
                if fila["resolved_at"]
                else None
            ),
            raw_text=fila["raw_text"] or "",
            recommended_team=fila["recommended_team"],
            duplicate_group_key=fila["duplicate_group_key"],
        )
