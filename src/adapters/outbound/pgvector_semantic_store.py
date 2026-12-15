"""Adaptador de búsqueda semántica sobre PostgreSQL + pgvector.

Implementa `IncidentSemanticSearchPort`: indexa incidentes como embeddings de 768
dimensiones (gemini-embedding-001 por defecto) y recupera los más cercanos por
similitud coseno con un índice HNSW. El SQL, el driver `psycopg`, `pgvector` y el
proveedor de embeddings viven confinados en este adaptador outbound.
"""

import os
from typing import Protocol

import psycopg
from pgvector.psycopg import register_vector

from src.application.ports import RepositoryUnavailableError
from src.domain.models import IncidentStatus, SimilarIncidentMatch

_ESTADOS_ABIERTOS = ("OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED")
_EMBEDDING_DIM = 768
_SNIPPET_LEN = 160

# V4 (S608): consultas SQL ESTÁTICAS y parametrizadas. En lugar de ensamblar el WHERE
# con f-strings (vector de inyección aunque los valores vayan parametrizados), se
# predefinen las cuatro combinaciones de filtros; ningún dato externo entra en el texto
# SQL. Los marcadores `%s` reciben siempre valores vía parámetros de psycopg.
_SELECT_HEAD = (
    "SELECT incident_id, title, raw_text, component, status, "
    "1 - (embedding <=> %s::vector) AS similarity_score "
    "FROM incident_embeddings"
)
_SELECT_TAIL = " ORDER BY embedding <=> %s::vector ASC LIMIT %s"
_STATUS_IN = "status IN (%s, %s, %s)"  # len(_ESTADOS_ABIERTOS) == 3, fijo.

_QUERY_NO_FILTER = _SELECT_HEAD + _SELECT_TAIL
_QUERY_ONLY_OPEN = f"{_SELECT_HEAD} WHERE {_STATUS_IN}{_SELECT_TAIL}"
_QUERY_EXCLUDE = f"{_SELECT_HEAD} WHERE incident_id <> %s{_SELECT_TAIL}"
_QUERY_ONLY_OPEN_EXCLUDE = (
    f"{_SELECT_HEAD} WHERE {_STATUS_IN} AND incident_id <> %s{_SELECT_TAIL}"
)


class EmbeddingProvider(Protocol):
    """Proveedor mínimo de embeddings (compatible con LangChain y con dobles)."""

    def embed_query(self, text: str) -> list[float]:
        """Devuelve el vector de embedding de un texto de consulta."""
        ...


def _default_embeddings() -> EmbeddingProvider:
    """Construye el proveedor Gemini por defecto (gemini-embedding-001, 768 dims)."""
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    modelo = os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
    return GoogleGenerativeAIEmbeddings(
        model=modelo,
        google_api_key=os.environ.get("GEMINI_API_KEY"),
        output_dimensionality=_EMBEDDING_DIM,
    )


class PgVectorIncidentSemanticStore:
    """Store semántico de incidentes con pgvector; cumple IncidentSemanticSearchPort."""

    def __init__(
        self,
        dsn: str,
        embeddings: EmbeddingProvider | None = None,
    ) -> None:
        self._dsn = dsn
        self._embeddings = embeddings if embeddings is not None else _default_embeddings()
        self._schema_ready = False

    def _connection(self) -> psycopg.Connection:
        try:
            conn = psycopg.connect(self._dsn)
        except psycopg.Error as exc:
            raise RepositoryUnavailableError(
                "No se pudo conectar al store vectorial pgvector"
            ) from exc
        if not self._schema_ready:
            self._init_schema(conn)
            self._schema_ready = True
        else:
            register_vector(conn)
        return conn

    @staticmethod
    def _init_schema(conn: psycopg.Connection) -> None:
        # La extensión debe existir y confirmarse ANTES de register_vector.
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.commit()
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS incident_embeddings (
                    incident_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    component TEXT NOT NULL,
                    status TEXT NOT NULL,
                    embedding vector({_EMBEDDING_DIM}) NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw
                ON incident_embeddings
                USING hnsw (embedding vector_cosine_ops)
                """
            )
        conn.commit()

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Calcula el embedding del incidente y lo inserta/actualiza (upsert)."""
        vector = self._embeddings.embed_query(f"{title}\n{raw_text}")
        conn = self._connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO incident_embeddings
                        (incident_id, title, raw_text, component, status, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (incident_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        raw_text = EXCLUDED.raw_text,
                        component = EXCLUDED.component,
                        status = EXCLUDED.status,
                        embedding = EXCLUDED.embedding
                    """,
                    (incident_id, title, raw_text, component, status, vector),
                )
            conn.commit()
        finally:
            conn.close()

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: str | None = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Recupera los incidentes más cercanos a `query_text` por coseno."""
        vector = self._embeddings.embed_query(query_text)

        # Selecciona una consulta ESTÁTICA según los filtros y arma solo la lista de
        # parámetros (nunca el texto SQL) con los valores correspondientes.
        if only_open and exclude_incident_id is not None:
            consulta = _QUERY_ONLY_OPEN_EXCLUDE
            parametros_finales: list[object] = [
                vector, *_ESTADOS_ABIERTOS, exclude_incident_id, vector, limit
            ]
        elif only_open:
            consulta = _QUERY_ONLY_OPEN
            parametros_finales = [vector, *_ESTADOS_ABIERTOS, vector, limit]
        elif exclude_incident_id is not None:
            consulta = _QUERY_EXCLUDE
            parametros_finales = [vector, exclude_incident_id, vector, limit]
        else:
            consulta = _QUERY_NO_FILTER
            parametros_finales = [vector, vector, limit]

        conn = self._connection()
        try:
            with conn.cursor() as cur:
                cur.execute(consulta, parametros_finales)
                filas = cur.fetchall()
        finally:
            conn.close()

        resultados: list[SimilarIncidentMatch] = []
        for incident_id, title, raw_text, component, status, score in filas:
            if score < min_similarity:
                continue
            resultados.append(
                SimilarIncidentMatch(
                    incident_id=incident_id,
                    title=title,
                    component=component,
                    status=status,
                    similarity_score=float(score),
                    snippet=(raw_text or "")[:_SNIPPET_LEN],
                )
            )
        return resultados

    def check_health(self) -> bool:
        """Comprueba que el store vectorial responde a una consulta real."""
        conn = self._connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                fila = cur.fetchone()
            return fila is not None and fila[0] == 1
        except psycopg.Error as exc:
            raise RepositoryUnavailableError(
                "El store vectorial pgvector no respondió"
            ) from exc
        finally:
            conn.close()
