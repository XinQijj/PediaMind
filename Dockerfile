# PediaMind website image: the FastAPI app only (no research data, no secrets).
# Build and run with docker-compose.yml (adds Caddy for HTTPS). See docs/部署指南.md.
FROM python:3.12-slim

# optional: a PyPI mirror for servers in mainland China, e.g.
#   docker compose build --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PEDIAMIND_DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8765 \
    PUBLIC_SITE=true

WORKDIR /srv/pediamind
COPY requirements-app.txt .
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r requirements-app.txt

COPY app ./app
COPY registration_links.example.json ./

# run as an unprivileged user; all family data lives in the /data volume
RUN useradd --system --uid 10001 --home /srv/pediamind pediamind \
    && mkdir -p /data && chown pediamind /data
USER pediamind
VOLUME /data
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=4)"

CMD ["python", "-m", "app"]
