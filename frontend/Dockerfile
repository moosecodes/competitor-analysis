# Built from the repo root (see deploy/compose.production.yaml): it needs frontend/ and deploy/Caddyfile.
FROM node:24-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY frontend/ ./
# The docs site (frontend/docs-site/prepare.mjs) is built from the repo's README and docs/.
COPY README.md /repo/README.md
COPY docs/ /repo/docs/
ENV DOCS_ROOT=/repo
ARG VITE_REPO_URL=""
ENV VITE_REPO_URL=$VITE_REPO_URL
# Readable stack traces in Sentry (backend/app/error_tracking.py): with a Sentry auth token
# (a build secret, so it's in no layer) and a release name, the build writes source maps, ties
# them to the files by debug ID, uploads them to SENTRY_PROJECT, and deletes them, so they're
# never served. No token: no maps. A failed upload only warns; it never stops a deploy.
ARG SENTRY_RELEASE=""
ARG SENTRY_ORG=""
ARG SENTRY_PROJECT=""
RUN --mount=type=secret,id=sentry_auth_token,required=false \
    if [ -s /run/secrets/sentry_auth_token ] && [ -n "$SENTRY_RELEASE" ]; then export SENTRY_SOURCEMAPS=1; fi; \
    npm run build && \
    if [ -n "${SENTRY_SOURCEMAPS:-}" ]; then \
      ( export SENTRY_AUTH_TOKEN="$(cat /run/secrets/sentry_auth_token)" && \
        npx sentry-cli sourcemaps inject dist/assets && \
        npx sentry-cli sourcemaps upload --org "$SENTRY_ORG" --project "$SENTRY_PROJECT" \
          --release "$SENTRY_RELEASE" dist/assets ) \
      || echo "WARNING: couldn't upload source maps to Sentry; the site's stack traces will be minified"; \
    fi && \
    find dist -name '*.map' -delete

FROM caddy:2-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
