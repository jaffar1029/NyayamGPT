# syntax=docker/dockerfile:1
FROM python:3.11-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
FROM base AS dependencies
COPY requirements.production.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-compile --no-deps \
    --index-url https://download.pytorch.org/whl/cpu torch==2.9.1+cpu \
    && /opt/venv/bin/pip install --no-compile -r requirements.production.txt \
    && /opt/venv/bin/pip check

FROM base
ENV PATH=/opt/venv/bin:$PATH ENVIRONMENT=production DEBUG=false PORT=8080 \
    EMBEDDING_MODEL=/srv/model EMBEDDING_DIMENSION=384 VECTOR_DB_PATH=./data/vectorstore \
    LLM_PROVIDER=groq LLM_FALLBACK_PROVIDER=none REDIS_URL="" \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 ANONYMIZED_TELEMETRY=False \
    OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false HOME=/tmp
COPY --from=dependencies /opt/venv /opt/venv
COPY app/ app/
COPY migrations/ migrations/
COPY alembic.ini scripts/runtime_hashes.json ./
COPY .runtime/model/ model/
COPY --chown=10001:10001 .runtime/data/ data/
USER 10001:10001
RUN --network=none python -c "import json,hashlib,pathlib,torch; assert torch.version.cuda is None; assert all(hashlib.file_digest(open(p,'rb'),'sha256').hexdigest()==h for p,h in json.load(open('runtime_hashes.json')).items()); import app.main"
EXPOSE 8080
CMD ["sh","-c","exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --no-access-log --no-proxy-headers"]
