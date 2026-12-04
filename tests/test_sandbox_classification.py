"""Every way a sandbox run can end, and the category/status it must produce."""
import os, shutil, tempfile
import pytest
from database import db
from incidents import manager
from repair import fix_generator, sandbox
from tests.test_recovery import _incident
ZERO = fix_generator.FIXES["ZeroDivisionError"]
def fx(**kw): return {**ZERO, **kw}

def test_genuine_test_failure_is_FAILED_test_failure():
    r = sandbox.run_tests(fx(new="    return -1\n")); assert (r["passed"], r["category"]) == (False, "test_failure")
def test_good_patch_passes():
    r = sandbox.run_tests(ZERO); assert (r["passed"], r["category"]) == (True, "pass")
def test_syntax_error_patch_is_invalid_patch():
    r = sandbox.run_tests(fx(new="    return ((\n")); assert (r["passed"], r["category"]) == (False, "invalid_patch")
def test_patch_that_breaks_import_is_invalid_patch():     # exit code 2, but the ORIGINAL app collects fine -> the patch is to blame
    r = sandbox.run_tests(fx(new="    return 0\nimport not_a_real_module_zz\n")); assert (r["passed"], r["category"]) == (False, "invalid_patch")

def _fake_src(tmp_path, test_body):
    d = tmp_path / "fake_sample"; shutil.copytree(sandbox.SRC, d, ignore=shutil.ignore_patterns("__pycache__"))
    (d / "test_sample.py").write_text(test_body); return str(d)
def test_collection_error_without_patch_is_environment_not_invalid_patch(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "SRC", _fake_src(tmp_path, "import some_missing_third_party_pkg\ndef test_health(): pass\n"))
    r = sandbox.run_tests(ZERO); assert (r["passed"], r["category"]) == (None, "environment") and "WITHOUT the patch" in r["output"]
def test_no_tests_collected_is_not_a_patch_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "SRC", _fake_src(tmp_path, "# no tests here\n"))
    r = sandbox.run_tests(ZERO); assert (r["passed"], r["category"]) == (None, "no_tests")
def test_missing_dependency_preflight(monkeypatch):
    monkeypatch.setattr(sandbox, "PREFLIGHT_MODULES", ("flask", "not_installed_pkg_xyz"))
    r = sandbox.run_tests(ZERO); assert (r["passed"], r["category"]) == (None, "environment") and "pip install" in r["output"]
def test_timeout_category():
    r = sandbox.run_tests(fx(new="    while True:\n        pass\n"), timeout=3); assert (r["passed"], r["category"]) == (None, "timeout")
def test_patch_context_missing_is_infrastructure():
    r = sandbox.run_tests(fx(old="this text is not in the file\n")); assert (r["passed"], r["category"]) == (None, "infrastructure")
def test_verification_failure_vs_crash():
    assert sandbox.verify(fx(new="    return 1 / 0\n"))["category"] == "verification_failed"      # app loads, endpoint still 500
    assert sandbox.verify(fx(new="    return ((\n"))["category"] == "invalid_patch"                 # app cannot load
    assert sandbox.verify(ZERO)["category"] == "pass"

@pytest.mark.parametrize("breaker", ["prep_value_error", "copytree_oserror", "preflight_timeout"])
def test_temp_dirs_cleaned_even_when_prep_fails(tmp_path, monkeypatch, breaker):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    if breaker == "copytree_oserror": monkeypatch.setattr(sandbox.shutil, "copytree", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    if breaker == "preflight_timeout":
        import subprocess
        monkeypatch.setattr(sandbox, "_preflight", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))
    fix = fx(old="not in file\n") if breaker == "prep_value_error" else ZERO
    assert sandbox.run_tests(fix)["passed"] is None
    assert [p for p in os.listdir(tmp_path) if p.startswith("devguard_sandbox_")] == []
def test_temp_dirs_cleaned_after_normal_run(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path)); sandbox.run_tests(ZERO); sandbox.verify(ZERO)
    assert [p for p in os.listdir(tmp_path) if p.startswith("devguard_sandbox_")] == []

def test_manager_maps_categories_to_statuses(monkeypatch):
    for res, expected in ((dict(passed=False, category="test_failure", output="x", duration=0), "FAILED"),
                          (dict(passed=None, category="environment", output="x", duration=0), "NEEDS_REVIEW")):
        monkeypatch.setattr(sandbox, "run_tests", lambda fix, res=res: res)
        iid = _incident(); manager.diagnose(iid); manager.test_fix(iid); assert manager.get(iid)["status"] == expected
        assert db.rows("SELECT category FROM test_results ORDER BY id DESC LIMIT 1")[0]["category"] == res["category"]
        db.run("DELETE FROM incidents")
