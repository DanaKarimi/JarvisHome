# =============================================================================
# Stage 1: Build React + Vite + Tailwind PWA into web/dist
# =============================================================================
FROM node:20-alpine AS web-builder
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# =============================================================================
# Stage 2: Minimal non-root Python 3.12 runtime (FastAPI + Socket.IO + Daemon)
# =============================================================================
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY adapters/ ./adapters/
COPY api/ ./api/
COPY brain/ ./brain/
COPY config/ ./config/
COPY core/ ./core/
COPY family/ ./family/
COPY iot/ ./iot/
COPY memory/ ./memory/
COPY multimodal/ ./multimodal/
COPY proactive/ ./proactive/
COPY scripts/ ./scripts/
COPY skills/ ./skills/
COPY tools/ ./tools/
COPY run_cli.py run_daemon.py run_telegram.py ./
COPY --from=web-builder /app/web/dist ./web/dist

RUN useradd --create-home --shell /bin/bash jarvis && \
    mkdir -p /app/logs /app/data /app/uploads/floorplans /app/workspaces && \
    chown -R jarvis:jarvis /app

USER jarvis
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

CMD ["python", "run_daemon.py", "--with-api"]
