import difflib, os
APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample_app", "app.py")
FIXES = {
 "ZeroDivisionError": dict(keyword="zero", endpoint="/demo/zero",
   explanation="Return 0 when the list is empty instead of dividing by len(values)==0.",
   old="    return sum(values) / len(values)\n",
   new="    if not values:\n        return 0\n    return sum(values) / len(values)\n"),
 "KeyError": dict(keyword="config", endpoint="/demo/config",
   explanation="Use os.environ.get with a default so a missing setting does not crash the request.",
   old="    return os.environ[name]\n",
   new='    return os.environ.get(name, "http://localhost:9000")\n'),
 "OperationalError": dict(keyword="db", endpoint="/demo/db",
   explanation="Catch the database error and return an empty result instead of a 500.",
   old='    return sqlite3.connect(path).execute("SELECT * FROM missing_table").fetchall()\n',
   new='    try:\n        return sqlite3.connect(path).execute("SELECT * FROM missing_table").fetchall()\n    except sqlite3.Error:\n        return []\n'),
}
def propose(inc):
    """Return a suggested patch or None (=> manual review). Never writes to real files."""
    f = FIXES.get(inc["error_type"])
    if not f: return None
    try: src = open(APP, encoding="utf-8").read()
    except OSError: return None
    if f["old"] not in src: return None
    diff = "".join(difflib.unified_diff(f["old"].splitlines(True), f["new"].splitlines(True), "a/sample_app/app.py", "b/sample_app/app.py"))
    return {**f, "file": "sample_app/app.py", "diff": diff}
