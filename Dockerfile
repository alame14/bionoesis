FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/bionoesis
WORKDIR /app

# CPU wheels avoid the CUDA runtime and do not include model weights.
COPY requirements.txt requirements-docker.lock ./
RUN python -m pip install torch==2.15.0+cpu -c requirements-docker.lock --index-url https://download.pytorch.org/whl/cpu \
    && python -c "import torch; assert torch.__version__ == '2.15.0+cpu' and torch.version.cuda is None" \
    && python -m pip install -r requirements.txt -r requirements-docker.lock \
    && python -m pip check \
    && groupadd --gid 10001 bionoesis \
    && useradd --uid 10001 --gid 10001 --create-home bionoesis \
    && mkdir -p /data/cache /data/models \
    && chown -R 10001:10001 /data
COPY src/ ./src/
USER 10001:10001
EXPOSE 8000
CMD ["python", "src/server.py"]

FROM runtime AS tests
USER root
COPY requirements-dev.txt requirements-docker-dev.lock ./
RUN python -m pip install -r requirements-dev.txt -r requirements-docker-dev.lock \
    && python -m pip check
COPY tests/ ./tests/
COPY scripts/ ./scripts/
COPY pyproject.toml ./
COPY Dockerfile compose.yaml .dockerignore ./
USER 10001:10001
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
