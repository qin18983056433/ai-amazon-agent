ARG DOCKER_REGISTRY=docker.m.daocloud.io
FROM ${DOCKER_REGISTRY}/library/node:22-alpine AS web-build

WORKDIR /build
COPY apps/web/package*.json ./
COPY apps/web/vendor ./vendor
RUN npm ci
COPY apps/web/ ./
RUN npm run build

FROM ${DOCKER_REGISTRY}/library/caddy:2-alpine
COPY deploy/linux/Caddyfile /etc/caddy/Caddyfile
COPY --from=web-build /build/dist /srv
