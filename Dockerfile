# syntax=docker/dockerfile:1.7

# Multi-stage production container pinned by exact tag and immutable OCI digest
# (resolved from registry-1.docker.io library/python manifest list).
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir --no-deps .


FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY data/ ./data/
COPY src/ ./src/

RUN mkdir -p /app/outputs && chown -R appuser:appuser /app

USER appuser

ENTRYPOINT ["python", "-m", "bondengine"]
CMD ["--bonds", "data/sample_bonds.json", "--curve", "data/sample_curve.json", "--orderbook", "data/sample_orderbook.json", "--output", "outputs/results.json"]
