"""Production entry point: serves DevGuard with waitress (a real WSGI server; Flask's built-in server is for development only).
Run:  python serve.py        Environment: DEVGUARD_HOST (default 127.0.0.1), DEVGUARD_PORT (default 8000), DEVGUARD_THREADS (default 8).
Put it behind a reverse proxy that terminates HTTPS (see docs/DEPLOYMENT.md) and set DEVGUARD_ENV=production."""
import os
from waitress import serve
import app as devguard
if __name__ == "__main__":
    host, port = os.environ.get("DEVGUARD_HOST", "127.0.0.1"), int(os.environ.get("DEVGUARD_PORT", "8000"))
    print(f"DevGuard AI serving on http://{host}:{port}  (env={os.environ.get('DEVGUARD_ENV', 'development')})")
    serve(devguard.app, host=host, port=port, threads=int(os.environ.get("DEVGUARD_THREADS", "8")), trusted_proxy=None, ident="DevGuard")
