FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ENVIRONMENT=production \
    MODEL_CACHE=/app/.models HOME=/app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
RUN useradd --create-home --uid 10001 agent && chown agent /app
USER agent
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/.models')"
COPY app/ app/
EXPOSE 8501
HEALTHCHECK --start-period=180s --interval=30s --timeout=5s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:9999/readyz',timeout=2); u.urlopen('http://127.0.0.1:8501/_stcore/health',timeout=2)"
CMD ["python", "-m", "app.main"]
