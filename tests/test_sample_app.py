"""The 5 tests inside sample_app/test_sample.py describe CORRECT behaviour. The shipped sample app has 3 seeded bugs, so on the
original they must report exactly 3 failures; with all 3 DevGuard fixes applied they must all pass."""
import os, re, shutil, subprocess, sys
from repair import fix_generator, sandbox
def _run(tmp_path, apply_fixes):
    d = tmp_path / "s"; shutil.copytree(sandbox.SRC, d, ignore=shutil.ignore_patterns("__pycache__"))
    if apply_fixes:
        s = (d / "app.py").read_text(encoding="utf-8")
        for f in fix_generator.FIXES.values(): assert f["old"] in s; s = s.replace(f["old"], f["new"], 1)
        (d / "app.py").write_text(s, encoding="utf-8")
    (d / "pytest.ini").write_text("[pytest]\n")
    env = {**os.environ, "DEVGUARD_LOG": str(tmp_path / "x.log"), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}; env.pop("PAYMENT_API_URL", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider", "test_sample.py"], cwd=d, env=env, capture_output=True, text=True, timeout=60)
    return r.stdout
def test_sample_tests_expose_exactly_the_three_seeded_bugs(tmp_path):
    out = _run(tmp_path, False); assert "3 failed, 2 passed" in out
    assert all(t in out for t in ("test_zero", "test_config", "test_db"))
def test_all_five_sample_tests_pass_when_fixes_applied(tmp_path):
    out = _run(tmp_path, True); assert re.search(r"\b5 passed\b", out) and "failed" not in out
def test_sandbox_test_selection_covers_all_five_sample_tests():
    """run_tests selects tests with `-k '<keyword> or health or normal'`. Together the 3 fix keywords must reach EVERY sample test."""
    src = open(os.path.join(sandbox.SRC, "test_sample.py"), encoding="utf-8").read()
    names = re.findall(r"^def (test_\w+)", src, re.M); assert len(names) == 5
    kws = [f["keyword"] for f in fix_generator.FIXES.values()] + ["health", "normal"]
    assert [n for n in names if not any(k in n for k in kws)] == []
