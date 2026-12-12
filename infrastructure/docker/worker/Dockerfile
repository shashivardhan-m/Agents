FROM python:3.13-slim

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --upgrade pip "setuptools>=78.1.1"

COPY apps/api/pyproject.toml apps/api/README.md apps/api/alembic.ini ./
COPY apps/api/app ./app
COPY apps/api/migrations ./migrations

RUN pip install --no-cache-dir .[dev,test] \
    && useradd -m -u 1000 arp \
    && chown -R arp:arp /app

USER arp

CMD ["celery", "-A", "app.core.celery_app", "worker", "--loglevel=info", "--concurrency=2"]
