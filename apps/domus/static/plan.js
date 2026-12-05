/* Domus — the plan editor (desktop). Rooms are polygons in centimetres; the plan shows a 50 cm grid (1 m lines
   darker). Points snap to 10 cm, to the 50 cm grid with Shift held. "Ajouter" puts a rectangle of the dimensions typed;
   a room is selected with a click, moved by dragging it or with the arrow keys (10 cm, 50 cm with Shift); its
   corners are handles, the dots in the middle of its sides add a corner (an L-shaped room), Delete removes the
   selected corner. A picture of a plan goes under the drawing: "Mettre à l'échelle" asks for two points and the real
   length between them. Every change is saved a moment later (with Undo in the toast); the wheel zooms, dragging the
   empty plan moves it. No inline script or style: everything is SVG attributes and classes. */
(function () {
  "use strict";
  var box = document.getElementById("dm-editor");
  if (!box || !window.domusSend) { return; }
  var cfg = JSON.parse(box.getAttribute("data-editor"));
  var canvas = box.querySelector("[data-ed-canvas]");
  var status = box.querySelector("[data-ed-status]");
  var hint = box.querySelector("[data-ed-hint]");
  var NS = "http://www.w3.org/2000/svg";
  var SNAP = 10, GRID = 50;
  function t(name) { return box.getAttribute("data-t-" + name) || ""; }

  var rooms = cfg.rooms.map(function (r) { return { id: r.id, name: r.name, color: r.color, points: (r.points || []).map(function (p) { return [p[0], p[1]]; }) }; });
  var sel = null, selPt = -1, mode = "", measure = [], dirty = {}, timer = null;
  var bg = cfg.bg ? { href: cfg.bg, scale: cfg.bg_scale || 1, x: cfg.bg_x || 0, y: cfg.bg_y || 0, w: cfg.bg_w || 0, h: cfg.bg_h || 0 } : null;

  /* ---- View box: fit what there is, then wheel zoom and pan ---- */
  function fit() {
    var xs = [], ys = [];
    rooms.forEach(function (r) { r.points.forEach(function (p) { xs.push(p[0]); ys.push(p[1]); }); });
    if (bg && bg.w) { xs.push(bg.x, bg.x + bg.w * bg.scale); ys.push(bg.y, bg.y + bg.h * bg.scale); }
    if (!xs.length) { return { x: -100, y: -100, w: 1400, h: 1000 }; }
    var x0 = Math.min.apply(null, xs) - 150, y0 = Math.min.apply(null, ys) - 150;
    var x1 = Math.max.apply(null, xs) + 150, y1 = Math.max.apply(null, ys) + 150;
    return { x: x0, y: y0, w: Math.max(x1 - x0, 600), h: Math.max(y1 - y0, 450) };
  }
  var view = fit();
  var svg = el("svg", { preserveAspectRatio: "xMidYMid meet", role: "application" });
  canvas.appendChild(svg);

  function el(name, attrs, parent) {
    var n = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (parent) { parent.appendChild(n); }
    return n;
  }
  function snap(v, coarse) { var s = coarse ? GRID : SNAP; return Math.round(v / s) * s; }
  function pt(evt) {
    var p = svg.createSVGPoint(); p.x = evt.clientX; p.y = evt.clientY;
    var m = svg.getScreenCTM(); return m ? p.matrixTransform(m.inverse()) : { x: 0, y: 0 };
  }
  function meters(cm) { return (Math.round(cm) / 100).toFixed(2).replace(/\.?0+$/, "").replace(".", document.documentElement.lang === "en" ? "." : ",") + " m"; }
  function area(points) {
    var a = 0; for (var i = 0; i < points.length; i++) { var p = points[i], q = points[(i + 1) % points.length]; a += p[0] * q[1] - q[0] * p[1]; }
    return Math.abs(a) / 2 / 10000;
  }
  function centre(points) {
    var x = 0, y = 0; points.forEach(function (p) { x += p[0]; y += p[1]; }); return [x / points.length, y / points.length];
  }

  /* ---- Drawing ---- */
  function draw() {
    svg.setAttribute("viewBox", [view.x, view.y, view.w, view.h].join(" "));
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    var defs = el("defs", {}, svg);
    var pat = el("pattern", { id: "dm-g50", width: GRID, height: GRID, patternUnits: "userSpaceOnUse" }, defs);
    el("path", { d: "M " + GRID + " 0 L 0 0 0 " + GRID, fill: "none", "class": "dm-ed-grid" }, pat);
    var pat2 = el("pattern", { id: "dm-g100", width: 100, height: 100, patternUnits: "userSpaceOnUse" }, defs);
    el("rect", { width: 100, height: 100, fill: "url(#dm-g50)" }, pat2);
    el("path", { d: "M 100 0 L 0 0 0 100", fill: "none", "class": "dm-ed-grid dm-ed-grid--m" }, pat2);
    el("rect", { x: view.x - view.w, y: view.y - view.h, width: view.w * 3, height: view.h * 3, fill: "url(#dm-g100)", "data-empty": "1" }, svg);
    if (bg && bg.w) {
      var img = el("image", { href: bg.href, x: bg.x, y: bg.y, width: bg.w * bg.scale, height: bg.h * bg.scale, "class": "dm-ed-bg", preserveAspectRatio: "none",
        "data-bg": "1" }, svg);
      img.setAttributeNS("http://www.w3.org/1999/xlink", "href", bg.href);
    }
    rooms.forEach(function (r) {
      if (r.points.length < 3) { return; }
      var g = el("g", { "class": "dm-rc" + r.color }, svg);
      el("polygon", { points: r.points.map(function (p) { return p.join(","); }).join(" "), "class": "dm-ed-shape" + (sel === r ? " is-sel" : ""), "data-room": r.id }, g);
      var c = centre(r.points);
      var xs = r.points.map(function (p) { return p[0]; }), width = Math.max.apply(null, xs) - Math.min.apply(null, xs);
      var size = r.name.length * 14 <= width - 16 ? "" : (r.name.length * 9.5 <= width - 16 ? " dm-ed-label--sm" : " dm-ed-label--xs");
      var label = el("text", { x: c[0], y: c[1], "class": "dm-ed-label" + size, "text-anchor": "middle" }, g); label.textContent = r.name;
      var sub = el("text", { x: c[0], y: c[1] + 28, "class": "dm-ed-dim", "text-anchor": "middle" }, g);
      sub.textContent = area(r.points).toFixed(1).replace(".", document.documentElement.lang === "en" ? "." : ",") + " m²";
    });
    if (sel && sel.points.length >= 3) {
      var P = sel.points, c = centre(P), hs = Math.max(view.w / 110, 7);
      P.forEach(function (p, i) {
        var q = P[(i + 1) % P.length], len = Math.hypot(q[0] - p[0], q[1] - p[1]);
        var mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2, dx = mx - c[0], dy = my - c[1], d = Math.hypot(dx, dy) || 1;
        if (len >= 40) {
          var dim = el("text", { x: mx + dx / d * 26, y: my + dy / d * 26, "class": "dm-ed-dim", "text-anchor": "middle", "dominant-baseline": "middle" }, svg);
          dim.textContent = meters(len);
          el("circle", { cx: mx, cy: my, r: hs * 0.7, "class": "dm-ed-mid", "data-mid": i }, svg).appendChild(title(t("pick")));
        }
      });
      P.forEach(function (p, i) {
        el("rect", { x: p[0] - hs, y: p[1] - hs, width: hs * 2, height: hs * 2, rx: hs * 0.3, "class": "dm-ed-handle" + (i === selPt ? " is-sel" : ""), "data-pt": i }, svg);
      });
    }
    if (measure.length) {
      measure.forEach(function (m) { el("circle", { cx: m[0], cy: m[1], r: view.w / 160, "class": "dm-ed-measure-pt" }, svg); });
      if (measure.length === 2) { el("line", { x1: measure[0][0], y1: measure[0][1], x2: measure[1][0], y2: measure[1][1], "class": "dm-ed-measure" }, svg); }
    }
    svg.classList.toggle("is-measuring", mode === "measure");
    tools();
  }
  function title(text) { var n = document.createElementNS(NS, "title"); n.textContent = text; return n; }
  function tools() {
    var b = function (k) { return box.querySelector("[data-ed=" + k + "]"); };
    if (b("vertex")) { b("vertex").disabled = !sel; }
    if (b("unvertex")) { b("unvertex").disabled = !(sel && selPt >= 0 && sel.points.length > 3); }
    if (b("remove")) { b("remove").disabled = !sel; }
    if (b("measure")) { b("measure").setAttribute("aria-pressed", mode === "measure" ? "true" : "false"); }
    if (b("bgmove")) { b("bgmove").setAttribute("aria-pressed", mode === "bgmove" ? "true" : "false"); }
  }
  function say(text) { if (status) { status.textContent = text; } }

  /* ---- Saving (a moment after the last change) ---- */
  function changed(r) {
    dirty[r.id] = true;
    say(t("saving"));
    clearTimeout(timer);
    timer = setTimeout(save, 700);
  }
  function save() {
    var shapes = Object.keys(dirty).map(function (id) {
      var r = rooms.filter(function (x) { return String(x.id) === id; })[0];
      return { id: Number(id), points: r ? r.points : [] };
    });
    dirty = {};
    if (!shapes.length) { return; }
    window.domusSend(cfg.save, { shapes: shapes }, true).then(function (d) {
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      say(t("saved"));
      window.domusShow({ message: d.message, undo: d.undo });
    });
  }

  /* ---- Mouse ---- */
  var drag = null;
  svg.addEventListener("pointerdown", function (e) {
    if (e.button !== 0) { return; }
    var p = pt(e), target = e.target;
    canvas.focus();
    if (mode === "measure") {
      measure.push([p.x, p.y]);
      if (measure.length === 2) { draw(); setTimeout(scaleAsk, 30); } else { draw(); }
      return;
    }
    if (target.hasAttribute("data-pt")) {
      selPt = Number(target.getAttribute("data-pt"));
      drag = { kind: "pt", start: p }; svg.setPointerCapture(e.pointerId); draw(); return;
    }
    if (target.hasAttribute("data-mid")) {
      var i = Number(target.getAttribute("data-mid")), P = sel.points, q = P[(i + 1) % P.length];
      P.splice(i + 1, 0, [snap((P[i][0] + q[0]) / 2), snap((P[i][1] + q[1]) / 2)]);
      selPt = i + 1; changed(sel); drag = { kind: "pt", start: p }; svg.setPointerCapture(e.pointerId); draw(); return;
    }
    if (target.hasAttribute("data-room")) {
      var id = Number(target.getAttribute("data-room"));
      sel = rooms.filter(function (r) { return r.id === id; })[0]; selPt = -1;
      drag = { kind: "shape", start: p, orig: sel.points.map(function (q) { return q.slice(); }) };
      svg.setPointerCapture(e.pointerId); draw(); return;
    }
    if (mode === "bgmove" && bg) {
      drag = { kind: "bg", start: p, ox: bg.x, oy: bg.y }; svg.setPointerCapture(e.pointerId); return;
    }
    sel = null; selPt = -1;
    drag = { kind: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y };
    svg.classList.add("is-panning"); svg.setPointerCapture(e.pointerId); draw();
  });
  svg.addEventListener("pointermove", function (e) {
    if (!drag) { return; }
    var p = pt(e);
    if (drag.kind === "pan") {
      var r = svg.getBoundingClientRect(), k = Math.max(view.w / r.width, view.h / r.height);
      view.x = drag.vx - (e.clientX - drag.sx) * k; view.y = drag.vy - (e.clientY - drag.sy) * k;
      svg.setAttribute("viewBox", [view.x, view.y, view.w, view.h].join(" ")); return;
    }
    if (drag.kind === "pt") { sel.points[selPt] = [snap(p.x, e.shiftKey), snap(p.y, e.shiftKey)]; drag.moved = true; draw(); return; }
    if (drag.kind === "shape") {
      var dx = snap(p.x - drag.start.x, e.shiftKey), dy = snap(p.y - drag.start.y, e.shiftKey);
      if (dx || dy) { drag.moved = true; }
      sel.points = drag.orig.map(function (q) { return [q[0] + dx, q[1] + dy]; }); draw(); return;
    }
    if (drag.kind === "bg") { bg.x = Math.round(drag.ox + p.x - drag.start.x); bg.y = Math.round(drag.oy + p.y - drag.start.y); drag.moved = true; draw(); }
  });
  function end() {
    if (!drag) { return; }
    if ((drag.kind === "pt" || drag.kind === "shape") && drag.moved) { changed(sel); }
    if (drag.kind === "bg" && drag.moved) { saveBg(); }
    drag = null; svg.classList.remove("is-panning");
  }
  svg.addEventListener("pointerup", end);
  svg.addEventListener("pointercancel", end);
  svg.addEventListener("wheel", function (e) {
    e.preventDefault();
    var p = pt(e), k = e.deltaY > 0 ? 1.15 : 1 / 1.15;
    var w = Math.min(Math.max(view.w * k, 200), 20000), f = w / view.w;
    view.x = p.x - (p.x - view.x) * f; view.y = p.y - (p.y - view.y) * f; view.w = w; view.h = view.h * f;
    draw();
  }, { passive: false });

  /* ---- Keyboard: arrows move the corner or the room; Delete removes the corner; Escape lets go ---- */
  canvas.addEventListener("keydown", function (e) {
    if (!sel) { return; }
    var step = e.shiftKey ? GRID : SNAP, dx = 0, dy = 0;
    if (e.key === "ArrowLeft") { dx = -step; } else if (e.key === "ArrowRight") { dx = step; }
    else if (e.key === "ArrowUp") { dy = -step; } else if (e.key === "ArrowDown") { dy = step; }
    else if ((e.key === "Delete" || e.key === "Backspace") && selPt >= 0) { e.preventDefault(); removeCorner(); return; }
    else if (e.key === "Escape") { sel = null; selPt = -1; draw(); return; }
    else if (e.key === "Tab" && sel) {
      e.preventDefault(); selPt = (selPt + (e.shiftKey ? sel.points.length - 1 : 1)) % sel.points.length; draw(); return;
    } else { return; }
    e.preventDefault();
    if (selPt >= 0) { sel.points[selPt] = [sel.points[selPt][0] + dx, sel.points[selPt][1] + dy]; }
    else { sel.points = sel.points.map(function (q) { return [q[0] + dx, q[1] + dy]; }); }
    changed(sel); draw();
  });
  function removeCorner() {
    if (!sel || selPt < 0) { return; }
    if (sel.points.length <= 3) { window.oustal.toast(t("min-points"), { error: true }); return; }
    sel.points.splice(selPt, 1); selPt = -1; changed(sel); draw();
  }

  /* ---- Toolbar ---- */
  box.addEventListener("click", function (e) {
    var b = e.target.closest("[data-ed]");
    if (!b) { return; }
    var k = b.getAttribute("data-ed");
    if (k === "vertex" && sel) {
      var P = sel.points, best = 0, len = 0;
      P.forEach(function (p, i) { var q = P[(i + 1) % P.length], l = Math.hypot(q[0] - p[0], q[1] - p[1]); if (l > len) { len = l; best = i; } });
      var q = P[(best + 1) % P.length];
      P.splice(best + 1, 0, [snap((P[best][0] + q[0]) / 2), snap((P[best][1] + q[1]) / 2)]);
      selPt = best + 1; changed(sel); draw(); canvas.focus();
    } else if (k === "unvertex") { removeCorner(); }
    else if (k === "remove" && sel) {
      sel.points = []; changed(sel); unplaced(sel); sel = null; selPt = -1; draw();
    } else if (k === "measure") {
      mode = mode === "measure" ? "" : "measure"; measure = []; sel = null;
      if (hint && mode) { hint.lastChild.textContent = " " + t("measure"); }
      draw();
    } else if (k === "bgmove") { mode = mode === "bgmove" ? "" : "bgmove"; draw(); }
    else if (k === "ai") { readRooms(b); }
  });
  function unplaced(r) {
    var select = box.querySelector("[data-ed-rect] select[name=room]");
    if (!select) { return; }
    var o = document.createElement("option"); o.value = r.id; o.textContent = r.name;
    select.insertBefore(o, select.lastElementChild);
  }

  var rect = box.querySelector("[data-ed-rect]");
  function nameField() {
    var select = rect.querySelector("select[name=room]"), field = rect.querySelector(".dm-ed-newname");
    field.hidden = select.value !== "new";
  }
  rect.querySelector("select[name=room]").addEventListener("change", nameField);
  nameField();
  rect.addEventListener("submit", function (e) {
    e.preventDefault();
    var w = parseFloat(String(rect.elements.w.value).replace(",", ".")), h = parseFloat(String(rect.elements.h.value).replace(",", "."));
    if (!(w > 0.2 && h > 0.2 && w < 100 && h < 100)) { window.oustal.toast("?", { error: true }); return; }
    var W = snap(w * 100), H = snap(h * 100);
    var xs = [], y0 = null;
    rooms.forEach(function (r) { r.points.forEach(function (p) { xs.push(p[0]); y0 = y0 === null ? p[1] : Math.min(y0, p[1]); }); });
    var x = xs.length ? snap(Math.max.apply(null, xs)) : snap(view.x + view.w / 2 - W / 2);
    var y = y0 !== null ? y0 : snap(view.y + view.h / 2 - H / 2);
    var points = [[x, y], [x + W, y], [x + W, y + H], [x, y + H]];
    var select = rect.elements.room;
    if (select.value === "new") {
      var name = rect.elements.name.value.trim();
      if (!name) { rect.elements.name.focus(); return; }
      window.domusSend(box.getAttribute("data-rooms-url"), { rooms: [{ name: name, level_id: cfg.level, points: points }] }, true).then(function (d) {
        if (d._status >= 400 || d.ok === false || !d.ids) { window.oustal.toast(d.message || "", { error: true }); return; }
        var r = { id: d.ids[0], name: name, color: rooms.length % 8, points: points };
        rooms.push(r); sel = r; selPt = -1; rect.elements.name.value = "";
        window.domusShow({ message: d.message, undo: d.undo }); draw(); canvas.focus();
      });
    } else {
      var id = Number(select.value), r = rooms.filter(function (x) { return x.id === id; })[0];
      if (!r) { return; }
      r.points = points; sel = r; selPt = -1;
      select.removeChild(select.selectedOptions[0]); nameField();
      changed(r); draw(); canvas.focus();
    }
    view = fit(); draw();
  });

  /* ---- Background: scale from a known length, move ---- */
  function scaleAsk() {
    var a = measure[0], b = measure[1], drawn = Math.hypot(b[0] - a[0], b[1] - a[1]);
    var answer = window.prompt(t("measure-ask"), "");
    var real = parseFloat(String(answer || "").replace(",", ".")) * 100;
    if (!(real > 0) || drawn < 1 || !bg) { measure = []; mode = ""; draw(); return; }
    var f = real / drawn;
    bg.scale = bg.scale * f; bg.x = a[0] - (a[0] - bg.x) * f; bg.y = a[1] - (a[1] - bg.y) * f;
    measure = []; mode = ""; view = fit(); draw(); saveBg(t("scaled"));
  }
  function saveBg(message) {
    window.domusSend(cfg.scale, { bg_scale: Math.round(bg.scale * 10000) / 10000, bg_x: Math.round(bg.x), bg_y: Math.round(bg.y) }, true).then(function (d) {
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      window.domusShow({ message: message || d.message, undo: d.undo });
    });
  }

  /* ---- "Préremplir les pièces": names and areas read on the plan, to tick ---- */
  function readRooms(btn) {
    var label = btn.innerHTML; btn.disabled = true; btn.textContent = document.getElementById("dm-root").getAttribute("data-t-reading");
    window.domusSend(box.getAttribute("data-ai-url"), new FormData()).then(function (d) {
      btn.disabled = false; btn.innerHTML = label;
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      if (!d.rooms || !d.rooms.length) { window.oustal.toast(d.message || ""); return; }
      var dlg = document.getElementById("dm-ai-rooms");
      window.domusTickRooms(dlg.querySelector("[data-ai-rooms-list]"), d.rooms);
      dlg.showModal();
    }).catch(function () { btn.disabled = false; btn.innerHTML = label; });
  }

  if (box.getAttribute("data-scale-mode") === "1" && bg) {
    mode = "measure";
    if (hint) { hint.lastChild.textContent = " " + t("measure"); }
  }
  draw();
})();
