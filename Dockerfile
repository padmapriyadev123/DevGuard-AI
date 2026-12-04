# DevGuard AI - production image. Build:  docker build -t devguard-ai .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DEVGUARD_ENV=production DEVGUARD_HOST=0.0.0.0 DEVGUARD_PORT=8000 \
    DEVGUARD_DB=/data/devguard.db DEVGUARD_AUDIT_LOG=/data/devguard.log DEVGUARD_APP_LOG=/data/devguard_app.log
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Run as an unprivileged user. /data holds the database and logs; mount a volume there.
RUN useradd --system --uid 10001 --home /app devguard && mkdir -p /data /shared /app/backups && chown -R devguard /data /shared /app
USER devguard
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
# DEVGUARD_SECRET_KEY must be provided at run time (production mode refuses to start without it).
CMD ["python", "serve.py"]
