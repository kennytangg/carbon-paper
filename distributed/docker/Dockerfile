# Coordinator and worker image. Build from the repository root:
#   docker build -f distributed/docker/Dockerfile -t ds-cluster .
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
WORKDIR /app
COPY distributed/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY estimation/__init__.py estimation/runner.py estimation/
COPY estimation/backends/__init__.py estimation/backends/pc.py estimation/backends/
COPY distributed/cluster distributed/cluster
COPY distributed/bench distributed/bench
ENTRYPOINT ["python", "-m", "distributed.cluster"]
CMD ["--help"]
