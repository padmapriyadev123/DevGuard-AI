import pytest
from incidents import retry
def test_backoff_1_2_4_and_exhaustion():
    sleeps, calls = [], [0]
    def f(): calls[0] += 1; raise ConnectionError("down")
    with pytest.raises(retry.RetryExhausted) as e: retry.call(f, sleep=sleeps.append)
    assert sleeps == [1, 2, 4] and calls[0] == 4 and e.value.retries == 3
def test_permanent_error_not_retried():
    calls = [0]
    def f(): calls[0] += 1; raise ValueError("bad")
    with pytest.raises(ValueError): retry.call(f, sleep=lambda s: None)
    assert calls[0] == 1
def test_recovers_after_transient():
    n = [0]
    def f():
        n[0] += 1
        if n[0] < 3: raise TimeoutError()
        return "ok"
    assert retry.call(f, sleep=lambda s: None) == ("ok", 2)
def test_ai_unavailable_falls_back_to_rules(monkeypatch):
    from analyzer import ai_diagnosis
    monkeypatch.setenv("DEVGUARD_LLM_API_KEY", "x"); monkeypatch.setenv("DEVGUARD_LLM_MODEL", "m")
    monkeypatch.setattr(ai_diagnosis.retry.time, "sleep", lambda s: None)
    monkeypatch.setattr(ai_diagnosis.requests, "post", lambda *a, **k: (_ for _ in ()).throw(ai_diagnosis.requests.ConnectionError("down")))
    d = ai_diagnosis.diagnose(dict(error_type="KeyError", message="m", file="a", function="f", endpoint="/"))
    assert d["source"] == "rule-based"
