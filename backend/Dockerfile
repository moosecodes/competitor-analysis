# One image for both the API (uvicorn) and the worker (arq); compose picks the command.
# Runs as a non-root user on a read-only filesystem (see deploy/compose.production.yaml).
#
# The optional trained claim verifier (VERIFIER_MODE cascade or veto, docs/VERIFIER.md) needs
# PyTorch and transformers, which the default image leaves out (they're large). To run it, build
# with them and mount the trained model read-only where VERIFIER_PATH points:
#
#   docker build --build-arg WITH_ML=true -t compete-api:ml backend
#   docker run ... -e VERIFIER_MODE=cascade -e VERIFIER_PATH=/models/verifier \
#     -v /opt/compete/shared/models/verifier:/models/verifier:ro compete-api:ml

FROM python:3.13-slim AS build
ARG WITH_ML=false
COPY --from=ghcr.io/astral-sh/uv:0.10.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$WITH_ML" = "true" ]; then uv sync --frozen --no-dev --group ml --no-install-project; \
    else uv sync --frozen --no-dev --no-install-project; fi
COPY app ./app
COPY evals ./evals
# The verifier's code is small: always in the image, importable only with WITH_ML's packages.
COPY ml ./ml
RUN python -m compileall -q app evals ml

FROM python:3.13-slim
# Pango and HarfBuzz for WeasyPrint (report PDFs, app/report_pdf.py); DejaVu as a fallback
# for characters the bundled fonts don't have.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/app ./app
COPY --from=build /app/evals ./evals
COPY --from=build /app/ml ./ml
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    XDG_CACHE_HOME=/tmp/.cache
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
