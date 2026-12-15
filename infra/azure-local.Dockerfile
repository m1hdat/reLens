FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-azure.txt /tmp/requirements-azure.txt
RUN pip install --no-cache-dir -r /tmp/requirements-azure.txt
ENV PYSPARK_PYTHON=python SPARK_LOCAL_IP=127.0.0.1 PYTHONPATH=/workspace/scripts
WORKDIR /workspace
