import json
import config
from analyzer import log_analyzer
from database import db
from incidents import manager
from incidents.fingerprint import make
from monitoring.monitor import Monitor
REC = dict(error_type="ZeroDivisionError", message="division by zero", file="app.py", function="calculate_average", endpoint="/x")
def test_fingerprint_ignores_numbers(): assert make("T", "f", "fn", "took 3s") == make("T", "f", "fn", "took 9s")
def test_duplicates_suppressed_and_new_after_resolved():
    a, created = manager.report(REC); b, created2 = manager.report(REC)
    assert a == b and created and not created2 and manager.get(a)["occurrence_count"] == 2
    db.run("UPDATE incidents SET status='RESOLVED' WHERE id=?", (a,))   # test setup only; real code must use legal transitions
    c, created3 = manager.report(REC)
    assert created3 and c != a
def test_malformed_logs_skipped():
    assert log_analyzer.parse_line("garbage{") is None and log_analyzer.parse_line('{"x":1}') is None
    mon = Monitor(check_health=False)
    with open(config.log_path(), "w") as f: f.write("junk\n" + json.dumps(dict(REC, level="ERROR")) + "\n\n[1,2]\n")
    found = mon.scan()
    assert len(found) == 1 and db.val("SELECT COUNT(*) FROM monitoring_events WHERE kind='malformed_logs'") == 1
