"""Production recovery verification: read-only HTTP GET checks against the REAL monitored application.
This is deliberately separate from the sandbox check: the sandbox proves a patch works in a temporary copy; this proves the live
application is actually healthy now. Only GET requests are sent, only to the registered application's own address, and the
endpoint path comes from the incident record and is validated first."""
import re, time
import requests
from monitoring import apps

SLOW_LIMIT_MS = 1000.0       # same threshold the sample app uses to log SlowResponse
def safe_endpoint(p):
    p = (p or "").strip()
    return p if p.startswith("/") and re.match(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/\-]{0,199}$", p) and ".." not in p and "//" not in p else None

def _get(url, timeout):
    t = time.time()
    try: r = requests.get(url, timeout=timeout, allow_redirects=False, headers={"User-Agent": "DevGuard-AI-verifier", "X-DevGuard-Probe": "1"}); return r.status_code, (time.time() - t) * 1000, None
    except requests.RequestException as e: return None, (time.time() - t) * 1000, f"{type(e).__name__}"

def verify(app, endpoint=None, check_latency=False, timeout=5.0):
    """Return {passed, category, output, duration, tests}. passed: True = live app healthy, False = still failing/unreachable."""
    t0, checks = time.time(), []
    targets = [("health", app["health_path"])]
    ep = safe_endpoint(endpoint)
    if ep and ep != app["health_path"]: targets.append(("affected endpoint", ep))
    for name, path in targets:
        code, ms, err = _get(apps.url_for(app, path), timeout)
        ok = code is not None and (code == 200 if name == "health" else code < 500)
        if ok and check_latency and name != "health" and ms > SLOW_LIMIT_MS: ok = False; err = f"took {ms:.0f} ms (limit {SLOW_LIMIT_MS:.0f} ms)"
        checks.append(dict(name=f"{name}: GET {path}", status="passed" if ok else "failed", http_status=code, ms=round(ms, 1), message=err or ("" if ok else f"HTTP {code}")))
    ok = all(c["status"] == "passed" for c in checks)
    unreachable = any(c["http_status"] is None for c in checks)
    out = "; ".join(f"{c['name']} -> {c['http_status'] if c['http_status'] is not None else 'no answer'} ({c['ms']} ms){' ' + c['message'] if c['message'] and c['status'] == 'failed' else ''}" for c in checks)
    return dict(passed=ok, category="pass" if ok else "unreachable" if unreachable else "still_failing", output=out, duration=time.time() - t0, tests=checks)
