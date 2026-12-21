# Development image. Source is bind-mounted by compose.yaml for hot reload.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH"

# Optional: trust extra CA certificates (for example a TLS-inspecting proxy on the build machine).
# Put *.crt files in backend/certs/ (git-ignored). With none present this is a no-op.
COPY certs/ /tmp/certs/
RUN cat /etc/ssl/certs/ca-certificates.crt /tmp/certs/*.crt > /tmp/ca-bundle.pem 2>/dev/null \
    || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca-bundle.pem
ENV PIP_CERT=/tmp/ca-bundle.pem SSL_CERT_FILE=/tmp/ca-bundle.pem

RUN pip install --no-cache-dir uv==0.13.9

WORKDIR /app

# Dependencies first so this layer is cached until the lockfile changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src

# Run as an unprivileged user.
RUN useradd --system --uid 10001 --no-create-home app && chown -R app /app
USER app

EXPOSE 8000
CMD ["uvicorn", "--factory", "krikbuzz.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
