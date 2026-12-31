# Review API. The model, index and corpus are private, so they are mounted, never copied:
#   docker build -f infra/api.Dockerfile -t relens-api .
#   docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD:/project:ro" relens-api
FROM python:3.11-slim-bookworm
ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/opt/huggingface
WORKDIR /app
COPY requirements-ml.txt requirements-ai.txt ./
RUN pip install --no-cache-dir -r requirements-ai.txt
COPY scripts ./scripts
COPY relens ./relens
# Store the pinned embedding model in the image; the running container then needs no download.
RUN python -c "from relens.ai.embed import Embedder; Embedder()"
ENV HF_HUB_OFFLINE=1 RELENS_ROOT=/project
RUN useradd --system --no-create-home relens
USER relens
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=30s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# Access logs would record search queries, which are part of the URL.
CMD ["uvicorn", "--factory", "relens.api.app:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
