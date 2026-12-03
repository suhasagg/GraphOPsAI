FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY graphops ./graphops
RUN pip install --no-cache-dir . && groupadd -g 10001 graphops && useradd -u 10001 -g graphops -M graphops && mkdir -p /data && chown graphops:graphops /data
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "graphops.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "32"]
