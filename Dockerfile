# syntax=docker/dockerfile:1.7
#
# Imagen única del sistema: la usan los servicios `pipeline` (ingesta y
# detección) y `dashboard` (Streamlit), cada uno con su propio comando.
# El entorno de Python se instala exactamente como lo fija uv.lock.

# uv con versión fija, copiado desde su imagen oficial
FROM ghcr.io/astral-sh/uv:0.11.32 AS uv

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

COPY --from=uv /uv /usr/local/bin/uv

# Bibliotecas de sistema. El wheel de rasterio (GDAL incluido) enlaza contra
# libexpat.so.1, que la imagen slim no trae: sin ella `import rasterio` falla
# en tiempo de ejecución aunque la construcción termine bien.
# Los repositorios de Debian se usan por HTTPS. El secreto opcional `ca_bundle`
# solo hace falta detrás de un proxy que intercepta TLS (redes corporativas):
# si no se pasa, se ignora.
RUN --mount=type=secret,id=ca_bundle,required=false,mode=0444 \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && CA_OPT="" \
    && if [ -f /run/secrets/ca_bundle ]; then CA_OPT="-o Acquire::https::CAInfo=/run/secrets/ca_bundle"; fi \
    && apt-get $CA_OPT update \
    && apt-get $CA_OPT install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1) Dependencias primero, en su propia capa: solo se reconstruye cuando
#    cambian pyproject.toml o uv.lock, no cuando cambia el código.
#    --locked falla si uv.lock no corresponde a pyproject.toml.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=ca_bundle,required=false,mode=0444 \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle; fi; \
    uv sync --locked --no-dev

ENV PATH="/opt/venv/bin:${PATH}"

# 2) Código de la aplicación (lo excluido está en .dockerignore)
COPY . .

# 3) Usuario sin privilegios. /app/data es el punto de montaje del volumen
#    persistente (cubo.nc, anomalias.nc, fugas.db); un volumen nuevo hereda
#    este dueño y el contenido versionado de data/ (sensibilidad.csv).
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/data \
    && chown -R app:app /app/data

USER app

EXPOSE 8501

# Comando por defecto: una corrida del pipeline. compose.yaml lo sobrescribe
# para cada servicio.
CMD ["python", "run_pipeline.py"]
