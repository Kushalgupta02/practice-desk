FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/app/.fastembed_cache \
    OMP_NUM_THREADS=1 \
    OMP_THREAD_LIMIT=1 \
    MKL_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    tesseract-ocr \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

RUN python -c "from fastembed import TextEmbedding; from rapidocr_onnxruntime import RapidOCR; TextEmbedding(model_name='minishlab/potion-base-8M', cache_dir='/app/.fastembed_cache'); TextEmbedding(model_name='BAAI/bge-small-en-v1.5', cache_dir='/app/.fastembed_cache'); RapidOCR()"

# Pre-warm ONNX models (RapidOCR + FastEmbed) into image layer so cold starts are fast
RUN python -c "from rapidocr_onnxruntime import RapidOCR; RapidOCR(); from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"

COPY backend/app /app/app
COPY backend/tests /app/tests
COPY fixtures /app/fixtures

RUN mkdir -p /app/storage

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
