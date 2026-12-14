# One image: build the React UI with Node, then serve it and the API from Python.

FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PORT=8000 STORE_PATH=/app/data/scout.db
WORKDIR /app
COPY pyproject.toml README.md ./
COPY scout ./scout
# Editable install keeps the code in /app, next to the UI build and the samples it serves.
RUN pip install -e .
COPY samples ./samples
COPY --from=ui /ui/dist ./frontend/dist
RUN useradd --create-home scout && mkdir -p /app/data && chown scout /app/data
USER scout
EXPOSE 8000
# Render (and most hosts) pass the port in $PORT.
CMD ["sh", "-c", "uvicorn scout.api:app --host 0.0.0.0 --port ${PORT}"]
