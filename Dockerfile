FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY .env.example .env.example

# Runtime data (SQLite memory + FAISS index) lives here in local/dev mode.
# In production this is replaced by the Postgres/pgvector services in
# docker-compose.yml — see VECTOR_STORE_BACKEND / MEMORY_STORE_BACKEND.
RUN mkdir -p /app/data

# Run as a non-root user. Created after the app/data dirs exist so the
# chown covers everything the process needs to read/write (the /app/data
# volume mount point included) — without this the container ran as root
# with no reason to, in an ECS/Fargate deployment that has no other
# process-isolation boundary of its own.
RUN groupadd --system synq && useradd --system --gid synq --home-dir /app --no-create-home synq \
    && chown -R synq:synq /app
USER synq

VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
