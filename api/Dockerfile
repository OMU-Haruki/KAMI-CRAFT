FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY engine /app/engine
COPY api /app/api
RUN pip install /app/engine /app/api

# samples are generated on first start if this folder is empty
COPY samples /app/samples
ENV KAMICRAFT_SAMPLES=/app/samples KAMICRAFT_DATA=/data/jobs
RUN mkdir -p /data/jobs

EXPOSE 8000
CMD ["uvicorn", "kamicraft_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
