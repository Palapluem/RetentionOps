FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 RETENTIONOPS_ROOT=/workspace
WORKDIR /app
RUN useradd --create-home --uid 10001 appuser \
    && mkdir /workspace && chown appuser:appuser /workspace

# Only the pipeline needs the training wheelhouse.
FROM base AS wheels
COPY requirements.lock ./
RUN python -m pip download --no-cache-dir --only-binary=:all: --require-hashes \
    -r requirements.lock --dest /wheels

FROM base AS pipeline
RUN apt-get update \
    && apt-get install --no-install-recommends -y libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock ./
RUN --mount=type=bind,from=wheels,source=/wheels,target=/wheels \
    python -m pip install --no-index --find-links=/wheels --require-hashes -r requirements.lock \
    && python -m pip check
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --no-index --no-deps --no-build-isolation .
USER appuser
CMD ["retentionops", "events", "--root", "/workspace"]

# BuildKit can build this target without downloading or resolving the training stack.
FROM base AS api
COPY requirements-api.lock ./
# The slim base can include build tools absent from the reviewed serving environment.
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements-api.lock \
    && python -m pip uninstall --yes wheel packaging \
    && python -m pip check
COPY src/retentionops ./retentionops
USER appuser
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "retentionops.api:app", "--host", "0.0.0.0", "--port", "8000"]
