/* Calendar — the page script (no inline script: strict CSP). Every page works without it (links and forms); this file
   adds: event detail and editor in a dialog, quick add with a live preview, click or drag on the grid to create, drag
   to move and resize (day / week) or to another day (month), "this / following / all" for a repeating event, the side
   panel on narrow screens, scrolling the day to the morning, and toasts. Uses window.oustal (core API 1.2). */
(function () {
  "use strict";
  var doc = document;
  var root = doc.getElementById("cal-root");
  if (!root) { return; }
  root.classList.add("js");
  var base = root.getAttribute("data-base");
  var O = window.oustal || {};
  var T = function (k) { return root.getAttribute("data-t-" + k) || k; };
  var toast = function (m, o) { if (O.toast) { O.toast(m, o); } };
  var csrf = O.csrf || ((doc.querySelector('meta[name="csrf"]') || {}).content || "");
  var panel = doc.getElementById("cal-panel");
  var panelBody = panel ? panel.querySelector("[data-panel-body]") : null;

  function send(method, url, body) {
    var headers = { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" };
    var opts = { method: method, credentials: "same-origin", headers: headers };
    if (body instanceof FormData) { opts.body = body; }
    else if (body) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) { var e = new Error(data.error || data.detail || T("error")); e.data = data; throw e; }
        return data;
      });
    });
  }
  function fail(err) { toast((err && err.message) || T("error"), { error: true }); }
  function goDay(day) {
    var url = new URL(location.href);
    if (day) { url.searchParams.set("d", day); }
    if (url.pathname.indexOf(base + "/e/") === 0 || url.pathname === base + "/new" || url.pathname === base + "/search") { url = new URL(base + "/" + (day ? "?d=" + day : ""), location.href); }
    location.href = url.toString();
  }
  function withPanel(url) { return url + (url.indexOf("?") >= 0 ? "&" : "?") + "panel=1"; }

  /* ---- The shared dialog: event detail and editor, filled from the server ---- */
  function openPanel(url) {
    if (!panel || !panel.showModal) { location.href = url; return; }
    panelBody.innerHTML = '<div class="cal-loading">…</div>';
    if (!panel.open) { panel.showModal(); }
    fetch(withPanel(url), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } }).then(function (r) {
      if (!r.ok) { throw new Error(r.status === 404 ? T("error") : T("error")); }
      return r.text();
    }).then(function (html) {
      panelBody.innerHTML = html;
      wirePanel();
      var focus = panelBody.querySelector("[autofocus]");
      if (focus) { focus.focus(); if (focus.select) { focus.select(); } }
    }).catch(function (err) { panel.close(); fail(err); });
  }
  if (panel) { panel.addEventListener("close", function () { panelBody.innerHTML = ""; }); }

  function confirmThen(form, run) {
    var dlg = doc.getElementById("o-confirm");
    var q = form.getAttribute("data-confirm");
    if (!q) { run(); return; }
    if (!dlg) { if (window.confirm(q)) { run(); } return; }
    dlg.querySelector(".o-dialog-title").textContent = q;
    dlg.querySelector(".o-dialog-desc").textContent = form.getAttribute("data-confirm-detail") || "";
    var ok = dlg.querySelector("[data-confirm-ok]");
    ok.textContent = form.getAttribute("data-confirm-label") || ok.getAttribute("data-default");
    ok.onclick = function () { dlg.close(); run(); };
    dlg.showModal();
  }

  function wirePanel() {
    panelBody.querySelectorAll("[data-edit-event]").forEach(function (a) {
      a.addEventListener("click", function (e) { e.preventDefault(); openPanel(a.getAttribute("href")); });
    });
    panelBody.querySelectorAll("[popover]").forEach(function (pop) {
      pop.addEventListener("toggle", function (e) {
        if (e.newState !== "open") { return; }
        var b = panelBody.querySelector('[popovertarget="' + pop.id + '"]');
        if (!b) { return; }
        var r = b.getBoundingClientRect();
        pop.style.left = Math.max(8, Math.min(r.right - pop.offsetWidth, innerWidth - pop.offsetWidth - 8)) + "px";
        pop.style.top = Math.min(r.bottom + 6, innerHeight - pop.offsetHeight - 8) + "px";
      });
    });
    panelBody.querySelectorAll("form[data-delete-form]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        confirmThen(form, function () {
          send("POST", form.action, new FormData(form)).then(function (res) {
            panel.close(); toast(res.message || ""); goDay(root.getAttribute("data-day"));
          }).catch(fail);
        });
      });
    });
    panelBody.querySelectorAll("form[data-action-form]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        send("POST", form.action, new FormData(form)).then(function (res) {
          toast(res.message || "");
          if (res.id) { openPanel(base + "/e/" + res.id + "/edit"); }
        }).catch(fail);
      });
    });
    var editor = panelBody.querySelector("form[data-editor]");
    if (editor) { wireEditor(editor, true); }
  }

  /* ---- Editor: all day, repeat, keep the length when the start moves, save through fetch ---- */
  function wireEditor(form, inPanel) {
    var allday = form.querySelector("[data-allday]");
    var times = form.querySelectorAll("[data-start-time], [data-end-time]");
    var sd = form.querySelector("[data-start-date]"), ed = form.querySelector("[data-end-date]");
    var st = form.querySelector("[data-start-time]"), et = form.querySelector("[data-end-time]");
    var repeat = form.querySelector("[data-repeat]"), custom = form.querySelector("[data-custom]");
    if (allday) { allday.addEventListener("change", function () { times.forEach(function (i) { i.hidden = allday.checked; }); }); }
    if (repeat && custom) { repeat.addEventListener("change", function () { if (repeat.value === "custom") { custom.open = true; } }); }
    var span = function () {
      var a = new Date(sd.value + "T" + (st.value || "00:00")), b = new Date(ed.value + "T" + (et.value || "00:00"));
      return isNaN(a) || isNaN(b) ? 3600000 : Math.max(0, b - a);
    };
    var keep = span();
    var shift = function () {
      var a = new Date(sd.value + "T" + (st.value || "00:00"));
      if (isNaN(a)) { return; }
      var b = new Date(a.getTime() + keep);
      var pad = function (n) { return (n < 10 ? "0" : "") + n; };
      ed.value = b.getFullYear() + "-" + pad(b.getMonth() + 1) + "-" + pad(b.getDate());
      if (et && st.value) { et.value = pad(b.getHours()) + ":" + pad(b.getMinutes()); }
    };
    [sd, st].forEach(function (i) { if (i) { i.addEventListener("change", shift); } });
    [ed, et].forEach(function (i) { if (i) { i.addEventListener("change", function () { keep = span(); }); } });
    if (!inPanel) { return; }
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var data = new FormData(form);
      send("POST", form.action, data).then(function (res) {
        panel.close();
        toast(res.message || "", res.link ? { link: res.link, linkLabel: T("open") } : {});
        goDay(res.day);
      }).catch(fail);
    });
  }
  doc.querySelectorAll("form[data-editor]").forEach(function (f) { wireEditor(f, false); });

  /* ---- Opening events and the "New event" buttons ---- */
  var dragged = false;
  doc.addEventListener("click", function (e) {
    var a = e.target.closest("a[data-event]");
    if (a && !e.metaKey && !e.ctrlKey && !e.shiftKey && root.contains(a)) {
      e.preventDefault();
      if (dragged) { dragged = false; return; }
      openPanel(a.getAttribute("href"));
      return;
    }
    var n = e.target.closest("[data-new-event]");
    if (n) { e.preventDefault(); openPanel(n.getAttribute("data-href") || base + "/new"); }
  });
  var autoNew = new URL(location.href).searchParams.get("new");
  if (autoNew) { openPanel(base + "/new?d=" + root.getAttribute("data-day")); }

  /* ---- Forms that apply at once (switches of "Also show") ---- */
  /* ---- The sync button next to a synced calendar: the icon spins while it syncs, then the view reloads and a toast
     says how it went (kept across the reload in sessionStorage; without it, the reload alone). ---- */
  function later(msg, error) {
    try { sessionStorage.setItem("cal-toast", JSON.stringify({ m: msg, e: !!error })); } catch (e) { /* private mode */ }
  }
  try {
    var pending = sessionStorage.getItem("cal-toast");
    if (pending) { sessionStorage.removeItem("cal-toast"); pending = JSON.parse(pending); toast(pending.m || "", pending.e ? { error: true } : {}); }
  } catch (e) { /* storage unavailable */ }
  doc.querySelectorAll("form[data-cal-sync]").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var btn = form.querySelector("button");
      if (btn.getAttribute("aria-busy") === "true") { return; }
      btn.setAttribute("aria-busy", "true");
      send("POST", form.action, new FormData(form)).then(function (res) {
        later(res.message || "");
      }, function (err) {
        later((err && err.message) || T("error"), true);
      }).then(function () { location.reload(); });
    });
  });

  doc.querySelectorAll("form[data-autosubmit]").forEach(function (form) {
    form.addEventListener("change", function () { form.submit(); });
  });
  doc.querySelectorAll("[data-select-all]").forEach(function (i) { i.addEventListener("focus", function () { i.select(); }); });

  /* ---- Side panel on narrow screens, search box ---- */
  var app = doc.querySelector(".cal-app");
  doc.querySelectorAll("[data-side-toggle]").forEach(function (b) {
    b.addEventListener("click", function () {
      var open = !app.classList.contains("side-open");
      app.classList.toggle("side-open", open);
      b.setAttribute("aria-expanded", open ? "true" : "false");
    });
  });
  var main = doc.querySelector(".cal-main");
  if (main && app) { main.addEventListener("click", function (e) { if (app.classList.contains("side-open") && !e.target.closest("[data-side-toggle]")) { app.classList.remove("side-open"); } }); }
  doc.querySelectorAll("[data-search-toggle]").forEach(function (b) {
    b.addEventListener("click", function () {
      var form = b.closest("form"), input = form.querySelector("input[name=q]");
      if (form.classList.contains("is-open") && input.value.trim()) { form.submit(); return; }
      form.classList.add("is-open"); input.focus();
    });
  });

  /* ---- Quick add with a live preview ---- */
  var quick = doc.getElementById("cal-quick");
  if (quick) {
    var qi = quick.querySelector("[data-quick-input]"), qp = quick.querySelector("[data-quick-preview]");
    var qt = quick.querySelector("[data-quick-title]"), qd = quick.querySelector("[data-quick-detail]");
    var qhint = quick.querySelector("[data-quick-hint]"), more = quick.querySelector("[data-more-options]");
    var timer = null, seq = 0;
    qi.addEventListener("input", function () {
      clearTimeout(timer);
      var text = qi.value.trim();
      if (!text) { qp.hidden = true; qhint.hidden = false; return; }
      timer = setTimeout(function () {
        var mine = ++seq;
        fetch(base + "/quick/preview?text=" + encodeURIComponent(text), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (p) {
          if (mine !== seq) { return; }
          qt.textContent = p.title; qd.textContent = p.detail; qp.hidden = false; qhint.hidden = true;
        }).catch(function () {});
      }, 180);
    });
    more.addEventListener("click", function (e) {
      e.preventDefault();
      quick.close();
      openPanel(base + "/new?text=" + encodeURIComponent(qi.value.trim()));
    });
    quick.querySelector("form").addEventListener("submit", function (e) {
      e.preventDefault();
      send("POST", base + "/quick", { text: qi.value }).then(function (res) {
        quick.close(); qi.value = ""; qp.hidden = true;
        toast(res.message || "", { link: res.link, linkLabel: T("open") });
        goDay(res.day);
      }).catch(fail);
    });
    quick.addEventListener("close", function () { qi.value = ""; qp.hidden = true; qhint.hidden = false; });
  }

  /* ---- "Which events?" for a repeating event moved by drag and drop ---- */
  var scopeDlg = doc.getElementById("cal-scope");
  function askScope(recurring) {
    return new Promise(function (resolve) {
      if (!recurring || !scopeDlg) { resolve("this"); return; }
      var chosen = null;
      scopeDlg.querySelectorAll("[data-scope]").forEach(function (b) {
        b.onclick = function () { chosen = b.getAttribute("data-scope"); scopeDlg.close(); };
      });
      scopeDlg.onclose = function () { resolve(chosen); };
      scopeDlg.showModal();
    });
  }
  function move(el, payload) {
    return askScope(el.getAttribute("data-recurring") === "1").then(function (scope) {
      if (!scope) { location.reload(); return; }
      payload.scope = scope;
      payload.occ = el.getAttribute("data-occ") || "";
      return send("POST", base + "/e/" + el.getAttribute("data-event") + "/move", payload).then(function (res) {
        toast(res.message || ""); location.reload();
      });
    }).catch(function (err) { fail(err); location.reload(); });
  }

  /* ---- Day and week grid: scroll to the morning, the now line, click or drag to create, drag to move or resize ---- */
  var grid = doc.querySelector("[data-grid]");
  if (grid) {
    var scroller = grid.querySelector("[data-scroll]");
    var cols = Array.prototype.slice.call(grid.querySelectorAll("[data-col]"));
    var slotPx = function () { var c = cols[0]; return c ? c.getBoundingClientRect().height / 96 : 12; };
    if (scroller) {
      var today = grid.querySelector(".cal-tg-col.is-today");
      /* Open on a full hour (07:00, or two hours before now), so that the first hour label is never cut in half. */
      var row = today ? Math.max(0, Math.floor((parseInt(grid.getAttribute("data-now-row"), 10) - 8) / 4) * 4) : 28;
      /* Late in the day the grid cannot scroll that far: stop at the last full hour it can reach. */
      var hourPx = slotPx() * 4, most = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      scroller.scrollTop = Math.floor(Math.min(Math.max(0, row * slotPx()), most) / hourPx) * hourPx;
    }
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    var at = function (day, rowIndex) {                // row 0 = 00:00, 96 = 24:00 (next day)
      var m = rowIndex * 15;
      if (m >= 1440) { var d = new Date(day + "T00:00:00"); d.setDate(d.getDate() + 1); return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + "T00:00"; }
      return day + "T" + pad(Math.floor(m / 60)) + ":" + pad(m % 60);
    };
    var colAt = function (x) {
      for (var i = 0; i < cols.length; i++) { var r = cols[i].getBoundingClientRect(); if (x >= r.left && x < r.right) { return cols[i]; } }
      return x < (cols[0] && cols[0].getBoundingClientRect().left) ? cols[0] : cols[cols.length - 1];
    };
    var rowAt = function (col, y) { return Math.max(0, Math.min(96, Math.floor((y - col.getBoundingClientRect().top) / slotPx()))); };
    var state = null;
    grid.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) { return; }
      var ev = e.target.closest(".cal-ev[data-movable]");
      var col = e.target.closest("[data-col]");
      if (ev) {
        var r0 = parseInt((ev.className.match(/\bgs-(\d+)/) || [0, 1])[1], 10) - 1;
        var r1 = parseInt((ev.className.match(/\bge-(\d+)/) || [0, 2])[1], 10) - 1;
        state = { kind: e.target.closest("[data-resize]") ? "resize" : "move", el: ev, col: ev.parentElement, r0: r0, r1: r1,
                  grab: rowAt(ev.parentElement, e.clientY) - r0, x: e.clientX, y: e.clientY, moved: false };
      } else if (col && !e.target.closest("a")) {
        var start = rowAt(col, e.clientY);
        state = { kind: "create", col: col, a: start, b: start + 4, x: e.clientX, y: e.clientY, moved: false, box: null };
      } else { return; }
      grid.setPointerCapture(e.pointerId);
    });
    grid.addEventListener("pointermove", function (e) {
      if (!state) { return; }
      if (!state.moved && Math.abs(e.clientY - state.y) < 5 && Math.abs(e.clientX - state.x) < 5) { return; }
      state.moved = true;
      if (state.kind === "create") {
        var r = rowAt(state.col, e.clientY);
        state.b = Math.max(r + 1, state.a + 1);
        if (!state.box) { state.box = doc.createElement("div"); state.box.className = "cal-select"; state.col.appendChild(state.box); }
        state.box.style.gridRowStart = state.a + 1; state.box.style.gridRowEnd = state.b + 1;
        state.box.textContent = at("2000-01-01", state.a).slice(11) + " – " + at("2000-01-01", state.b).slice(11);
        return;
      }
      var el = state.el;
      el.classList.add("is-ghost");
      if (state.kind === "resize") {
        var rr = rowAt(state.col, e.clientY) + 1;
        state.nr0 = state.r0; state.nr1 = Math.max(state.r0 + 1, Math.min(96, rr));
        state.ncol = state.col;
      } else {
        var c = colAt(e.clientX);
        var len = state.r1 - state.r0;
        var nr0 = Math.max(0, Math.min(96 - len, rowAt(c, e.clientY) - state.grab));
        state.nr0 = nr0; state.nr1 = nr0 + len; state.ncol = c;
        if (el.parentElement !== c) { c.appendChild(el); }
      }
      el.style.gridRowStart = state.nr0 + 1; el.style.gridRowEnd = state.nr1 + 1;
      el.style.gridColumnStart = 1; el.style.gridColumnEnd = 13;
    });
    var finish = function () {
      var s = state; state = null;
      if (!s) { return; }
      if (s.kind === "create") {
        if (s.box) { s.box.remove(); }
        var day = s.col.getAttribute("data-day");
        openPanel(base + "/new?start=" + encodeURIComponent(at(day, s.a)) + "&end=" + encodeURIComponent(at(day, s.moved ? s.b : s.a + 4)));
        return;
      }
      dragged = true;
      setTimeout(function () { dragged = false; }, 400);
      if (!s.moved || s.nr0 === undefined) { s.el.classList.remove("is-ghost"); openPanel(s.el.getAttribute("href")); return; }
      var d = s.ncol.getAttribute("data-day");
      if (s.kind === "move" && s.nr0 === s.r0 && s.ncol === s.col) { s.el.classList.remove("is-ghost"); return; }
      move(s.el, { start: at(d, s.nr0), end: at(d, s.nr1) });
    };
    grid.addEventListener("pointerup", finish);
    grid.addEventListener("pointercancel", function () { if (state && state.box) { state.box.remove(); } state = null; location.reload(); });
    var nowEl = grid.querySelector("[data-now]");
    if (nowEl) {
      setInterval(function () { var n = new Date(); nowEl.style.gridRowStart = Math.floor((n.getHours() * 60 + n.getMinutes()) / 15) + 1; }, 60000);
    }
  }

  /* ---- Month view and the all-day row: drag an event to another day ---- */
  var draggedChip = null;
  doc.querySelectorAll(".cal-chip[data-movable]").forEach(function (chip) {
    chip.addEventListener("dragstart", function (e) {
      draggedChip = chip; chip.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", chip.getAttribute("data-event"));
    });
    chip.addEventListener("dragend", function () { chip.classList.remove("is-dragging"); });
  });
  doc.querySelectorAll("[data-drop-day]").forEach(function (cell) {
    cell.addEventListener("dragover", function (e) { if (draggedChip) { e.preventDefault(); cell.classList.add("is-drop"); } });
    cell.addEventListener("dragleave", function () { cell.classList.remove("is-drop"); });
    cell.addEventListener("drop", function (e) {
      e.preventDefault(); cell.classList.remove("is-drop");
      if (!draggedChip) { return; }
      var chip = draggedChip; draggedChip = null;
      move(chip, { start_day: cell.getAttribute("data-day") });
    });
  });

  /* ---- Keyboard: ← → previous / next, T today, N new event, Q quick add (not while typing) ---- */
  doc.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, textarea, select, [contenteditable], dialog[open]")) { return; }
    var link = null;
    if (e.key === "ArrowLeft") { link = doc.querySelector("[data-key-prev]"); }
    if (e.key === "ArrowRight") { link = doc.querySelector("[data-key-next]"); }
    if (e.key === "t" || e.key === "T") { link = doc.querySelector(".cal-today"); }
    if (link) { e.preventDefault(); location.href = link.href; return; }
    if (e.key === "n" || e.key === "N") { var nb = doc.querySelector("[data-new-event]"); if (nb) { e.preventDefault(); nb.click(); } }
    if ((e.key === "q" || e.key === "Q") && quick) { e.preventDefault(); quick.showModal(); quick.querySelector("[data-quick-input]").focus(); }
  });
})();
