#!/bin/bash
# Dashboard UI tests. Needs Node 18+ and:  cd tests/ui && npm install
# Usage: bash tests/ui/run.sh smoke_pages.js   |   bash tests/ui/run.sh flow.js
# Starts a REAL DevGuard server (seeded users and incidents, a local fake monitored app), runs the script in jsdom against it, stops the server.
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$(dirname "$HERE")")"
cd "$ROOT"
rm -f /tmp/devguard_ui_server.log
python tests/ui/seed_server.py > /tmp/devguard_ui_server.log 2>&1 &
SP=$!        # PID of the python process itself, so the kill below really stops the server
for i in $(seq 1 60); do grep -q READY /tmp/devguard_ui_server.log 2>/dev/null && break; sleep 0.5; done
cd "$HERE" && timeout 300 node "$1"; RC=$?
kill $SP 2>/dev/null; wait $SP 2>/dev/null; exit $RC
