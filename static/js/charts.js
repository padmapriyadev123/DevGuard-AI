"use strict";
/* Small interactive SVG charts (no external libraries, so the strict Content-Security-Policy stays intact). Colours come from CSS classes. */
(function () {
  const { h, s } = DG; const C = (DG.charts = {});
  function mount(container, draw) {
    const render = () => container.replaceChildren(draw(Math.max(280, container.clientWidth || 600)));
    render();
    if (window.ResizeObserver) { let last = container.clientWidth; new ResizeObserver(() => { if (Math.abs(container.clientWidth - last) > 24) { last = container.clientWidth; render(); } }).observe(container); }
  }
  const nice = (max) => { if (max <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(max))); const f = max / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p; };
  const ticks = (lo, hi, n) => Array.from({ length: n + 1 }, (_, i) => lo + ((hi - lo) * i) / n);
  const tipBox = (wrap) => { const t = h("div", { class: "tip", hidden: true }); wrap.appendChild(t); return t; };
  function placeTip(tip, wrap, evx, evy) { tip.hidden = false; const w = tip.offsetWidth || 120; tip.style.left = Math.min(Math.max(0, evx + 12), Math.max(0, wrap.clientWidth - w - 4)) + "px"; tip.style.top = Math.max(0, evy - 10) + "px"; }

  /** line({series:[{name,cls,points:[[x,y]...]}], xFmt, yFmt, height, yMin, yMax, area}) - x are unix seconds or numbers */
  C.line = (container, o) => {
    const wrap = h("div", { class: "chart-wrap" }); container.replaceChildren(wrap);
    const all = o.series.flatMap((x) => x.points); if (!all.length) { wrap.appendChild(DG.empty("No data in this period", o.emptyText)); return; }
    mount(wrap, (W) => {
      const H = o.height || 200, m = { l: 48, r: 12, t: 10, b: 24 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
      const xs = all.map((p) => p[0]), x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1), ymaxRaw = Math.max(...all.map((p) => p[1]), 0);
      const y0 = o.yMin != null ? o.yMin : 0, y1 = o.yMax != null ? o.yMax : nice(ymaxRaw * 1.1 || 1);
      const X = (x) => m.l + ((x - x0) / (x1 - x0)) * iw, Y = (y) => m.t + ih - ((y - y0) / (y1 - y0 || 1)) * ih;
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "chart", class: "chart" });
      ticks(y0, y1, 4).forEach((t) => svg.append(s("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t), class: "grid" }), s("text", { x: m.l - 6, y: Y(t) + 4, class: "axis", "text-anchor": "end" }, (o.yFmt || ((v) => DG.num(v, v < 10 ? 1 : 0)))(t))));
      ticks(x0, x1, Math.min(4, Math.max(1, Math.floor(iw / 110)))).forEach((t) => svg.append(s("text", { x: X(t), y: H - 6, class: "axis", "text-anchor": "middle" }, (o.xFmt || DG.clock)(t))));
      o.series.forEach((se) => {
        if (!se.points.length) return; const d = se.points.map((p, i) => (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join(" ");
        if (o.area) svg.append(s("path", { d: d + ` L${X(se.points[se.points.length - 1][0])} ${Y(y0)} L${X(se.points[0][0])} ${Y(y0)} Z`, class: "area " + se.cls }));
        svg.append(s("path", { d, class: "ln " + se.cls, fill: "none" })); if (se.points.length === 1) svg.append(s("circle", { cx: X(se.points[0][0]), cy: Y(se.points[0][1]), r: 3.5, class: "dot " + se.cls }));
      });
      const cross = s("line", { y1: m.t, y2: m.t + ih, class: "cross", hidden: true }), tip = tipBox(wrap); const dots = o.series.map((se) => s("circle", { r: 4, class: "dot " + se.cls, hidden: true })); svg.append(cross, ...dots);
      const overlay = s("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" });
      overlay.addEventListener("mousemove", (ev) => {
        const r = svg.getBoundingClientRect(), px = ev.clientX - r.left, xv = x0 + ((px - m.l) / iw) * (x1 - x0); let best = null;
        o.series.forEach((se, i) => { let b = null; se.points.forEach((p) => { if (!b || Math.abs(p[0] - xv) < Math.abs(b[0] - xv)) b = p; }); if (b && (!best || Math.abs(b[0] - xv) < Math.abs(best.x - xv))) best = { x: b[0] }; se._b = b; });
        if (!best) return; cross.setAttribute("x1", X(best.x)); cross.setAttribute("x2", X(best.x)); cross.removeAttribute("hidden");
        o.series.forEach((se, i) => { if (se._b) { dots[i].setAttribute("cx", X(se._b[0])); dots[i].setAttribute("cy", Y(se._b[1])); dots[i].removeAttribute("hidden"); } });
        tip.replaceChildren(h("b", {}, (o.tipX || DG.time)(best.x)), o.series.filter((se) => se._b).map((se) => h("div", {}, h("i", { class: "sw " + se.cls }), se.name + ": " + (o.tipY || o.yFmt || DG.num)(se._b[1])))); placeTip(tip, wrap, px, ev.clientY - r.top);
      });
      overlay.addEventListener("mouseleave", () => { cross.setAttribute("hidden", ""); dots.forEach((d) => d.setAttribute("hidden", "")); tip.hidden = true; });
      svg.append(overlay); return svg;
    });
    if (o.series.length > 1) wrap.after(h("div", { class: "legend" }, o.series.map((se) => h("span", {}, h("i", { class: "sw " + se.cls }), se.name))));
  };

  /** bars({data:[{label, parts:[{key,name,cls,value}]}], height}) stacked bars with tooltip */
  C.bars = (container, o) => {
    const wrap = h("div", { class: "chart-wrap" }); container.replaceChildren(wrap);
    if (!o.data.length || !o.data.some((d) => d.parts.some((p) => p.value))) { wrap.appendChild(DG.empty("No data in this period", o.emptyText)); return; }
    mount(wrap, (W) => {
      const H = o.height || 200, m = { l: 36, r: 8, t: 10, b: 28 }, iw = W - m.l - m.r, ih = H - m.t - m.b, n = o.data.length, bw = Math.max(4, Math.min(48, iw / n - 6));
      const max = nice(Math.max(...o.data.map((d) => d.parts.reduce((a, p) => a + p.value, 0)), 1)), Y = (v) => m.t + ih - (v / max) * ih;
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "bar chart", class: "chart" }), tip = tipBox(wrap);
      ticks(0, max, Math.min(4, max)).forEach((t) => svg.append(s("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t), class: "grid" }), s("text", { x: m.l - 6, y: Y(t) + 4, class: "axis", "text-anchor": "end" }, DG.num(t))));
      o.data.forEach((d, i) => {
        const cx = m.l + (iw / n) * (i + 0.5); let acc = 0;
        d.parts.forEach((p) => { if (!p.value) return; const y = Y(acc + p.value), hgt = Y(acc) - y; acc += p.value; svg.append(s("rect", { x: cx - bw / 2, y, width: bw, height: Math.max(1, hgt), class: "bar " + p.cls, rx: 2 })); });
        if (n <= 12 || i % Math.ceil(n / 8) === 0) svg.append(s("text", { x: cx, y: H - 8, class: "axis", "text-anchor": "middle" }, d.label));
        const hit = s("rect", { x: cx - iw / n / 2, y: m.t, width: iw / n, height: ih, fill: "transparent" });
        hit.addEventListener("mousemove", (ev) => { const r = svg.getBoundingClientRect(); tip.replaceChildren(h("b", {}, d.full || d.label), d.parts.filter((p) => p.value).map((p) => h("div", {}, h("i", { class: "sw " + p.cls }), `${p.name}: ${p.value}`))); placeTip(tip, wrap, ev.clientX - r.left, ev.clientY - r.top); });
        hit.addEventListener("mouseleave", () => { tip.hidden = true; }); svg.append(hit);
      });
      return svg;
    });
    const keys = new Map(); o.data.forEach((d) => d.parts.forEach((p) => keys.set(p.cls, p.name))); if (keys.size > 1) wrap.after(h("div", { class: "legend" }, [...keys].map(([c, n]) => h("span", {}, h("i", { class: "sw " + c }), n))));
  };

  /** donut({parts:[{label,value,cls}], centre}) with legend; hovering a legend entry highlights its slice */
  C.donut = (container, o) => {
    const total = o.parts.reduce((a, p) => a + p.value, 0); if (!total) { container.replaceChildren(DG.empty("No data", o.emptyText)); return; }
    const R = 52, CIRC = 2 * Math.PI * R; let off = 0; const segs = [];
    const svg = s("svg", { viewBox: "0 0 140 140", width: 140, height: 140, role: "img", "aria-label": o.label || "distribution", class: "donut" }, s("circle", { cx: 70, cy: 70, r: R, class: "donut-bg", fill: "none" }));
    o.parts.filter((p) => p.value).forEach((p) => { const len = (p.value / total) * CIRC; const c = s("circle", { cx: 70, cy: 70, r: R, fill: "none", class: "seg " + p.cls, "stroke-dasharray": `${Math.max(0, len - 1.5)} ${CIRC}`, "stroke-dashoffset": -off, transform: "rotate(-90 70 70)" }, s("title", {}, `${p.label}: ${p.value}`)); off += len; svg.append(c); segs.push([p, c]); });
    svg.append(s("text", { x: 70, y: 68, class: "donut-n", "text-anchor": "middle" }, String(total)), s("text", { x: 70, y: 86, class: "donut-l", "text-anchor": "middle" }, o.centre || "total"));
    const legend = h("ul", { class: "legend v" }, o.parts.map((p) => { const li = h("li", {}, h("i", { class: "sw " + p.cls }), h("span", {}, p.label), h("b", {}, p.value + " · " + Math.round((p.value / total) * 100) + "%")); li.addEventListener("mouseenter", () => segs.forEach(([q, c]) => c.classList.toggle("dim", q !== p))); li.addEventListener("mouseleave", () => segs.forEach(([, c]) => c.classList.remove("dim"))); return li; }));
    container.replaceChildren(h("div", { class: "donut-wrap" }, svg, legend));
  };

  /** meter(value 0..1, label): small horizontal bar used for confidence and error rate */
  C.meter = (v, cls) => h("div", { class: "meter", role: "meter", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round((v || 0) * 100) }, h("i", { class: cls || "", style: `width:${Math.round(Math.min(1, Math.max(0, v || 0)) * 100)}%` }));
})();
