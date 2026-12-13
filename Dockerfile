# ---- Stage 1: build the Preact reader, admin console, and pair page ----
FROM node:22-slim AS frontend-build

WORKDIR /src/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
# vite.config.ts writes to ../app/static/dist → /src/app/static/dist.
RUN npm run build


# ---- Stage 2: Python runtime (no Node.js) ----
FROM python:3.12-slim

# Z-Library CLI (github.com/heartleo/zlib) used by the zlib_cli book source.
# Pinned release, verified against the release's checksums.txt. Build with
# --build-arg ZLIB_CLI_VERSION= to skip it and provide the binary yourself.
ARG ZLIB_CLI_VERSION=v0.0.16

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    BOOKS_DIR=/books \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scripts/install_zlib_cli.py ./scripts/install_zlib_cli.py
RUN python3 scripts/install_zlib_cli.py "${ZLIB_CLI_VERSION}" /usr/local/bin

COPY app ./app
COPY --from=frontend-build /src/app/static/dist ./app/static/dist

RUN mkdir -p /data /books

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
