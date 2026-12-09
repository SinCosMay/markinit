FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ARG MARKINIT_RELEASE=unrecorded
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/backend MARKINIT_DB=/data/markinit.sqlite MARKINIT_PUBLIC_DEPLOYMENT=1
ENV MARKINIT_RELEASE=${MARKINIT_RELEASE}
WORKDIR /app
COPY backend/requirements.lock /app/
RUN pip install --no-cache-dir --require-hashes -r requirements.lock && useradd --system --uid 10001 markinit && install -d -o markinit -g markinit /data
COPY backend/ /app/backend/
COPY --from=frontend /build/dist /app/frontend/dist
USER markinit
EXPOSE 8000
CMD ["uvicorn", "markinit.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers", "--limit-concurrency", "96"]
