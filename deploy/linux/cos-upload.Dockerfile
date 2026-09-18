ARG DOCKER_REGISTRY=docker.m.daocloud.io
FROM ${DOCKER_REGISTRY}/library/python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --gid 10002 app \
    && useradd --uid 10002 --gid 10002 --no-create-home app

COPY services/cos-upload/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=10002:10002 services/cos-upload/app.py ./app.py

USER 10002:10002

EXPOSE 8899

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8899", "--proxy-headers", "--forwarded-allow-ips", "*"]
