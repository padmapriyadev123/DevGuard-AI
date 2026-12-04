"""Python stack-trace analysis. Pure functions, no network: parse a traceback, find the frame that most likely contains the bug,
and describe what the failing line is doing. Everything returned is derived from the text given; nothing is guessed."""
import re
FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>.+?)\s*$')
LIB_MARKERS = ("site-packages", "dist-packages", "/lib/python", "\\lib\\python", "<frozen", "importlib", "werkzeug", "flask")
SECRET = re.compile(r"(?i)\b(pass(?:word)?|secret|token|api[_-]?key|authorization|bearer)\b(\s*[=:]\s*)(\S+)")

def redact(text):
    """Remove obvious secrets from text before it is stored or displayed."""
    return SECRET.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", text or "")

def parse(tb):
    """Return dict(frames=[{file,line,func,code,is_library}], exc_type, exc_message, chained=bool). Missing parts are None/[]."""
    out = dict(frames=[], exc_type=None, exc_message=None, chained=False)
    if not tb or not isinstance(tb, str): return out
    lines = tb.splitlines(); cur = None
    for ln in lines:
        m = FRAME.match(ln)
        if m:
            cur = dict(file=m["file"], line=int(m["line"]), func=m["func"], code="", is_library=any(k in m["file"].replace("\\", "/").lower() for k in LIB_MARKERS))
            out["frames"].append(cur); continue
        if cur is not None and ln.startswith("    ") and not ln.strip().startswith(("^", "~")) and not cur["code"]: cur["code"] = ln.strip()
        if "The above exception was the direct cause" in ln or "During handling of the above exception" in ln: out["chained"] = True
    for ln in reversed(lines):                                  # last non-indented line that looks like "Type: message"
        m = re.match(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Timeout|Refused|Failure))\s*(?::\s*(.*))?$", ln.strip())
        if m and not ln.startswith(" "): out["exc_type"], out["exc_message"] = m.group(1).split(".")[-1], (m.group(2) or "").strip(); break
    return out

def culprit(parsed):
    """The innermost frame that is application code (not a library); falls back to the innermost frame."""
    fr = parsed["frames"]
    app = [f for f in fr if not f["is_library"]]
    return (app or fr or [None])[-1]

def describe_code(code):
    """Describe, from the source line alone, what kind of operation failed. Returns a short sentence or None."""
    c = (code or "").strip()
    if not c: return None
    if re.search(r"/\s*len\(|/\s*count\b|/\s*total\b|/\s*n\b", c): return "the line divides by a value (len(...) or a count) that can be zero"
    if "os.environ[" in c: return "the line reads a required environment variable with [] instead of .get()"
    if re.search(r"\.execute\(|sqlite3\.connect|cursor\(", c): return "the line runs a database query without handling database errors"
    if re.search(r"\[\s*\d+\s*\]", c): return "the line indexes into a sequence by position; the sequence may be shorter than expected"
    if re.search(r"\.(get|json)\(.*\)\[|\]\[", c): return "the line chains lookups; an intermediate value may be missing"
    if re.search(r"int\(|float\(", c): return "the line converts text to a number; the text may not be numeric"
    if "open(" in c: return "the line opens a file that may not exist or may not be readable"
    return None
