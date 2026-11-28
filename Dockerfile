# The inspection-to-work-order agent as one container: web page, maintenance
# API and agent, served by uvicorn.
#
#   docker build -t work-order-agent .
#   docker run -p 8080:8080 --env-file .env work-order-agent
#
# No secret is baked into the image; settings come from the environment
# (see .env.example). It starts and answers /health with none of them set.

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv

ENV PORT=8080 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first, so this layer is reused until the lockfile changes.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project

COPY README.md ./
COPY src ./src
# The page shows the names and wording of the severity levels.
COPY data/severity_levels.json ./data/severity_levels.json
RUN uv sync --frozen

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 app
USER app
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request as u; u.urlopen('http://localhost:'+os.environ.get('PORT','8080')+'/health', timeout=4)"

CMD ["sh", "-c", "exec uvicorn work_order_agent.app:app --host 0.0.0.0 --port ${PORT}"]
