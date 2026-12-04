"""Run this first: python check_setup.py. It shows exactly what is wrong on your PC."""
import importlib, subprocess, sys
_bad = False
print("Python:", sys.version.split()[0], "| interpreter:", sys.executable)
for m in ("flask", "requests", "pytest", "dotenv"):
    try: importlib.import_module(m); print("OK     ", m)
    except ImportError: _bad = True; print("MISSING", m, "-> run: pip install -r requirements.txt")
r = subprocess.run([sys.executable, "-m", "pytest", "-q"], capture_output=True, text=True)
print((r.stdout + r.stderr)[-1500:])
if r.returncode != 0: _bad = True; print("TESTS FAILED (exit code %d)" % r.returncode)
print("SETUP PROBLEMS FOUND" if _bad else "SETUP OK")
sys.exit(1 if _bad else 0)
