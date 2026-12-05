# Single-container CodeForge for a Hugging Face Docker Space (or any host exposing one port).
# The API serves the built SPA from the same origin, so the session cookie is first-party.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --create-home --uid 1000 user
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/ .
COPY --from=web /web/dist /app/static
RUN mkdir -p /app/data && chown -R user /app
USER user
# Demo hosting without a managed database: SQLite on the container disk, erased on restart.
# For durable hosting set CODEFORGE_DATABASE_URL to PostgreSQL and CODEFORGE_EPHEMERAL_STORAGE=false.
ENV CODEFORGE_ENVIRONMENT=production \
    CODEFORGE_COOKIE_SECURE=true \
    CODEFORGE_STATIC_DIR=/app/static \
    CODEFORGE_DATABASE_URL=sqlite:////app/data/codeforge.db \
    CODEFORGE_EPHEMERAL_STORAGE=true \
    PORT=7860
EXPOSE 7860
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
