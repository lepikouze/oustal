/* Tasks & reminders — the page script of the app. Every action also works as a plain form post; this file makes them
   instant: quick add with a live preview, ticking with Undo, the task dialog with autosave, "Move to another day",
   drag and drop (list order, steps, Upcoming days), keyboard shortcuts. No inline script (strict CSP). Uses the core
   page API window.oustal (toast with an action, sendJSON). */
(function () {
  "use strict";
  var doc = document;
  var root = doc.getElementById("tasks-main");
  if (!root) { return; }
  var O = window.oustal || {};
  var base = root.getAttribute("data-base");
  var csrf = O.csrf || (doc.querySelector('meta[name="csrf"]') || {}).content || "";
  var taskDlg = doc.getElementById("tk-task");
  var newDlg = doc.getElementById("tk-new");
  var moveMenu = doc.getElementById("tk-move-menu");

  function t(name) { return root.getAttribute("data-t-" + name) || ""; }
  function toast(msg, opts) { if (O.toast) { O.toast(msg, opts); } }
  function failed() { toast(t("error"), { error: true }); }

  /* POST a form (or fields) as fetch; the server answers JSON. */
  function send(url, body) {
    var data = body instanceof FormData ? body : null;
    if (!data) { data = new FormData(); Object.keys(body || {}).forEach(function (k) { data.append(k, body[k]); }); }
    if (!data.has("_csrf")) { data.append("_csrf", csrf); }
    return fetch(url, { method: "POST", credentials: "same-origin", body: data,
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Accept": "application/json" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) { throw j; } return j; }); });
  }
  function sendJSON(url, obj) {
    return fetch(url, { method: "POST", credentials: "same-origin", body: JSON.stringify(obj),
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Content-Type": "application/json", "Accept": "application/json" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) { throw j; } return j; }); });
  }

  /* Toast with Undo for any answer that carries an undo token. */
  function done(res) {
    if (!res) { return; }
    var opts = {};
    if (res.undo) {
      opts.action = { label: t("undo"), run: function () {
        send(base + "/undo/" + encodeURIComponent(res.undo), {}).then(function (r) { toast(r.message); refresh(); }).catch(failed);
      } };
    }
    if (res.message) { toast(res.message, opts); }
  }

  /* After a change: fetch the page again and swap the regions that list tasks (quick add boxes keep focus). */
  var refreshing = null, again = false;
  function refresh() {
    if (refreshing) { again = true; return refreshing; }
    refreshing = fetch(window.location.pathname + window.location.search.replace(/([?&])(task|new)=[^&]*/g, "$1"), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) { throw r; } return r.text(); })
      .then(function (html) {
        var page = new DOMParser().parseFromString(html, "text/html");
        var active = doc.activeElement, keep = active && active.closest && active.closest("[data-region] form[data-quick]");
        var keepKey = keep ? keep.getAttribute("data-quick") : null;
        doc.querySelectorAll("[data-region]").forEach(function (el) {
          var fresh = page.getElementById(el.id);
          if (fresh) { el.innerHTML = fresh.innerHTML; }
        });
        if (keepKey) {          /* a quick add of a day (Upcoming) stays open with the focus, to keep typing */
          var form = doc.querySelector('form[data-quick="' + keepKey + '"]');
          if (form) { var box = form.closest("[data-day-form]"); if (box) { box.hidden = false; } form.querySelector(".tk-quick-input").focus(); quickState(form); }
        }
        var ring = page.querySelector(".tk-ring"), mine = doc.querySelector(".tk-ring");
        if (ring && mine) { mine.innerHTML = ring.innerHTML; mine.setAttribute("aria-label", ring.getAttribute("aria-label") || ""); }
        bindSortables();
        doc.dispatchEvent(new CustomEvent("tasks:refreshed"));
      })
      .catch(function () {})
      .then(function () { refreshing = null; if (again) { again = false; refresh(); } });
    return refreshing;
  }

  /* ---- Quick add: live preview (server parses, French and English), Enter adds and keeps the focus ---- */
  var parseTimers = {};
  function quickState(form) {
    var input = form.querySelector(".tk-quick-input");
    form.classList.toggle("is-empty", !input.value.trim());
  }
  function chipsFor(form) { return doc.querySelector('[data-chips="' + form.getAttribute("data-quick") + '"]'); }
  function preview(form) {
    var input = form.querySelector(".tk-quick-input"), box = chipsFor(form);
    var key = form.getAttribute("data-quick");
    clearTimeout(parseTimers[key]);
    if (!input.value.trim()) { if (box) { box.textContent = ""; } return; }
    parseTimers[key] = setTimeout(function () {
      var q = new URLSearchParams({ text: input.value });
      var l = form.querySelector("[name=list_id]"), d = form.querySelector("[name=day]"), td = form.querySelector("[name=today]");
      if (l) { q.set("list", l.value); } if (d) { q.set("day", d.value); } if (td) { q.set("today", "1"); }
      fetch(base + "/api/parse?" + q.toString(), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (res) {
        if (!box || input.value.trim() === "") { return; }
        box.textContent = "";
        (res.chips || []).forEach(function (c) {
          var s = doc.createElement("span");
          s.className = "tk-chip " + c.kind.split(" ").map(function (k) { return "tk-chip--" + k; }).join(" ");
          if (c.emoji) { var e = doc.createElement("span"); e.className = "tk-emoji"; e.textContent = c.emoji; s.appendChild(e); }
          else if (c.icon) { var ic = doc.getElementById("tk-i-" + c.icon); if (ic) { s.appendChild(ic.content.cloneNode(true)); } }
          s.appendChild(doc.createTextNode(c.text));
          box.appendChild(s);
        });
        form.classList.toggle("is-empty", !res.title);
      }).catch(function () {});
    }, 160);
  }
  var sheetCount = 0;
  doc.addEventListener("input", function (e) {
    var form = e.target.closest("form[data-quick]");
    if (form && e.target.classList.contains("tk-quick-input")) { quickState(form); preview(form); }
  });
  doc.querySelectorAll("form[data-quick]").forEach(quickState);
  doc.addEventListener("submit", function (e) {
    var form = e.target.closest("form[data-quick]");
    if (!form) { return; }
    e.preventDefault();
    var input = form.querySelector(".tk-quick-input");
    if (!input.value.trim()) { return; }
    var body = new FormData(form);
    input.value = ""; quickState(form);
    var box = chipsFor(form); if (box) { box.textContent = ""; }
    send(form.action, body).then(function (res) {
      if (form.getAttribute("data-quick") === "sheet") {
        sheetCount += 1;
        var hint = doc.querySelector("[data-sheet-hint]");
        if (hint) { hint.textContent = (sheetCount === 1 ? t("added-one") : t("added")).replace("{n}", sheetCount); }
      }
      toast(res.message, { action: { label: t("undo"), run: function () {
        send(base + "/t/" + res.id + "/delete", {}).then(function () { refresh(); }).catch(failed);
      } } });
      refresh();
      input.focus();
    }).catch(function () { input.value = body.get("text"); quickState(form); failed(); });
  });

  /* "New task" (top bar button, Q, the phone's Add button, ?new=1) opens the sheet with this tab's defaults. */
  function openNew() {
    if (!newDlg) { return; }
    sheetCount = 0;
    var hint = doc.querySelector("[data-sheet-hint]"); if (hint) { hint.textContent = hint.getAttribute("data-default"); }
    newDlg.showModal();
    var input = newDlg.querySelector(".tk-quick-input"); if (input) { input.focus(); }
  }
  doc.addEventListener("click", function (e) {
    var a = e.target.closest(".o-appbar-primary, [data-new-task]");
    if (a && root) { e.preventDefault(); openNew(); }
  });
  if (newDlg) { newDlg.addEventListener("close", function () { refresh(); }); }

  /* Upcoming: "+" on a day opens a quick add for that day. */
  doc.addEventListener("click", function (e) {
    var b = e.target.closest("[data-day-add]");
    if (!b) { return; }
    var iso = b.getAttribute("data-day-add");
    var box = doc.querySelector('[data-day-form="' + iso + '"]');
    if (!box) { return; }
    if (window.matchMedia("(max-width: 767px)").matches && newDlg) {
      openNew();
      var f = newDlg.querySelector("form[data-quick]"), d = f.querySelector("[name=day]");
      if (!d) { d = doc.createElement("input"); d.type = "hidden"; d.name = "day"; f.appendChild(d); }
      d.value = iso;
      return;
    }
    box.hidden = !box.hidden;
    if (!box.hidden) { box.querySelector(".tk-quick-input").focus(); }
  });

  /* ---- Ticking: the tick is drawn, the row folds away, then the server answers (toast with Undo) ---- */
  doc.addEventListener("submit", function (e) {
    var form = e.target.closest(".tk-check-form");
    if (!form || form.hasAttribute("data-editor-toggle")) { return; }
    e.preventDefault();
    var btn = form.querySelector(".tk-check"), row = form.closest(".tk-row");
    var ticking = btn.getAttribute("aria-pressed") !== "true";
    btn.setAttribute("aria-pressed", ticking ? "true" : "false");
    if (ticking && row && !row.closest(".tk-fold")) { row.classList.add("is-leaving"); }
    if (navigator.vibrate && ticking) { try { navigator.vibrate(8); } catch (err) {} }
    var wait = new Promise(function (ok) { setTimeout(ok, ticking ? 600 : 0); });
    Promise.all([send(form.action, {}), wait]).then(function (r) { done(r[0]); refresh(); })
      .catch(function () { btn.setAttribute("aria-pressed", ticking ? "false" : "true"); if (row) { row.classList.remove("is-leaving"); } failed(); });
  });

  /* Small action forms (Move all to today, Clear, put back) answer with a toast and Undo. */
  doc.addEventListener("submit", function (e) {
    var form = e.target.closest("form[data-action-form]");
    if (!form) { return; }
    e.preventDefault();
    send(form.action, new FormData(form)).then(function (res) { done(res); refresh(); }).catch(failed);
  });

  /* ---- "Move to another day" ---- */
  var moveTask = null;
  if (moveMenu) {
    moveMenu.addEventListener("toggle", function (e) {
      if (e.newState !== "open") { return; }
      var opener = moveMenu._opener && moveMenu._opener.closest("[data-move-task]") ? moveMenu._opener : doc.activeElement;
      var row = opener && opener.closest ? opener.closest(".tk-row") : null;
      moveTask = row ? row.getAttribute("data-task") : null;
      var due = row ? row.getAttribute("data-due") : "";
      var tomorrowIso = (moveMenu.querySelector('[data-move-to="tomorrow"]') || {}).getAttribute ? moveMenu.querySelector('[data-move-to="tomorrow"]').getAttribute("data-iso") : "";
      moveMenu.querySelectorAll("[data-move-to]").forEach(function (b) {
        var iso = b.getAttribute("data-iso");
        b.hidden = iso === due || (b.getAttribute("data-move-to") === "next_week" && iso === tomorrowIso);
      });
    });
    moveMenu.addEventListener("click", function (e) {
      var b = e.target.closest("[data-move-to]");
      if (!b || !moveTask) { return; }
      moveMenu.hidePopover();
      send(base + "/t/" + moveTask + "/move", { day: b.getAttribute("data-move-to") }).then(function (res) { done(res); refresh(); }).catch(failed);
    });
    moveMenu.querySelector("[data-move-pick]").addEventListener("submit", function (e) {
      e.preventDefault();
      var day = e.target.querySelector("[name=day]").value;
      if (!day || !moveTask) { return; }
      moveMenu.hidePopover();
      send(base + "/t/" + moveTask + "/move", { day: day }).then(function (res) { done(res); refresh(); }).catch(failed);
    });
  }

  /* ---- The task dialog: load the editor, save on change, steps, delete ---- */
  var openId = null, dirty = false;
  function setTaskParam(id) {
    var url = new URL(window.location.href);
    if (id) { url.searchParams.set("task", id); } else { url.searchParams.delete("task"); }
    url.searchParams.delete("new");
    history.replaceState(null, "", url.pathname + (url.search || ""));
  }
  function loadEditor(id, focusName) {
    var body = taskDlg.querySelector("[data-task-body]");
    return fetch(base + "/t/" + id + "?panel=1", { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) { throw r; } return r.text();
    }).then(function (html) {
      var scroll = (body.querySelector(".tk-ed-body") || {}).scrollTop || 0;
      body.innerHTML = html;
      var ed = body.querySelector(".tk-ed-body"); if (ed) { ed.scrollTop = scroll; }
      bindSteps();
      if (focusName) { var f = body.querySelector('[name="' + focusName + '"]'); if (f) { try { f.focus({ preventScroll: true }); } catch (err) {} } }
    });
  }
  function openTask(id) {
    if (!taskDlg) { window.location = base + "/t/" + id; return; }
    openId = id; dirty = false;
    taskDlg.querySelector("[data-task-body]").innerHTML = '<div class="tk-loading"></div>';
    if (!taskDlg.open) { taskDlg.showModal(); }
    setTaskParam(id);
    loadEditor(id).catch(function () { taskDlg.close(); failed(); });
  }
  doc.addEventListener("click", function (e) {
    var a = e.target.closest("[data-open-task]");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) { return; }
    e.preventDefault();
    openTask(a.getAttribute("data-open-task"));
  });
  if (taskDlg) {
    taskDlg.addEventListener("close", function () {
      var form = taskDlg.querySelector("form[data-editor-form]");
      var finish = function () { openId = null; setTaskParam(null); refresh(); };
      if (form && dirty) { saveEditor(form, null, false).then(finish, finish); } else { finish(); }
    });
  }
  function saveEditor(form, submitter, rerender) {
    var data = new FormData(form);
    if (submitter && submitter.name) { data.append(submitter.name, submitter.value); }
    var focused = doc.activeElement && form.contains(doc.activeElement) ? doc.activeElement.name : null;
    dirty = false;
    return send(form.action, data).then(function () {
      if (rerender && openId) { return loadEditor(openId, focused); }
    }).catch(function () { failed(); });
  }
  doc.addEventListener("change", function (e) {
    var form = e.target.closest("form[data-editor-form]");
    if (!form) { return; }
    var re = e.target.hasAttribute("data-rerender") || e.target.name === "freq" || e.target.name === "priority";
    saveEditor(form, null, re || !taskDlg);
  });
  doc.addEventListener("input", function (e) { if (e.target.closest("form[data-editor-form]")) { dirty = true; } });
  doc.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.matches("form[data-editor-form]")) {
      e.preventDefault();
      saveEditor(form, e.submitter, true);
    } else if (form.matches("form[data-editor-toggle]")) {
      e.preventDefault();
      var ed = form.closest("[data-editor]");
      var save = ed.querySelector("form[data-editor-form]");
      var go = function () { return send(form.action, {}).then(function (res) { done(res); if (taskDlg && taskDlg.open) { taskDlg.close(); } else { window.location = base + "/"; } }); };
      (dirty && save ? saveEditor(save, null, false).then(go) : go()).catch(failed);
    } else if (form.matches("form[data-editor-delete]")) {
      e.preventDefault();
      send(form.action, {}).then(function (res) {
        dirty = false;
        done(res);
        if (taskDlg && taskDlg.open) { var f = taskDlg.querySelector("form[data-editor-form]"); if (f) { f.remove(); } taskDlg.close(); }
        else { window.location = base + "/"; }
      }).catch(failed);
    } else if (form.matches("form[data-step-add]")) {
      e.preventDefault();
      var input = form.querySelector("[name=title]");
      if (!input.value.trim()) { return; }
      send(form.action, new FormData(form)).then(function () { return loadEditor(openId || form.closest("[data-editor]").getAttribute("data-editor")); })
        .then(function () { var i = doc.querySelector("form[data-step-add] [name=title]"); if (i) { i.focus(); } }).catch(failed);
    } else if (form.matches("form[data-step-toggle], form[data-step-rename]")) {
      e.preventDefault();
      send(form.action, new FormData(form)).then(function () { return loadEditor(openId || form.closest("[data-editor]").getAttribute("data-editor")); }).catch(failed);
    } else if (form.matches("form[data-step-delete]")) {
      e.preventDefault();
      send(form.action, new FormData(form)).then(function (res) { done(res); return loadEditor(openId || form.closest("[data-editor]").getAttribute("data-editor")); }).catch(failed);
    }
  });
  doc.addEventListener("change", function (e) {
    var form = e.target.closest("form[data-step-rename]");
    if (form) { send(form.action, new FormData(form)).catch(failed); }
  });

  /* ---- Lists: delete (with confirmation and Undo), leave ---- */
  doc.addEventListener("click", function (e) {
    var del = e.target.closest("[data-delete-list]"), leave = e.target.closest("[data-leave-list]");
    if (!del && !leave) { return; }
    e.preventDefault();
    var url = (del || leave).getAttribute(del ? "data-delete-list" : "data-leave-list");
    var go = function () {
      send(url, {}).then(function (res) {
        try { sessionStorage.setItem("tk-toast", JSON.stringify(res)); } catch (err) {}
        window.location = res.link || base + "/lists";
      }).catch(failed);
    };
    var confirmDlg = doc.getElementById("o-confirm");
    if (del && confirmDlg) {
      confirmDlg.querySelector(".o-dialog-title").textContent = del.getAttribute("data-confirm-title");
      confirmDlg.querySelector(".o-dialog-desc").textContent = del.getAttribute("data-confirm-text") || "";
      var ok = confirmDlg.querySelector("[data-confirm-ok]");
      ok.textContent = del.getAttribute("data-confirm-ok");
      ok.onclick = function () { confirmDlg.close(); go(); };
      confirmDlg.showModal();
    } else { go(); }
  });
  try {
    var pending = sessionStorage.getItem("tk-toast");
    if (pending) { sessionStorage.removeItem("tk-toast"); done(JSON.parse(pending)); }
  } catch (err) {}
  doc.querySelectorAll("dialog [data-autofocus]").forEach(function (el) {
    el.closest("dialog").addEventListener("toggle", function () { el.focus(); });
  });
  doc.querySelectorAll(".tk-emoji-grid").forEach(function (grid) {
    var dlg = grid.closest("form");
    dlg.addEventListener("change", function (e) {
      if (e.target.name !== "color") { return; }
      var dot = dlg.querySelector("[data-dot-preview]");
      if (dot) { dot.className = "tk-dot tk-dot--lg tk-c-" + e.target.value.replace("#", ""); }
    });
  });

  /* ---- Settings save as soon as they change ---- */
  var settings = doc.querySelector("form[data-settings]");
  if (settings) {
    settings.addEventListener("change", function () {
      if (!settings.reportValidity()) { return; }
      send(settings.action, new FormData(settings)).catch(failed);
    });
    settings.addEventListener("submit", function (e) { e.preventDefault(); send(settings.action, new FormData(settings)).catch(failed); });
  }

  /* ---- Drag and drop: list order, task order in a list, steps, a task onto another day (Upcoming) ---- */
  function sortable(box, itemSel, onDrop) {
    if (box._sortable) { return; }
    box._sortable = true;
    var dragged = null;
    box.addEventListener("dragstart", function (e) {
      var item = e.target.closest(itemSel);
      if (!item || item.parentNode !== box) { return; }
      dragged = item; item.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", item.getAttribute("data-id") || ""); } catch (err) {}
    });
    box.addEventListener("dragover", function (e) {
      if (!dragged) { return; }
      e.preventDefault();
      var over = e.target.closest(itemSel);
      if (!over || over === dragged || over.parentNode !== box) { return; }
      var r = over.getBoundingClientRect();
      box.insertBefore(dragged, e.clientY > r.top + r.height / 2 ? over.nextSibling : over);
    });
    box.addEventListener("dragend", function () {
      if (!dragged) { return; }
      dragged.classList.remove("is-dragging"); dragged = null;
      var order = Array.prototype.map.call(box.querySelectorAll(":scope > " + itemSel), function (el) { return el.getAttribute("data-id"); });
      onDrop(order);
    });
  }
  function bindSortables() {
    doc.querySelectorAll("[data-sortable]").forEach(function (box) {
      sortable(box, ".tk-row[data-id]", function (order) { sendJSON(box.getAttribute("data-sortable"), { order: order }).catch(failed); });
    });
    doc.querySelectorAll("[data-sortable-lists]").forEach(function (box) {
      sortable(box, ".tk-index-row[draggable]", function (order) { sendJSON(box.getAttribute("data-sortable-lists"), { order: order }).catch(failed); });
    });
  }
  function bindSteps() {
    doc.querySelectorAll("[data-steps]").forEach(function (box) {
      sortable(box, ".tk-step", function (order) { sendJSON(box.getAttribute("data-steps"), { order: order }).catch(failed); });
    });
  }
  bindSortables(); bindSteps();
  var dragTask = null;
  doc.addEventListener("dragstart", function (e) {
    var row = e.target.closest && e.target.closest("[data-day-drop] .tk-row[draggable]");
    if (row) { dragTask = row.getAttribute("data-task"); row.classList.add("is-dragging"); try { e.dataTransfer.setData("text/plain", dragTask); } catch (err) {} }
  });
  doc.addEventListener("dragover", function (e) {
    var day = dragTask && e.target.closest && e.target.closest("[data-day-drop]");
    doc.querySelectorAll("[data-day-drop].is-over").forEach(function (d) { if (d !== day) { d.classList.remove("is-over"); } });
    if (day) { e.preventDefault(); day.classList.add("is-over"); }
  });
  doc.addEventListener("drop", function (e) {
    var day = dragTask && e.target.closest && e.target.closest("[data-day-drop]");
    if (!day) { return; }
    e.preventDefault();
    var id = dragTask; dragTask = null;
    day.classList.remove("is-over");
    send(base + "/t/" + id + "/move", { day: day.getAttribute("data-day-drop") }).then(function (res) { done(res); refresh(); }).catch(failed);
  });
  doc.addEventListener("dragend", function () {
    dragTask = null;
    doc.querySelectorAll(".is-dragging, [data-day-drop].is-over").forEach(function (el) { el.classList.remove("is-dragging", "is-over"); });
  });

  /* ---- Keyboard: Q new task, ↑ ↓ between tasks, Enter / E open, T move to today ---- */
  doc.addEventListener("keydown", function (e) {
    var tag = (e.target.tagName || "").toLowerCase();
    if (e.ctrlKey || e.metaKey || e.altKey || tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable) { return; }
    if (doc.querySelector("dialog[open]")) { return; }
    var rows = Array.prototype.slice.call(root.querySelectorAll(".tk-row[data-task]"));
    var cur = e.target.closest ? e.target.closest(".tk-row[data-task]") : null;
    var i = cur ? rows.indexOf(cur) : -1;
    var key = e.key.toLowerCase();
    if (key === "q") { e.preventDefault(); openNew(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!rows.length) { return; }
      e.preventDefault();
      var j = e.key === "ArrowDown" ? Math.min(rows.length - 1, i + 1) : Math.max(0, i - 1);
      rows.forEach(function (r) { r.removeAttribute("tabindex"); });
      rows[j].setAttribute("tabindex", "-1"); rows[j].focus();
    } else if (cur && (e.key === "Enter" || key === "e") && e.target === cur) { e.preventDefault(); openTask(cur.getAttribute("data-task")); }
    else if (cur && key === "t" && e.target === cur) {
      e.preventDefault();
      send(base + "/t/" + cur.getAttribute("data-task") + "/move", { day: "today" }).then(function (res) { done(res); refresh(); }).catch(failed);
    }
  });

  /* ---- Deep links: ?task=<id> opens a task, ?new=1 the New task sheet (or New list on Lists) ---- */
  var params = new URLSearchParams(window.location.search);
  if (params.get("task")) { openTask(params.get("task")); }
  else if (params.get("new")) {
    var listDlg = doc.getElementById("tk-list-new");
    if (listDlg && /\/lists/.test(window.location.pathname)) { listDlg.showModal(); } else { openNew(); }
  }

})();
