# Dashboard UI tests (jsdom)

These run the real dashboard JavaScript against a real DevGuard server and click through the workflow
(diagnose -> sandbox test -> verify -> approve -> live check, reject, comments, settings, applications, users, role restrictions).

    cd tests/ui && npm install
    bash run.sh smoke_pages.js     # every page loads, charts/diffs render, hostile text stays text
    bash run.sh flow.js            # the interactive workflow for Admin, Engineer and Viewer

jsdom is not a browser: it does not do layout, so it cannot check how the pages LOOK (spacing, responsive breakpoints, chart appearance).
Do a visual pass in a real browser before relying on the design.
