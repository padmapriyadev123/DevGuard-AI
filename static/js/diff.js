"use strict";
/* Unified-diff viewer: side-by-side (default) or unified, with added/removed lines highlighted. */
(function () {
  const { h } = DG;
  function parse(text) {
    const rows = []; let a = 0, b = 0;
    for (const ln of (text || "").split("\n")) {
      if (ln.startsWith("---") || ln.startsWith("+++")) { rows.push({ t: "file", text: ln }); continue; }
      const m = ln.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/); if (m) { a = +m[1]; b = +m[2]; rows.push({ t: "hunk", text: ln }); continue; }
      if (ln.startsWith("-")) rows.push({ t: "del", a: a++, text: ln.slice(1) }); else if (ln.startsWith("+")) rows.push({ t: "add", b: b++, text: ln.slice(1) });
      else if (ln.startsWith(" ")) rows.push({ t: "ctx", a: a++, b: b++, text: ln.slice(1) }); else if (ln === "\\ No newline at end of file") continue;
    }
    return rows;
  }
  function pairs(rows) { // side-by-side pairing: a run of removals is shown next to the following run of additions
    const out = []; let i = 0;
    while (i < rows.length) {
      const r = rows[i];
      if (r.t === "del") { const d = []; while (rows[i] && rows[i].t === "del") d.push(rows[i++]); const ad = []; while (rows[i] && rows[i].t === "add") ad.push(rows[i++]); for (let k = 0; k < Math.max(d.length, ad.length); k++) out.push({ l: d[k], r: ad[k] }); }
      else if (r.t === "add") { out.push({ r }); i++; } else if (r.t === "ctx") { out.push({ l: r, r }); i++; } else { out.push({ head: r }); i++; }
    }
    return out;
  }
  DG.diff = (fix) => {
    const rows = parse(fix.diff); const box = h("div", { class: "diff" }); let mode = "side";
    if (!rows.some((r) => r.t === "add" || r.t === "del")) return h("div", { class: "diff" }, DG.empty("No changes in this suggestion"));
    const cell = (x, side) => x ? [h("td", { class: "ln" }, side === "l" ? x.a : x.b), h("td", { class: "code " + (x.t === "del" ? "del" : x.t === "add" ? "add" : "") }, h("span", { class: "sign" }, x.t === "del" ? "−" : x.t === "add" ? "+" : " "), x.text)] : [h("td", { class: "ln" }), h("td", { class: "code blank" })];
    function paint() {
      const body = mode === "side"
        ? h("table", { class: "dtbl side" }, h("tbody", {}, pairs(rows).map((p) => p.head ? h("tr", { class: p.head.t }, h("td", { colspan: 4 }, p.head.text)) : h("tr", {}, cell(p.l, "l"), cell(p.r, "r")))))
        : h("table", { class: "dtbl" }, h("tbody", {}, rows.map((x) => x.t === "file" || x.t === "hunk" ? h("tr", { class: x.t }, h("td", { colspan: 3 }, x.text)) : h("tr", {}, h("td", { class: "ln" }, x.a ?? ""), h("td", { class: "ln" }, x.b ?? ""), h("td", { class: "code " + (x.t === "del" ? "del" : x.t === "add" ? "add" : "") }, h("span", { class: "sign" }, x.t === "del" ? "−" : x.t === "add" ? "+" : " "), x.text)))));
      const adds = rows.filter((x) => x.t === "add").length, dels = rows.filter((x) => x.t === "del").length;
      box.replaceChildren(h("div", { class: "diff-bar" }, h("span", { class: "muted" }, fix.file || ""), h("span", { class: "add-n" }, "+" + adds), h("span", { class: "del-n" }, "−" + dels),
        h("div", { class: "seg-btns", role: "group", "aria-label": "Diff layout" }, ["side", "unified"].map((m) => h("button", { type: "button", class: "btn small" + (m === mode ? " on" : ""), "aria-pressed": m === mode, onclick: () => { mode = m; paint(); } }, m === "side" ? "Side by side" : "Unified")))), h("div", { class: "table-wrap" }, body));
    }
    paint(); return box;
  };
})();
