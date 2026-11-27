# One image for every service. docker-compose picks which service to run
# by changing the "command" (python -m services.<name>.main).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the embedding model (sentence-transformers/all-MiniLM-L6-v2, ~90 MB ONNX) into the
# image at BUILD time, so the embedding-service starts without internet access.
# Done before copying the code, so code changes do not download the model again.
# chmod: the files must be readable by the non-root `appuser` below.
ENV FASTEMBED_CACHE_PATH=/opt/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/all-MiniLM-L6-v2', cache_dir='/opt/models')" \
    && chmod -R a+rX /opt/models

COPY shared ./shared
COPY services ./services
COPY db ./db

# Run as a normal user, not root (production good practice)
RUN useradd --create-home appuser
USER appuser
