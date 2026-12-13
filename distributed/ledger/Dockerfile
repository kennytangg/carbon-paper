FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 && rm -rf /var/lib/apt/lists/*
COPY requirements-node.txt /app/distributed/ledger/requirements-node.txt
RUN pip install --no-cache-dir -r /app/distributed/ledger/requirements-node.txt
COPY . /app/distributed/ledger/
WORKDIR /app
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
ENTRYPOINT ["/bin/sh", "/app/distributed/ledger/docker-entrypoint.sh"]
