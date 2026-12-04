"""Small in-memory sliding-window rate limiter for the API (per signed-in user, or per address when anonymous).
Login and registration have their own persistent limits in auth/service.py. This limiter is per process, which is correct for
the supported single-process deployment (waitress); behind several processes put a limit on the reverse proxy as well."""
import os, threading, time
from collections import defaultdict, deque
_lock, _hits = threading.Lock(), defaultdict(deque)
def _limit(name, default):
    try: return int(float(os.environ.get(name, default)))
    except ValueError: return default
def enabled(): return os.environ.get("DEVGUARD_RATE_LIMIT", "1").strip().lower() not in ("0", "false", "no", "off")
def check(key, write, now=None):
    """Return 0 if allowed, otherwise the number of seconds to wait."""
    if not enabled(): return 0
    limit = _limit("DEVGUARD_API_WRITE_LIMIT", 120) if write else _limit("DEVGUARD_API_READ_LIMIT", 1200)   # requests per minute
    now = now or time.time(); k = (key, write)
    with _lock:
        q = _hits[k]
        while q and q[0] <= now - 60: q.popleft()
        if len(q) >= limit: return max(1, int(q[0] + 60 - now) + 1)
        q.append(now)
        if len(_hits) > 5000:                                          # bound memory: drop idle keys
            for kk in [x for x, v in _hits.items() if not v or v[-1] <= now - 60]: _hits.pop(kk, None)
    return 0
def reset():
    with _lock: _hits.clear()
