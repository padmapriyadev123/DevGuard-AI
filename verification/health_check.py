import time, requests
def check(url, timeout=2.0):
    t = time.time(); r = requests.get(url, timeout=timeout)
    if r.status_code in (502, 503, 504): raise requests.ConnectionError(f"HTTP {r.status_code}")   # transient: retried
    return {"ok": r.status_code == 200, "status": r.status_code, "ms": (time.time() - t) * 1000}
