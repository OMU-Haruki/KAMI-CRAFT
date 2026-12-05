FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY engine /app/engine
COPY api /app/api
RUN pip install -c /app/api/constraints.txt /app/engine /app/api

# the samples and their prepared results (samples/baked); the one-time sample work happens now
COPY samples /app/samples
ENV KAMICRAFT_SAMPLES=/app/samples KAMICRAFT_DATA=/data/jobs
RUN mkdir -p /data/jobs && python -m kamicraft_api.prepare

EXPOSE 8000
# hosts such as Render say which port to listen on through PORT
CMD ["sh", "-c", "exec uvicorn kamicraft_api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
