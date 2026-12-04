import os, threading, time
import config, settings_store
from analyzer import log_analyzer
from database import db
from incidents import manager, retry
from monitoring import apps, metrics
from verification import health_check

class Monitor:
    """Watches every active registered application: health check (with retry/backoff), metrics sample, and new JSON log lines."""
    def __init__(self, check_health=True):
        self.check_health, self.stop_evt, self.thread = check_health, threading.Event(), None
        self.offsets, self._last_housekeeping = {}, 0.0
        for a in apps.list_apps(active_only=True): self.offsets[a["id"]] = self._log_size(a)        # only watch NEW log lines
    @property
    def running(self): return bool(self.thread and self.thread.is_alive())
    @staticmethod
    def _log_size(a): return os.path.getsize(a["log_path"]) if a.get("log_path") and os.path.exists(a["log_path"]) else 0

    def _event(self, kind, code=None, ms=None, detail="", app_id=None):
        db.run("INSERT INTO monitoring_events(ts,kind,status_code,response_ms,detail,app_id) VALUES(?,?,?,?,?,?)", (time.time(), kind, code, ms, detail, app_id))

    def _prev_state(self, app_id):
        r = db.rows("SELECT kind,status_code FROM monitoring_events WHERE kind IN ('health','health_down') AND COALESCE(app_id,?)=? ORDER BY id DESC LIMIT 1", (apps.default_id(), app_id))
        return None if not r else ("up" if r[0]["kind"] == "health" and r[0]["status_code"] == 200 else "down")

    def _health(self, found, a):
        n = []; prev = self._prev_state(a["id"]); aid = a["id"]
        def on_retry(i, delay, e): n.append(i); self._event("retry", detail=f"attempt {i}, next wait {delay}s: {e}", app_id=aid)
        try:
            res, _ = retry.call(health_check.check, apps.url_for(a, a["health_path"]), attempts=4, base=0.5, on_retry=on_retry)
            self._event("health", res["status"], res["ms"], "ok" if res["ok"] else "bad status", aid)
            if n: self._event("retry_recovered", detail=str(len(n)), app_id=aid)
            if res["ok"] and prev == "down":
                self._event("health_up", detail="UP: health check succeeded again after being DOWN", app_id=aid)
                try: manager.auto_recover_availability(aid)
                except Exception as e: self._event("monitor_error", detail=f"auto-recover failed: {type(e).__name__}", app_id=aid)
            if res["ok"]:
                try: metrics.collect(a)               # request/latency/CPU/memory counters, when the app exposes them
                except Exception as e: self._event("monitor_error", detail=f"metrics failed: {type(e).__name__}", app_id=aid)
            else:
                self._event("health_down", detail=f"DOWN: health returned HTTP {res['status']}", app_id=aid)
                found.append(manager.report(self._down(a, "health returned HTTP %s" % res["status"]), app_id=aid))
        except retry.RetryExhausted as e:
            self._event("retry_exhausted", detail=str(e.last), app_id=aid)
            self._event("health_down", detail=f"DOWN: health check failed after {e.retries} retries: {e.last}", app_id=aid)
            found.append(manager.report(self._down(a, "health check failed after retries"), retries=e.retries, app_id=aid))
        except Exception as e:      # permanent error (e.g. invalid SAMPLE_APP_URL): not retried, but still recorded as DOWN
            self._event("health_down", detail=f"DOWN: health check could not run: {type(e).__name__}: {e}", app_id=aid)
            found.append(manager.report(self._down(a, "health check could not run: " + type(e).__name__), app_id=aid))
    @staticmethod
    def _down(a, msg):
        return dict(error_type="ApplicationUnavailable", message=msg, file="sample_app" if a["is_default"] else a["name"], function="health", endpoint=a["health_path"])

    def scan(self):
        """One monitoring cycle over all active applications. Returns [(incident_id, created)]."""
        found = []
        for a in apps.list_apps(active_only=True):
            if self.check_health: self._health(found, a)
            if not a.get("log_path"): continue
            if a["id"] not in self.offsets: self.offsets[a["id"]] = self._log_size(a); continue
            recs, bad, self.offsets[a["id"]] = log_analyzer.read_new(a["log_path"], self.offsets[a["id"]])
            if bad: self._event("malformed_logs", detail=f"{bad} malformed lines skipped", app_id=a["id"])
            for r in recs: found.append(manager.report(r, app_id=a["id"]))
        return found

    def housekeeping(self):
        """Slow periodic jobs (run by the background thread only): escalation, notification retries, history pruning."""
        manager.escalate_stale()
        import notifications; notifications.retry_failed()
        if time.time() - self._last_housekeeping > 3600:
            self._last_housekeeping = time.time(); metrics.prune(settings_store.get("retention_days"))

    def start(self):
        if self.running and not self.stop_evt.is_set(): return          # already monitoring
        if self.running: self.thread.join(timeout=15)                    # a stop is still finishing: wait, then restart cleanly
        if self.running: return
        self.stop_evt.clear()
        def loop():
            while not self.stop_evt.is_set():
                try: self.scan()
                except Exception as e:           # the monitor must never die
                    try: self._event("monitor_error", detail=str(e))
                    except Exception: pass
                try: self.housekeeping()
                except Exception as e:
                    try: self._event("monitor_error", detail="housekeeping: " + str(e))
                    except Exception: pass
                self.stop_evt.wait(config.interval())
        self.thread = threading.Thread(target=loop, daemon=True); self.thread.start()
    def stop(self): self.stop_evt.set()
