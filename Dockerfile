# ----- Builder Stage -----
FROM python:3.14-slim AS builder

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

COPY pyproject.toml uv.lock ./
# Install dependencies in a virtual environment at /app/.venv
RUN uv sync --no-group dev

# Optional: strip shared libraries (.so) to save some space
RUN apt-get update && apt-get install -y --no-install-recommends binutils && \
    find /app/.venv -name "*.so" -exec strip --strip-unneeded {} +

# ----- Final Stage -----
FROM python:3.14-slim

ARG UID=1000

LABEL org.opencontainers.image.source=https://github.com/leolivier/cousins-matter
LABEL org.opencontainers.image.description='Docker image for the Cousins Matter application (https://github.com/leolivier/cousins-matter)'
LABEL org.opencontainers.image.url=https://github.com/leolivier/cousins-matter
LABEL org.opencontainers.image.branch=main
LABEL org.opencontainers.image.licenses=MIT

EXPOSE 9001

# Keeps Python from generating .pyc files in the container
ENV PYTHONDONTWRITEBYTECODE=1

# Turns off buffering for easier container logging
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Creates a non-root user with an explicit UID
RUN adduser --uid ${UID} --disabled-password --gecos "" cm_user && \
    chown cm_user:cm_user /app

# Copy python dependencies from builder using cm_user as owner
COPY --from=builder --chown=cm_user:cm_user /app/.venv /app/.venv

# Add virtual environment to PATH
ENV PATH="/app/.venv/bin:$PATH"

# now copy all (but .dockerignore rules) with cm_user as proprietary
COPY --chown=cm_user:cm_user . .

ENV USER=cm_user
ENV PORT=9001
ENTRYPOINT ["python", "-m", "scripts.entrypoint"]
CMD ["sh", "-c", "exec daphne -p 9001 -b 0.0.0.0 --proxy-headers -v ${DAPHNE_VERBOSITY:-0} cousinsmatter.asgi:application"]

VOLUME ["/app/data", "/app/media"]
