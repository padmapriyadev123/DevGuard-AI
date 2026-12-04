"""Isolated patch testing. Every run returns {passed, category, output, duration}.
passed: True (good), False (the PATCH is bad), None (could not test: NOT the patch's fault).
category: pass | test_failure | invalid_patch | verification_failed | environment | timeout | no_tests | infrastructure"""
import os, re, shutil, subprocess, sys, tempfile, time
import xml.etree.ElementTree as ET
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample_app")
PREFLIGHT_MODULES = ("flask", "pytest")   # missing => environment problem, never a patch problem
# Only these environment variables reach sandboxed code. API keys / webhook URLs are deliberately NOT here.
SAFE_ENV = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME",
            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "VIRTUAL_ENV", "PYTHONPATH"}

def _cleanup(path):
    """Delete a sandbox folder. Retries because Windows may briefly lock files after a process exits."""
    for _ in range(3):
        try: shutil.rmtree(path); return
        except FileNotFoundError: return
        except OSError: time.sleep(0.2)
    shutil.rmtree(path, ignore_errors=True)

def _prep(fix, tmp, name="sample_app", apply_patch=True):
    """Copy the sample app into tmp/name (optionally apply the patch) and build a minimal environment."""
    dst = os.path.join(tmp, name)
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    with open(os.path.join(dst, "pytest.ini"), "w") as f: f.write("[pytest]\n")   # ignore any outside pytest config
    if apply_patch:
        p = os.path.join(dst, "app.py")
        with open(p, encoding="utf-8") as f: s = f.read()
        if fix["old"] not in s: raise ValueError("patch context not found in the sample app")
        with open(p, "w", encoding="utf-8", newline="\n") as f: f.write(s.replace(fix["old"], fix["new"], 1))
    env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV}
    env.update(DEVGUARD_LOG=os.path.join(tmp, "sandbox.log"), PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return dst, env

# On Linux/macOS the sandboxed Python first lowers its own OS limits (memory, CPU seconds, written file size), then replaces itself
# with the real command. (A wrapper is used instead of preexec_fn, which is unsafe in a multi-threaded server.)
_LIMITER = ("import os,sys\ntry:\n import resource\n m=int(sys.argv[1])*1048576\n resource.setrlimit(resource.RLIMIT_AS,(m,m))\n"
            " resource.setrlimit(resource.RLIMIT_CPU,(int(sys.argv[2]),int(sys.argv[2])))\n f=int(sys.argv[3])*1048576\n resource.setrlimit(resource.RLIMIT_FSIZE,(f,f))\n"
            "except Exception: pass\nos.execv(sys.executable,[sys.executable]+sys.argv[4:])")
def _limits_enabled(): return os.name == "posix" and os.environ.get("DEVGUARD_SANDBOX_LIMITS", "1").strip().lower() not in ("0", "false", "no", "off")
def _sub(args, dst, env, timeout):
    cmd = [sys.executable] + args
    if _limits_enabled():
        mem = os.environ.get("DEVGUARD_SANDBOX_MEM_MB", "2048")
        cmd = [sys.executable, "-c", _LIMITER, mem if mem.isdigit() else "2048", str(int(timeout) + 5), "50"] + args
    r = subprocess.run(cmd, cwd=dst, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, r.stdout + r.stderr

def _parse_junit(path, scrub=lambda s: s):
    """Per-test results from pytest's JUnit XML: [{name, status: passed|failed|skipped, ms, message}]. Unreadable report -> []."""
    try: root = ET.parse(path).getroot()
    except (OSError, ET.ParseError): return []
    out = []
    for tc in root.iter("testcase"):
        st, msg = "passed", ""
        for tag, status in (("failure", "failed"), ("error", "failed"), ("skipped", "skipped")):
            el = tc.find(tag)
            if el is not None: st, msg = status, scrub((el.get("message") or el.text or "").strip().splitlines()[0] if (el.get("message") or el.text or "").strip() else "")[:300]; break
        out.append(dict(name=((tc.get("classname") or "").split(".")[-1] + "::" if tc.get("classname") else "") + (tc.get("name") or "?"), status=st, ms=round(float(tc.get("time") or 0) * 1000, 1), message=msg))
    return out

def _preflight(dst, env, timeout):
    """Can this Python run the sandbox at all? Returns an error text or None."""
    code = ("import importlib.util,sys\nbad=[m for m in %r if importlib.util.find_spec(m) is None]\n"
            "print(','.join(bad))\nsys.exit(1 if bad else 0)" % (PREFLIGHT_MODULES,))
    rc, out = _sub(["-c", code], dst, env, timeout)
    return None if rc == 0 else f"missing Python packages: {out.strip()[-200:]}. Run: pip install -r requirements.txt"

PYTEST = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir=.", "test_sample.py"]

def _classify_pytest(rc, out, fix, tmp, env, timeout):
    if rc == 0: return True, "pass", out
    if rc == 1: return False, "test_failure", out                      # tests ran and some failed
    if rc == 2:
        # Collection error (pytest could not import the tests). Is it the PATCH or the SANDBOX?
        # Ask the same question about the UNPATCHED copy: if it loads fine, the patch broke it.
        bdst, benv = _prep(fix, tmp, "baseline", apply_patch=False)
        brc, _ = _sub(PYTEST + ["--collect-only"], bdst, benv, timeout)
        if brc == 0: return False, "invalid_patch", "patched app cannot be imported (the original can): " + out
        return None, "environment", "collection fails even WITHOUT the patch, so this is an environment problem: " + out
    if rc == 5: return None, "no_tests", "pytest collected no tests: " + out
    return None, "infrastructure", f"pytest exit code {rc} (internal or usage error): " + out

def _run(fix, args, timeout, mode):
    t0, tmp = time.time(), None
    def scrub(out):
        if tmp: out = out.replace(tmp, "<sandbox>")
        out = re.sub(r"[^\s'\"(]*devguard_sandbox_\w+", "<sandbox>", out)
        home = os.path.expanduser("~")
        return out.replace(home, "~") if len(home) > 3 else out
    def res(passed, cat, out, tests=None):
        if tmp: out = out.replace(tmp, "<sandbox>")
        out = re.sub(r"[^\s'\"(]*devguard_sandbox_\w+", "<sandbox>", out)      # also catches 8.3 / odd path spellings
        home = os.path.expanduser("~")
        if len(home) > 3: out = out.replace(home, "~")                          # do not leak the user name in stored output
        return dict(passed=passed, category=cat, output=out[-1500:], duration=time.time() - t0, tests=tests or [])
    try:
        tmp = tempfile.mkdtemp(prefix="devguard_sandbox_")      # created first, so `finally` always cleans it up
        dst, env = _prep(fix, tmp)
        problem = _preflight(dst, env, timeout)
        if problem: return res(None, "environment", "environment problem (not a patch failure): " + problem)
        junit = os.path.join(tmp, "junit.xml")
        rc, out = _sub(args + ([f"--junitxml={junit}"] if mode == "pytest" else []), dst, env, timeout)
        if mode == "pytest": return res(*_classify_pytest(rc, out, fix, tmp, env, timeout), tests=_parse_junit(junit, scrub))
        if rc == 0: return res(True, "pass", out)
        if rc == 3: return res(False, "verification_failed", "app still unhealthy after the patch: " + out)
        return res(False, "invalid_patch", "patched app crashed while loading or serving: " + out)
    except subprocess.TimeoutExpired: return res(None, "timeout", f"timeout after {timeout}s")
    except ValueError as e: return res(None, "infrastructure", f"patch could not be applied: {e}")
    except Exception as e: return res(None, "infrastructure", f"could not test safely: {type(e).__name__}: {e}")
    finally:
        if tmp: _cleanup(tmp)

def run_tests(fix, timeout=60):
    return _run(fix, PYTEST + ["-k", f"{fix['keyword']} or health or normal"], timeout, "pytest")

def verify(fix, timeout=30):
    """Sandbox recovery check: the patched app must answer /health AND the previously failing endpoint with 200."""
    code = ("from app import create_app\nc=create_app().test_client()\n"
            f"h=c.get('/health').status_code\ne=c.get('{fix['endpoint']}').status_code\n"
            "print('health',h,'endpoint',e)\nraise SystemExit(0 if h==200 and e==200 else 3)")
    return _run(fix, ["-c", code], timeout, "verify")
