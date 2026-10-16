ARG DOCKER_REGISTRY=docker.m.daocloud.io
FROM ${DOCKER_REGISTRY}/library/python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --create-home app

COPY apps/api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=10001:10001 apps/api/app ./app
COPY --chown=10001:10001 apps/api/sql ./sql
COPY --chown=10001:10001 workflows /workflows
COPY --chown=10001:10001 hermes-skills /app/hermes-skills
COPY --chown=10001:10001 skills/review-intelligence /app/skills/review-intelligence
COPY --chown=10001:10001 skills/amazon-alexa-qa /app/skills/amazon-alexa-qa

RUN mkdir -p /app/data/market-research/uploads \
    && chown -R 10001:10001 /app

USER 10001:10001

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
