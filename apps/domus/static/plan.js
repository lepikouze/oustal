/* Domus — the plan editor (desktop). Rooms are polygons in centimetres; the plan shows a 50 cm grid (1 m lines
   darker). Points snap to 10 cm, to the 50 cm grid with Shift held. "Ajouter" puts a rectangle of the dimensions typed;
   a room is selected with a click, moved by dragging it or with the arrow keys (10 cm, 50 cm with Shift); its
   corners are handles, the dots in the middle of its sides add a corner (an L-shaped room), Delete removes the
   selected corner. A picture of a plan goes under the drawing: "Mettre à l'échelle" asks for two points and the real
   length between them. The round markers are the items: one is dragged with the mouse, or chosen (click or Tab) and
   moved with the arrow keys; put down in another room, the item moves there; outside every room, it goes back.
   "Placement automatique" gives a chosen marker back its place worked out by Domus. Every change is saved a moment
   later (with Undo in the toast); the wheel zooms, dragging the empty plan moves it. The side list "Pièces de cet
   étage" finds a room on the plan, renames it, places a room not drawn yet, takes it off the plan or deletes it. A
   right click on a room or a marker (or the ContextMenu key, Shift+F10, on the chosen one) opens a menu of what can
   be done there; elsewhere the browser keeps its own menu. No inline script or style: everything is SVG attributes
   and classes (menus are placed with the style properties, as the core does). */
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
  var pins = (cfg.pins || []).map(function (p) { return { id: p.id, name: p.name, room: p.room, x: p.x, y: p.y, kept: !!p.kept }; });
  var selPin = null, pinFocus = false, pinKey = null, pinTimer = null, pinsDirty = {};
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
    var pr = Math.max(14, view.w / 110);
    pins.forEach(function (p) {
      var g = el("g", { "class": "dm-ed-pin" + (selPin === p ? " is-sel" : "") + (p.kept ? " is-kept" : ""), "data-pin": p.id, tabindex: "0",
        role: "button", "aria-label": p.name, "data-testid": "ed-pin-" + p.id }, svg);
      el("circle", { cx: p.x, cy: p.y, r: pr }, g);
      g.appendChild(title(p.name));
    });
    if (selPin) {
      var tag = el("text", { x: selPin.x, y: selPin.y - pr - 8, "class": "dm-ed-pin-name", "text-anchor": "middle" }, svg);
      tag.textContent = selPin.name;
    }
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
    tools(); markRows();
    if (selPin && pinFocus) {
      var n = svg.querySelector('[data-pin="' + selPin.id + '"]');
      if (n && document.activeElement !== n) { n.focus({ preventScroll: true }); }
    }
  }
  function title(text) { var n = document.createElementNS(NS, "title"); n.textContent = text; return n; }
  function tools() {
    var b = function (k) { return box.querySelector("[data-ed=" + k + "]"); };
    if (b("vertex")) { b("vertex").disabled = !sel; }
    if (b("unvertex")) { b("unvertex").disabled = !(sel && selPt >= 0 && sel.points.length > 3); }
    if (b("remove")) { b("remove").disabled = !sel; }
    if (b("measure")) { b("measure").setAttribute("aria-pressed", mode === "measure" ? "true" : "false"); }
    if (b("bgmove")) { b("bgmove").setAttribute("aria-pressed", mode === "bgmove" ? "true" : "false"); }
    if (b("pinauto")) { b("pinauto").disabled = !(selPin && selPin.kept); }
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
    clearTimeout(timer);
    var shapes = Object.keys(dirty).map(function (id) {
      var r = rooms.filter(function (x) { return String(x.id) === id; })[0];
      return { id: Number(id), points: r ? r.points : [] };
    });
    var moved = Object.keys(pinsDirty).map(function (id) { var p = pinsDirty[id]; return { id: p.id, x: p.x, y: p.y }; });
    dirty = {}; pinsDirty = {};
    if (!shapes.length) { return Promise.resolve(); }
    return window.domusSend(cfg.save, { shapes: shapes, pins: moved }, true).then(function (d) {
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      say(t("saved"));
      window.domusShow({ message: d.message, undo: d.undo });
    });
  }

  /* ---- Item markers ---- */
  function pinById(id) { return pins.filter(function (p) { return String(p.id) === String(id); })[0]; }
  function inside(x, y, P) {
    var hit = false;
    for (var i = 0, j = P.length - 1; i < P.length; j = i++) {
      if ((P[i][1] > y) !== (P[j][1] > y) && x < (P[j][0] - P[i][0]) * (y - P[i][1]) / (P[j][1] - P[i][1]) + P[i][0]) { hit = !hit; }
    }
    return hit;
  }
  function roomAt(x, y) {
    var found = null;
    rooms.forEach(function (r) { if (r.points.length >= 3 && inside(x, y, r.points)) { found = r; } });     // the one drawn last
    return found;
  }
  /* A room moved as a whole takes its items' markers with it (the saved ones are saved with the shape). */
  function shiftPins(r, dx, dy, from) {
    pins.forEach(function (p) {
      if (p.room !== r.id) { return; }
      var o = from ? from[p.id] : [p.x, p.y];
      if (!o) { return; }
      p.x = o[0] + dx; p.y = o[1] + dy;
      if (p.kept) { pinsDirty[p.id] = p; }
    });
  }
  function pinOrigins(r) {
    var out = {}; pins.forEach(function (p) { if (p.room === r.id) { out[p.id] = [p.x, p.y]; } }); return out;
  }
  function putDown(p, ox, oy, oroom) {
    var r = roomAt(p.x, p.y);
    if (!r) {
      p.x = ox; p.y = oy; draw();
      window.oustal.toast(t("pin-outside"), { error: true });
      return;
    }
    p.room = r.id;
    var before = Object.keys(dirty).length ? save() : Promise.resolve();      // the shapes first, as the server reads them
    say(t("saving"));
    before.then(function () {
      return window.domusSend(cfg.items + p.id + "/pos", { x: p.x, y: p.y, level: cfg.level }, true);
    }).then(function (d) {
      if (d._status >= 400 || d.ok === false) {
        p.x = ox; p.y = oy; p.room = oroom; draw();
        window.oustal.toast(d.message || "", { error: true }); return;
      }
      p.kept = true; say(t("saved")); draw();
      window.domusShow({ message: d.message, undo: d.undo });
    });
  }
  function pinAuto() {
    var p = selPin;
    if (!p) { return; }
    window.domusSend(cfg.items + p.id + "/pos", { auto: 1 }, true).then(function (d) {
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      if (typeof d.x === "number") { p.x = d.x; p.y = d.y; }
      p.kept = false; draw();
      window.domusShow({ message: d.message, undo: d.undo });
    });
  }
  svg.addEventListener("focusin", function (e) {
    var n = e.target.closest && e.target.closest("[data-pin]");
    if (!n) { return; }
    var p = pinById(n.getAttribute("data-pin"));
    if (p && selPin !== p) { flushPinKey(); selPin = p; sel = null; selPt = -1; pinFocus = true; draw(); }
  });
  function flushPinKey() {
    if (pinKey && selPin) { clearTimeout(pinTimer); var k = pinKey; pinKey = null; putDown(selPin, k.ox, k.oy, k.room); }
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
    var pinEl = target.closest && target.closest("[data-pin]");
    if (pinEl) {
      var pp = pinById(pinEl.getAttribute("data-pin"));
      if (pp !== selPin) { flushPinKey(); }
      selPin = pp; sel = null; selPt = -1; pinFocus = true;
      drag = { kind: "pin", start: p, ox: pp.x, oy: pp.y, room: pp.room, pin: pp };
      svg.setPointerCapture(e.pointerId); e.preventDefault(); draw(); return;
    }
    flushPinKey(); selPin = null; pinFocus = false;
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
      drag = { kind: "shape", start: p, orig: sel.points.map(function (q) { return q.slice(); }), pins: pinOrigins(sel) };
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
      sel.points = drag.orig.map(function (q) { return [q[0] + dx, q[1] + dy]; }); shiftPins(sel, dx, dy, drag.pins); draw(); return;
    }
    if (drag.kind === "pin") {
      drag.pin.x = snap(drag.ox + p.x - drag.start.x, e.shiftKey); drag.pin.y = snap(drag.oy + p.y - drag.start.y, e.shiftKey);
      if (drag.pin.x !== drag.ox || drag.pin.y !== drag.oy) { drag.moved = true; }
      draw(); return;
    }
    if (drag.kind === "bg") { bg.x = Math.round(drag.ox + p.x - drag.start.x); bg.y = Math.round(drag.oy + p.y - drag.start.y); drag.moved = true; draw(); }
  });
  function end() {
    if (!drag) { return; }
    if ((drag.kind === "pt" || drag.kind === "shape") && drag.moved) { changed(sel); }
    if (drag.kind === "bg" && drag.moved) { saveBg(); }
    if (drag.kind === "pin" && drag.moved) { putDown(drag.pin, drag.ox, drag.oy, drag.room); }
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
    if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) {
      if (keyMenu()) { e.preventDefault(); }
      return;
    }
    if (selPin) { return pinKeys(e); }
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
    else { sel.points = sel.points.map(function (q) { return [q[0] + dx, q[1] + dy]; }); shiftPins(sel, dx, dy); }
    changed(sel); draw();
  });
  /* A chosen marker: arrows move it (10 cm, 50 cm with Shift), put down a moment after the last key; Escape lets go. */
  function pinKeys(e) {
    var step = e.shiftKey ? GRID : SNAP, dx = 0, dy = 0;
    if (e.key === "ArrowLeft") { dx = -step; } else if (e.key === "ArrowRight") { dx = step; }
    else if (e.key === "ArrowUp") { dy = -step; } else if (e.key === "ArrowDown") { dy = step; }
    else if (e.key === "Escape") { flushPinKey(); selPin = null; pinFocus = false; canvas.focus(); draw(); return; }
    else { return; }
    e.preventDefault();
    if (!pinKey) { pinKey = { ox: selPin.x, oy: selPin.y, room: selPin.room }; }
    selPin.x += dx; selPin.y += dy; pinFocus = true; draw();
    clearTimeout(pinTimer);
    pinTimer = setTimeout(flushPinKey, 700);
  }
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
    else if (k === "remove" && sel) { unplace(sel); }
    else if (k === "measure") {
      mode = mode === "measure" ? "" : "measure"; measure = []; sel = null;
      if (hint && mode) { hint.lastChild.textContent = " " + t("measure"); }
      draw();
    } else if (k === "bgmove") { mode = mode === "bgmove" ? "" : "bgmove"; draw(); }
    else if (k === "ai") { readRooms(b); }
    else if (k === "pinauto") { pinAuto(); }
  });
  function unplaced(r) {
    var select = box.querySelector("[data-ed-rect] select[name=room]");
    if (!select || select.querySelector('option[value="' + r.id + '"]')) { return; }
    var o = document.createElement("option"); o.value = r.id; o.textContent = r.name;
    select.insertBefore(o, select.lastElementChild);
  }
  function option(r) { return box.querySelector('[data-ed-rect] select[name=room] option[value="' + r.id + '"]'); }
  /* "Retirer du plan": the room stays in the list, without a shape. */
  function unplace(r) {
    r.points = []; changed(r); unplaced(r); syncRow(r);
    if (sel === r) { sel = null; selPt = -1; }
    nameField(); draw();
  }
  /* A rectangle of W × H cm next to what is drawn (or in the middle of the view): "Ajouter" and "Placer". */
  function freeSpot(W, H) {
    var xs = [], y0 = null;
    rooms.forEach(function (r) { r.points.forEach(function (p) { xs.push(p[0]); y0 = y0 === null ? p[1] : Math.min(y0, p[1]); }); });
    var x = xs.length ? snap(Math.max.apply(null, xs)) : snap(view.x + view.w / 2 - W / 2);
    var y = y0 !== null ? y0 : snap(view.y + view.h / 2 - H / 2);
    return [[x, y], [x + W, y], [x + W, y + H], [x, y + H]];
  }
  function dims() {
    var w = parseFloat(String(rect.elements.w.value).replace(",", ".")), h = parseFloat(String(rect.elements.h.value).replace(",", "."));
    if (!(w > 0.2 && h > 0.2 && w < 100 && h < 100)) { window.oustal.toast("?", { error: true }); return null; }
    return [snap(w * 100), snap(h * 100)];
  }
  function placeRoom(r, W, H) {
    r.points = freeSpot(W, H); sel = r; selPt = -1;
    var o = option(r); if (o) { o.remove(); }
    nameField(); changed(r); syncRow(r);
    view = fit(); draw(); canvas.focus();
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
    var wh = dims();
    if (!wh) { return; }
    var select = rect.elements.room;
    if (select.value === "new") {
      var name = rect.elements.name.value.trim();
      if (!name) { rect.elements.name.focus(); return; }
      var points = freeSpot(wh[0], wh[1]);
      window.domusSend(box.getAttribute("data-rooms-url"), { rooms: [{ name: name, level_id: cfg.level, points: points }] }, true).then(function (d) {
        if (d._status >= 400 || d.ok === false || !d.ids) { window.oustal.toast(d.message || "", { error: true }); return; }
        var r = { id: d.ids[0], name: name, color: rooms.length % 8, points: points };
        rooms.push(r); sel = r; selPt = -1; rect.elements.name.value = ""; syncRow(r);
        window.domusShow({ message: d.message, undo: d.undo }); view = fit(); draw(); canvas.focus();
      });
    } else {
      var r = roomById(select.value);
      if (r) { placeRoom(r, wh[0], wh[1]); }
    }
  });

  /* ---- The side list "Pièces de cet étage" ---- */
  var list = box.querySelector("[data-ed-list]"), rowTpl = box.querySelector("template[data-ed-row-tpl]");
  var icons = box.querySelector("template[data-ed-icons]");
  function roomById(id) { return rooms.filter(function (r) { return String(r.id) === String(id); })[0]; }
  function rowOf(r) { return list ? list.querySelector('[data-row="' + r.id + '"]') : null; }
  function syncRow(r) {
    if (!list) { return; }
    var row = rowOf(r);
    if (!row && rowTpl) {
      row = rowTpl.content.firstElementChild.cloneNode(true);
      row.setAttribute("data-row", r.id);
      row.querySelector("[data-row-swatch]").className = "dm-swatch dm-rc" + r.color;
      list.appendChild(row);
    }
    if (!row) { return; }
    row.querySelector("[data-row-name]").textContent = r.name;
    row.querySelector("[data-side-input]").value = r.name;
    row.classList.toggle("is-unplaced", r.points.length < 3);
    row.classList.toggle("is-sel", sel === r);
    sideEmpty();
  }
  function sideEmpty() {
    var empty = box.querySelector("[data-ed-side-empty]");
    if (empty && list) { empty.hidden = !!list.children.length; }
  }
  function markRows() {
    if (!list) { return; }
    Array.prototype.forEach.call(list.children, function (row) { row.classList.toggle("is-sel", !!sel && row.getAttribute("data-row") === String(sel.id)); });
  }
  /* A room found from the list: chosen, and the view brought to it. */
  function focusRoom(r) {
    if (r.points.length < 3) {
      var select = rect.elements.room, o = option(r);
      if (o) { select.value = String(r.id); nameField(); }
      var b = rowOf(r) && rowOf(r).querySelector("[data-side=place]");
      if (b) { b.focus(); }
      return;
    }
    flushPinKey(); selPin = null; pinFocus = false;
    sel = r; selPt = -1;
    var xs = r.points.map(function (p) { return p[0]; }), ys = r.points.map(function (p) { return p[1]; });
    var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs), y0 = Math.min.apply(null, ys), y1 = Math.max.apply(null, ys);
    var cw = canvas.clientWidth || 4, ch = canvas.clientHeight || 3;
    var w = Math.max(x1 - x0 + 300, 600), h = Math.max(y1 - y0 + 300, 450);
    if (w / h < cw / ch) { w = h * cw / ch; } else { h = w * ch / cw; }
    view = { x: (x0 + x1) / 2 - w / 2, y: (y0 + y1) / 2 - h / 2, w: w, h: h };
    draw();
    if (canvas.scrollIntoView) { canvas.scrollIntoView({ block: "nearest" }); }
    canvas.focus({ preventScroll: true });
  }
  /* Rename in place: Enter or leaving the field saves, Escape gives up. */
  function startRename(r) {
    var row = rowOf(r);
    if (!row) { return; }
    var input = row.querySelector("[data-side-input]"), label = row.querySelector("[data-row-name]");
    label.hidden = true; input.hidden = false; input.value = r.name; input.focus(); input.select();
    var done = false;
    function finish(keep) {
      if (done) { return; }
      done = true;
      input.removeEventListener("keydown", onKey); input.removeEventListener("blur", onBlur);
      input.hidden = true; label.hidden = false;
      var name = input.value.trim();
      if (!keep || !name || name === r.name) { label.focus(); return; }
      window.domusSend(cfg.room_url + r.id, { name: name }, true).then(function (d) {
        if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
        r.name = name; syncRow(r);
        var o = option(r); if (o) { o.textContent = name; }
        draw(); say(t("renamed"));
        window.domusShow({ message: t("renamed"), undo: d.undo });
      });
      label.focus();
    }
    function onKey(e) {
      if (e.key === "Enter") { e.preventDefault(); finish(true); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
    }
    function onBlur() { finish(true); }
    input.addEventListener("keydown", onKey);
    input.addEventListener("blur", onBlur);
  }
  /* A room leaves this editor (deleted, or moved to another floor): its shape, its option, its row, its markers. */
  function dropRoom(r) {
    rooms = rooms.filter(function (x) { return x !== r; });
    delete dirty[r.id];
    pins = pins.filter(function (p) { return p.room !== r.id; });
    var o = option(r); if (o) { o.remove(); nameField(); }
    var row = rowOf(r); if (row) { row.remove(); }
    if (sel === r) { sel = null; selPt = -1; }
    if (selPin && selPin.room === r.id) { selPin = null; }
    sideEmpty(); draw(); canvas.focus();
  }
  function flush() { return Object.keys(dirty).length ? save() : Promise.resolve(); }
  function deleteRoom(r) {
    window.domusAsk(t("delete-confirm") + " (" + r.name + ")", function () {
      flush().then(function () { return window.domusSend(cfg.room_url + r.id, { "delete": "1" }, true); }).then(function (d) {
        if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
        dropRoom(r);
        window.domusShow({ message: d.message, undo: d.undo });
      });
    });
  }
  function moveLevel(r, lv) {
    flush().then(function () { return window.domusSend(cfg.room_url + r.id, { level_id: lv.id }, true); }).then(function (d) {
      if (d._status >= 400 || d.ok === false) { window.oustal.toast(d.message || "", { error: true }); return; }
      dropRoom(r);
      window.domusShow({ message: d.message, undo: d.undo });
    });
  }
  if (list) {
    list.addEventListener("click", function (e) {
      var b = e.target.closest("[data-side]"), row = e.target.closest("[data-row]");
      if (!b || !row) { return; }
      var r = roomById(row.getAttribute("data-row"));
      if (!r) { return; }
      var k = b.getAttribute("data-side");
      if (k === "pick") { focusRoom(r); }
      else if (k === "rename") { startRename(r); }
      else if (k === "place") { var wh = dims(); if (wh) { placeRoom(r, wh[0], wh[1]); } }
      else if (k === "unplace") { if (r.points.length >= 3) { unplace(r); } }
      else if (k === "delete") { deleteRoom(r); }
    });
  }

  /* ---- The right-click menu (desktop, in this editor only) ---- */
  var menus = [], menuAt = 0, menuBack = null;
  function desktop() { return !window.matchMedia || window.matchMedia("(min-width: 768px)").matches; }
  function iconOf(name) {
    var n = icons && icons.content.querySelector('[data-icon="' + name + '"]');
    return n ? n.firstElementChild.cloneNode(true) : null;
  }
  function closeMenus(refocus) {
    while (menus.length) { var m = menus.pop(); try { m.hidePopover(); } catch (err) { /* closed */ } m.remove(); }
    if (refocus && menuBack) { menuBack.focus({ preventScroll: true }); }
  }
  function items(m) { return Array.prototype.filter.call(m.querySelectorAll("[role=menuitem]"), function (b) { return !b.disabled; }); }
  function buildMenu(entries, label, x, y, level) {
    var m = document.createElement("div");
    m.className = "o-menu dm-ctx"; m.setAttribute("role", "menu"); m.setAttribute("aria-label", label);
    m.setAttribute("popover", "manual"); m.setAttribute("data-testid", level ? "ed-submenu" : "ed-menu");
    entries.forEach(function (en) {
      if (en === "sep") { var sep = document.createElement("div"); sep.className = "o-menu-sep"; sep.setAttribute("role", "separator"); m.appendChild(sep); return; }
      var b = document.createElement("button");
      b.type = "button"; b.className = "o-menu-row" + (en.danger ? " dm-danger" : ""); b.setAttribute("role", "menuitem"); b.tabIndex = -1;
      if (en.testid) { b.setAttribute("data-testid", en.testid); }
      var ic = en.icon && iconOf(en.icon); if (ic) { b.appendChild(ic); }
      var span = document.createElement("span"); span.className = "o-grow"; span.textContent = en.label; b.appendChild(span);
      if (en.disabled) { b.disabled = true; b.setAttribute("aria-disabled", "true"); }
      if (en.sub) {
        b.setAttribute("aria-haspopup", "menu"); b.setAttribute("aria-expanded", "false");
        var chev = iconOf("chevron-right"); if (chev) { b.appendChild(chev); } else { b.appendChild(document.createTextNode(" ▸")); }
        b.addEventListener("click", function () { openSub(b, en, level); });
      } else {
        b.addEventListener("click", function () { closeMenus(false); en.run(); });
      }
      m.appendChild(b);
    });
    m.addEventListener("keydown", function (e) { menuKeys(e, m, level); });
    document.body.appendChild(m);
    try { m.showPopover(); } catch (err) { m.setAttribute("open", ""); }
    var w = m.offsetWidth, h = m.offsetHeight;
    m.style.left = Math.max(8, Math.min(x, window.innerWidth - w - 8)) + "px";
    m.style.top = Math.max(8, Math.min(y, window.innerHeight - h - 8)) + "px";
    menus.push(m);
    var first = items(m)[0]; if (first) { first.focus(); }
    return m;
  }
  function openSub(b, en, level) {
    while (menus.length > level + 1) { var m = menus.pop(); try { m.hidePopover(); } catch (err) { /* closed */ } m.remove(); }
    var r = b.getBoundingClientRect();
    b.setAttribute("aria-expanded", "true");
    var sub = buildMenu(en.sub, en.label, r.right + 2, r.top - 4, level + 1);
    sub._parent = b;
  }
  function menuKeys(e, m, level) {
    var all = items(m), i = all.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); all[(i + 1) % all.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); all[(i - 1 + all.length) % all.length].focus(); }
    else if (e.key === "Home") { e.preventDefault(); all[0].focus(); }
    else if (e.key === "End") { e.preventDefault(); all[all.length - 1].focus(); }
    else if (e.key === "ArrowRight" && document.activeElement && document.activeElement.getAttribute("aria-haspopup")) { e.preventDefault(); document.activeElement.click(); }
    else if ((e.key === "ArrowLeft" || e.key === "Escape") && level > 0) {
      e.preventDefault(); e.stopPropagation();
      var parent = m._parent; menus.pop(); try { m.hidePopover(); } catch (err) { /* closed */ } m.remove();
      if (parent) { parent.setAttribute("aria-expanded", "false"); parent.focus(); }
    }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenus(true); }
    else if (e.key === "Tab") { e.preventDefault(); closeMenus(true); }
  }
  document.addEventListener("pointerdown", function (e) {
    if (menus.length && !menus.some(function (m) { return m.contains(e.target); })) { closeMenus(false); }
  }, true);
  document.addEventListener("contextmenu", function (e) {                  // never the browser's menu over this one
    if (menus.some(function (m) { return m.contains(e.target); })) { e.preventDefault(); }
  });
  window.addEventListener("resize", function () { closeMenus(false); });
  window.addEventListener("blur", function () { closeMenus(false); });

  function nearestEdge(P, p) {
    var best = 0, dist = Infinity, at = null;
    P.forEach(function (a, i) {
      var b = P[(i + 1) % P.length], dx = b[0] - a[0], dy = b[1] - a[1], l = dx * dx + dy * dy;
      var k = l ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l)) : 0;
      var q = [a[0] + k * dx, a[1] + k * dy], d = Math.hypot(p[0] - q[0], p[1] - q[1]);
      if (d < dist) { dist = d; best = i; at = q; }
    });
    return { i: best, at: at };
  }
  function addCorner(r, p) {
    var P = r.points, i, q;
    if (p) { var e = nearestEdge(P, p); i = e.i; q = [snap(e.at[0]), snap(e.at[1])]; }
    else {                                                                   // no point (keyboard): the longest side's middle
      var len = -1; i = 0;
      P.forEach(function (a, k) { var b = P[(k + 1) % P.length], l = Math.hypot(b[0] - a[0], b[1] - a[1]); if (l > len) { len = l; i = k; } });
      var b2 = P[(i + 1) % P.length]; q = [snap((P[i][0] + b2[0]) / 2), snap((P[i][1] + b2[1]) / 2)];
    }
    var nb = P[(i + 1) % P.length];
    if ((q[0] === P[i][0] && q[1] === P[i][1]) || (q[0] === nb[0] && q[1] === nb[1])) { q = [snap((P[i][0] + nb[0]) / 2), snap((P[i][1] + nb[1]) / 2)]; }
    P.splice(i + 1, 0, q); sel = r; selPt = i + 1; changed(r); draw(); canvas.focus();
  }
  function cornerNear(r, p) {
    var hs = Math.max(view.w / 110, 7) * 1.6, found = -1;
    r.points.forEach(function (q, i) { if (Math.hypot(q[0] - p[0], q[1] - p[1]) <= hs) { found = i; } });
    return found;
  }
  function screenOf(x, y) {
    var m = svg.getScreenCTM(), q = svg.createSVGPoint(); q.x = x; q.y = y;
    q = m ? q.matrixTransform(m) : { x: 0, y: 0 };
    return [q.x, q.y];
  }
  function roomMenu(r, x, y, p, corner) {
    var entries = [
      { label: t("rename"), icon: "pencil", testid: "ctx-rename", run: function () { startRename(r); } },
      { label: t("add-vertex-here"), icon: "spline", testid: "ctx-vertex", run: function () { addCorner(r, p); } }
    ];
    if (corner >= 0) {
      entries.push({ label: t("remove-this-vertex"), icon: "minus", testid: "ctx-unvertex", disabled: r.points.length <= 3,
                     run: function () { sel = r; selPt = corner; removeCorner(); } });
    }
    entries.push({ label: t("remove-shape-btn"), icon: "eraser", testid: "ctx-unplace", run: function () { unplace(r); } });
    if ((cfg.levels || []).length) {
      entries.push("sep", { label: t("move-level"), icon: "layers", testid: "ctx-level", sub: cfg.levels.map(function (lv) {
        return { label: lv.name, testid: "ctx-level-" + lv.id, run: function () { moveLevel(r, lv); } };
      }) });
    }
    entries.push("sep", { label: t("delete-room"), icon: "trash-2", danger: true, testid: "ctx-delete", run: function () { deleteRoom(r); } });
    menuBack = canvas; menuAt = Date.now();
    buildMenu(entries, t("ctx-room").replace("{name}", r.name), x, y, 0);
  }
  function pinMenu(pp, x, y) {
    menuBack = svg.querySelector('[data-pin="' + pp.id + '"]') || canvas; menuAt = Date.now();
    buildMenu([
      { label: t("open-item"), icon: "external-link", testid: "ctx-open", run: function () { flush().then(function () { location.href = cfg.items + pp.id; }); } },
      { label: t("pin-auto"), icon: "locate-fixed", testid: "ctx-pin-auto", disabled: !pp.kept, run: function () { selPin = pp; pinAuto(); } }
    ], pp.name, x, y, 0);
  }
  /* The keyboard: ContextMenu or Shift+F10 on the chosen room (or marker). */
  function keyMenu() {
    if (!desktop()) { return false; }
    if (selPin) {
      var a = screenOf(selPin.x, selPin.y); pinMenu(selPin, a[0] + 12, a[1] + 12); return true;
    }
    if (sel && sel.points.length >= 3) {
      var c = centre(sel.points), s2 = screenOf(c[0], c[1]);
      roomMenu(sel, s2[0], s2[1], null, selPt); return true;
    }
    return false;
  }
  svg.addEventListener("contextmenu", function (e) {
    if (!desktop() || mode) { return; }
    if (menus.length && Date.now() - menuAt < 600) { e.preventDefault(); return; }     // already opened from the key
    var target = e.target, p = pt(e), q = [p.x, p.y];
    var pinEl = target.closest && target.closest("[data-pin]");
    if (pinEl) {
      var pp = pinById(pinEl.getAttribute("data-pin"));
      if (!pp) { return; }
      e.preventDefault(); closeMenus(false);
      if (pp !== selPin) { flushPinKey(); }
      selPin = pp; sel = null; selPt = -1; pinFocus = true; draw();
      pinMenu(pp, e.clientX, e.clientY); return;
    }
    var r = null, corner = -1;
    if (target.hasAttribute("data-pt") && sel) { r = sel; corner = Number(target.getAttribute("data-pt")); }
    else if (target.hasAttribute("data-mid") && sel) { r = sel; }
    else if (target.hasAttribute("data-room")) { r = roomById(target.getAttribute("data-room")); }
    if (!r) { return; }                                                       // the empty plan: the browser's own menu
    e.preventDefault(); closeMenus(false);
    flushPinKey(); selPin = null; pinFocus = false;
    if (sel !== r) { selPt = -1; }
    sel = r;
    if (corner < 0) { corner = cornerNear(r, q); }
    selPt = corner; draw();
    roomMenu(r, e.clientX, e.clientY, q, corner);
  });
  canvas.addEventListener("contextmenu", function (e) {                     // the key on the plan itself (not on a shape)
    if (e.target !== canvas || !desktop()) { return; }
    if (menus.length && Date.now() - menuAt < 600) { e.preventDefault(); return; }
    if (keyMenu()) { e.preventDefault(); }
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
