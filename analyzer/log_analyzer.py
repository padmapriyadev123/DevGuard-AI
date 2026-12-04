import json, os
KEYS = ("error_type", "message", "file", "function", "endpoint")
def parse_line(line):
    """Return a normalized record, or None for malformed / non-error lines."""
    try: d = json.loads(line)
    except (ValueError, TypeError): return None
    if not isinstance(d, dict) or not d.get("error_type"): return None
    rec = {k: str(d.get(k) or "unknown") for k in KEYS}
    ts = d.get("ts"); rec["ts"] = float(ts) if isinstance(ts, (int, float)) else None   # when the error really happened
    if isinstance(d.get("traceback"), str) and d["traceback"].strip(): rec["traceback"] = d["traceback"][:6000]   # full stack trace, when the app logs one
    return rec

def read_new(path, offset):
    """Read only NEW bytes since offset. Returns (records, malformed_count, new_offset)."""
    if not os.path.exists(path): return [], 0, 0
    size = os.path.getsize(path)
    if size < offset: offset = 0          # log was rotated/truncated
    with open(path, "rb") as f:
        f.seek(offset); data = f.read()
    recs, bad = [], 0
    for line in data.decode("utf-8", "replace").splitlines():
        if not line.strip(): continue
        r = parse_line(line)
        if r: recs.append(r)
        else: bad += 1
    return recs, bad, offset + len(data)
