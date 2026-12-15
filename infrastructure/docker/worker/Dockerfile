FROM python:3.13-slim AS builder

ARG INSTALL_NEURAL=false

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY apps/api/pyproject.toml apps/api/README.md apps/api/alembic.ini ./
COPY apps/api/app ./app
COPY apps/api/migrations ./migrations

RUN pip install --no-cache-dir --upgrade pip \
    && if [ "$INSTALL_NEURAL" = "true" ]; then \
        pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu ".[neural]"; \
    else \
        pip install --no-cache-dir .; \
    fi \
    && rm -rf /opt/venv/lib/python3.13/site-packages/app \
              /opt/venv/lib/python3.13/site-packages/pip* \
              /opt/venv/lib/python3.13/site-packages/setuptools* \
              /opt/venv/bin/pip* \
    && printf "/app\n" > /opt/venv/lib/python3.13/site-packages/arp_app.pth

FROM python:3.13-slim AS runtime

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
              /usr/local/lib/python3.13/site-packages/pip* \
              /usr/local/lib/python3.13/site-packages/setuptools* \
              /usr/local/bin/pip* \
    && useradd -m -u 1000 arp

COPY --from=builder /opt/venv /opt/venv
COPY --chown=arp:arp apps/api/alembic.ini ./
COPY --chown=arp:arp apps/api/app ./app
COPY --chown=arp:arp apps/api/migrations ./migrations
RUN mkdir -p /app/.cache/huggingface && chown -R arp:arp /app/.cache

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER arp

CMD ["celery", "-A", "app.core.celery_app", "worker", "--loglevel=info", "--concurrency=2"]
