# One container for lab.nusacarbon.com: the lab controller, the demo job cluster (coordinator + 4 workers), the
# 3-replica ledger (launcher + replicas) and the static dashboard, all as processes inside this container.
# Build context: the staging directory lab/deploy.sh assembles (distributed/, lab/controller/, dashboard/out/,
# data/estimation/results/ds/trace_model.json), not the whole repository.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

COPY lab/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt \
    && useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin lab \
    && mkdir -p /data && chown lab:lab /data

WORKDIR /app
COPY distributed/ /app/distributed/
COPY data/estimation/results/ds/trace_model.json /app/data/estimation/results/ds/trace_model.json
COPY lab/__init__.py /app/lab/__init__.py
COPY lab/controller/ /app/lab/controller/
COPY dashboard/out/ /app/dashboard/out/

USER lab
# Behind Caddy: rate limits key on X-Real-IP, which Caddy overwrites with the visitor's address.
ENV LAB_HOST=0.0.0.0 LAB_PORT=8080 LAB_RUN_DIR=/data LAB_STATIC_DIR=/app/dashboard/out LAB_TRUST_PROXY=1
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/lab-api/health', timeout=4)"
CMD ["python", "-m", "lab.controller"]
