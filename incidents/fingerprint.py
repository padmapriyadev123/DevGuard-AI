import hashlib, re
def normalize(msg):
    """Replace numbers/hex ids so 'timeout after 3s' and 'timeout after 9s' match."""
    m = re.sub(r"0x[0-9a-f]+|\d+", "N", str(msg).lower())
    return re.sub(r"\s+", " ", m).strip()[:120]
def make(error_type, file, function, message, scope=""):
    """scope separates identical errors of different applications; it is empty for the default app so existing fingerprints are unchanged."""
    return hashlib.sha1((f"{error_type}|{file}|{function}|{normalize(message)}" + (f"|app:{scope}" if scope else "")).encode()).hexdigest()[:12]
