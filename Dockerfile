# MarketForge AI — Production Dockerfile
# Pinned by digest, so that a rebuild gives the same system. Dependabot proposes updates.
FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS base

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . .

RUN pip install --no-cache-dir -e .

# The models are part of the image, which avoids cold-start delays on Railway.
# A failed download fails the build.
ENV HF_HOME=/opt/models
RUN python -m spacy download en_core_web_sm
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

# The app runs without root rights and can write only to these folders.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p data outputs \
    && chown -R app:app data outputs "$HF_HOME"
USER app

# Checks that the tables and the skill taxonomy can be created (idempotent). The build has
# no database, so this uses a local SQLite file. The API creates its own tables on start.
RUN python scripts/bootstrap.py

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
