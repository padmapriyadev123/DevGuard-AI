# Deployment guide

## 1. Requirements
Python 3.12 (only version tested), `pip install -r requirements.txt`. Optional: Docker, an SMTP server / Slack / Teams webhook, an LLM API key.

## 2. Production checklist
1. `DEVGUARD_ENV=production` and a strong `DEVGUARD_SECRET_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`). Production mode refuses to start without it.
2. Serve with `python serve.py` (waitress) on `DEVGUARD_HOST`/`DEVGUARD_PORT` and put an HTTPS reverse proxy in front. Do not expose the Flask dev server.
3. Terminate TLS at the proxy, forward `X-Forwarded-Proto`/`X-Forwarded-For`, set `DEVGUARD_TRUST_PROXY=1` and `DEVGUARD_FORCE_HTTPS=1`. Cookies are `Secure` in production.
4. Create the first admin: `python create_admin.py`. Create Engineers/Viewers in the dashboard.
5. Register the applications to monitor in **Settings > Applications** (the default one comes from `SAMPLE_APP_URL`). An app needs a health URL; `/metrics` (JSON) and a JSON error log are optional.
6. Configure alert channels with environment variables (see `.env.example`), then use **Settings > Notifications > Send test**.
7. Schedule backups, e.g. cron: `0 2 * * * cd /opt/devguard && python scripts/backup_db.py --keep 14`. Copy backups off the machine. Practise a restore.

Example nginx server block:

    server {
      listen 443 ssl http2; server_name devguard.example.com;
      ssl_certificate /etc/ssl/devguard.crt; ssl_certificate_key /etc/ssl/devguard.key;
      location / { proxy_pass http://127.0.0.1:8000; proxy_set_header Host $host; proxy_set_header X-Forwarded-For $remote_addr; proxy_set_header X-Forwarded-Proto $scheme; }
    }

## 3. Docker
    cp .env.example .env            # set DEVGUARD_SECRET_KEY
    docker compose up --build
    docker compose run --rm devguard python create_admin.py
The compose file starts DevGuard (port 8000, localhost only) and the demo app, sharing the demo's log through a volume. `DEVGUARD_COOKIE_SECURE=0` is for plain-HTTP localhost; remove it behind HTTPS.
Data lives in the `devguard-data` volume (`/data`). Run backups with `docker compose exec devguard python scripts/backup_db.py --dir /data/backups`.
(The image was not built or run during development because no Docker engine was available; CI builds it and checks the health endpoint.)

## 4. Connecting your own application
* **Health:** `GET {base_url}{health_path}` must return 200 when healthy.
* **Metrics (optional):** JSON with any of `uptime_s, pid, requests_total, errors_total, avg_latency_ms, p95_latency_ms, cpu_pct, mem_pct, mem_mb, db_ok`. Counters are cumulative; a changed `pid` is treated as a restart. Missing fields are shown as "not reported", never estimated.
* **Errors (optional):** one JSON object per line in a log file readable by DevGuard, with `level:"ERROR"`, `error_type`, `message`, `file`, `function`, `endpoint` and, for the best diagnosis, `traceback` (full text). See `sample_app/app.py`.
* Code fixes are only auto-tested for the built-in catalogue (sample app). For your own code you get diagnosis, evidence and guidance.

## 5. Upgrading
Start the new version; migrations (v4, v5) add tables/columns without touching existing data. Take a backup first.

## 6. Troubleshooting
* *Dashboard says "Data is stale"*: monitoring is off or the app is unreachable; press Start monitoring.
* *No alerts*: Settings > Notifications shows which channels are configured; the delivery log shows failures (secrets are never logged).
* *429 errors*: per-user API rate limit; raise `DEVGUARD_API_*_LIMIT`.
* *Metrics "not reported"*: the app has no `/metrics`, or `psutil` is missing for CPU/memory.
