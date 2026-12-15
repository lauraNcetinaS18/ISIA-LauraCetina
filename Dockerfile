# Imagen de ejecución de IncidentOps construida con uv sobre python:3.12-slim.
FROM python:3.12-slim

# uv es el único gestor de dependencias y ejecutor del proyecto.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# Instalar dependencias en una capa cacheable antes de copiar el código fuente.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copiar el código del dominio/aplicación/adaptadores y los datos de triaje.
COPY src/ ./src/
COPY data/ ./data/

# V4 (Docker security best practices): ejecutar como usuario sin privilegios, no root.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Servir la API FastAPI mediante el factory create_app.
CMD ["uv", "run", "--no-sync", "uvicorn", \
     "src.adapters.inbound.api.app:create_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000"]
