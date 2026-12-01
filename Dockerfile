# syntax=docker/dockerfile:1
# JobFit Agent - CPU image (Gradio UI on port 7860)

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    HF_HOME=/home/jobfit/.cache/huggingface \
    GRADIO_ANALYTICS_ENABLED=False \
    LMSTUDIO_BASE_URL=http://host.docker.internal:1234/v1

# Non-root user (uid 1000 also matches Hugging Face Spaces)
RUN useradd --create-home --uid 1000 jobfit \
    && mkdir -p /app \
    && chown jobfit:jobfit /app
WORKDIR /app

# CPU-only PyTorch first, so sentence-transformers does not pull the CUDA build
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.0.0"

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the embedding model into the image so the app starts offline
ARG EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
ENV EMBEDDING_MODEL=${EMBEDDING_MODEL}
USER jobfit
RUN python -c "import os; from sentence_transformers import SentenceTransformer; SentenceTransformer(os.environ['EMBEDDING_MODEL'])"
# The model is already in the image: skip Hugging Face network checks at runtime.
# Set HF_HUB_OFFLINE=0 if you change EMBEDDING_MODEL without rebuilding.
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

COPY --chown=jobfit:jobfit . .
RUN mkdir -p data/examples data/templates data/temp logs exports

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/', timeout=4)" || exit 1

CMD ["python", "main.py", "--host", "0.0.0.0", "--port", "7860"]
