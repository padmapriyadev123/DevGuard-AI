import importlib.util, os, pytest
os.environ.setdefault("DEVGUARD_SECRET_KEY", "test-secret-key-for-the-test-suite-only-0123456789")
def pytest_sessionstart(session):
    missing = [m for m in ("flask", "requests", "dotenv") if importlib.util.find_spec(m) is None]
    if missing:   # fail loudly with the real reason instead of confusing sandbox failures
        pytest.exit(f"Missing packages {missing} in this Python ({__import__('sys').executable}). Run: pip install -r requirements.txt", returncode=3)
@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVGUARD_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("DEVGUARD_LOG", str(tmp_path / "s.log"))
    monkeypatch.setenv("DEVGUARD_AUDIT_LOG", str(tmp_path / "audit.log"))
    from database import db; db.init()
    import ratelimit; ratelimit.reset()        # the in-memory API rate limiter must not carry counters between tests
    from auth import service; monkeypatch.setattr(service, "PBKDF2_ITERATIONS", 1000)     # fast hashing in tests only

# ---------- OTP / email verification test support ----------
class Mailbox:
    """Captures every email the app tries to send (no network). `.code()` returns the newest 6-digit code that was mailed."""
    def __init__(self): self.messages = []
    def add(self, msg, strict=False): self.messages.append(msg)
    def _text(self, m): return (m.get_body(preferencelist=("plain",)) or m).get_content()
    def to(self, n=-1): return self.messages[n]["To"]
    def text(self, n=-1): return self._text(self.messages[n])
    def codes(self):
        import re; return [m_.group(1) for m in self.messages if (m_ := re.search(r"^\s+(\d{6})\s*$", self._text(m), re.M))]
    def code(self): c = self.codes(); assert c, "no OTP email was sent"; return c[-1]
@pytest.fixture
def mailbox(monkeypatch):
    """SMTP is 'configured' (Gmail-style) and every message is captured instead of being sent."""
    for k, v in dict(DEVGUARD_SMTP_HOST="smtp.gmail.com", DEVGUARD_SMTP_PORT="587", DEVGUARD_SMTP_TLS="starttls", DEVGUARD_SMTP_USER="devguard@gmail.com",
                     DEVGUARD_SMTP_PASSWORD="abcd efgh ijkl mnop", DEVGUARD_SMTP_FROM="devguard@gmail.com").items(): monkeypatch.setenv(k, v)
    import notifications; box = Mailbox(); monkeypatch.setattr(notifications, "_smtp_deliver", lambda msg, strict=False: box.add(msg, strict))
    from incidents import retry; monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    return box
