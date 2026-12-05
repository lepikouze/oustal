/* Oustal v3 — the little JavaScript the shell needs. Every page works without it (forms post normally); this file
   adds positioning of native popovers, the sidebar toggle without reload, dialogs, the Ctrl K search, drag and drop
   on the Apps page and toast dismissal. No inline script anywhere (strict CSP). */
(function () {
  "use strict";
  var doc = document;
  var csrf = (doc.querySelector('meta[name="csrf"]') || {}).content || "";
  var shell = doc.querySelector(".o-shell");

  function post(url, data, json) {
    var headers = { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" };
    var body;
    if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(data); }
    else { body = new URLSearchParams(Object.assign({ _csrf: csrf }, data)); }
    return fetch(url, { method: "POST", headers: headers, body: body, credentials: "same-origin" });
  }

  /* ---- Popover menus: place them next to the button that opened them ---- */
  function place(pop, anchor) {
    var r = anchor.getBoundingClientRect();
    var where = pop.getAttribute("data-placement") || "bottom-start";
    if (shell && shell.classList.contains("is-collapsed") && pop.hasAttribute("data-rail-placement") && window.innerWidth >= 768) {
      where = pop.getAttribute("data-rail-placement");
    }
    var w = pop.offsetWidth, h = pop.offsetHeight, vw = window.innerWidth, vh = window.innerHeight, gap = 6;
    var left = r.left, top = r.bottom + gap;
    if (where === "bottom-end") { left = r.right - w; }
    if (where === "top-start") { top = r.top - h - gap; }
    if (where === "top-inset") { left = r.left + 12; top = r.top - h - 4; }
    if (where === "right-start") { left = r.right + 12; top = r.top; }
    if (where === "right-end") { left = r.right + 12; top = r.bottom - h; }
    left = Math.max(8, Math.min(left, vw - w - 8));
    top = Math.max(8, Math.min(top, vh - h - 8));
    pop.style.left = left + "px";
    pop.style.top = top + "px";
  }
  doc.querySelectorAll("[popover]").forEach(function (pop) {
    pop.addEventListener("toggle", function (e) {
      var opener = doc.querySelector('[popovertarget="' + pop.id + '"][aria-expanded], [popovertarget="' + pop.id + '"]');
      doc.querySelectorAll('[popovertarget="' + pop.id + '"]').forEach(function (b) {
        b.setAttribute("aria-expanded", e.newState === "open" ? "true" : "false");
      });
      if (e.newState === "open") {
        var active = doc.activeElement && doc.activeElement.getAttribute("popovertarget") === pop.id ? doc.activeElement : null;
        var anchor = active || pop._opener || opener;
        var wide = shell && !shell.classList.contains("is-collapsed") || window.innerWidth < 768;
        if (pop.getAttribute("data-anchor") && wide) { anchor = anchor.closest(pop.getAttribute("data-anchor")) || anchor; }
        place(pop, anchor);
      }
    });
  });
  doc.addEventListener("click", function (e) {
    var b = e.target.closest("[popovertarget]");
    if (b) { var p = doc.getElementById(b.getAttribute("popovertarget")); if (p) { p._opener = b; } }
  }, true);
  window.addEventListener("resize", function () {
    doc.querySelectorAll("[popover]").forEach(function (p) { try { if (p.matches(":popover-open")) { p.hidePopover(); } } catch (err) {} });
  });

  /* ---- Sidebar: collapse to a rail (saved on the account), drawer on phones ---- */
  doc.querySelectorAll("form.js-collapse").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var collapsed = !shell.classList.contains("is-collapsed");
      shell.classList.toggle("is-collapsed", collapsed);
      post("/account/sidebar", { collapsed: collapsed ? "1" : "0" });
    });
  });
  function closeNav() { if (shell) { shell.classList.remove("nav-open"); } }
  doc.querySelectorAll("[data-open-nav]").forEach(function (b) {
    b.addEventListener("click", function () { shell.classList.add("nav-open"); });
  });
  doc.querySelectorAll("[data-close-nav]").forEach(function (b) { b.addEventListener("click", closeNav); });

  /* ---- Theme (light / dark / system), saved on the account ---- */
  doc.querySelectorAll("form.js-theme").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var theme = (e.submitter && e.submitter.value) || "system";
      var root = doc.documentElement;
      root.classList.remove("dark", "theme-system");
      if (theme === "dark") { root.classList.add("dark"); }
      if (theme === "system") { root.classList.add("theme-system"); }
      root.setAttribute("data-theme", theme);
      form.querySelectorAll("button[name=theme]").forEach(function (b) {
        b.setAttribute("aria-pressed", b.value === theme ? "true" : "false");
      });
      post("/account/theme", { theme: theme });
    });
  });

  /* ---- Dialogs ---- */
  doc.addEventListener("click", function (e) {
    var opener = e.target.closest("[data-dialog]");
    if (opener) {
      var d = doc.getElementById(opener.getAttribute("data-dialog"));
      if (d && d.showModal) {
        e.preventDefault();
        doc.querySelectorAll("[popover]").forEach(function (p) { try { p.hidePopover(); } catch (err) {} });
        d.showModal();
        if (opener.hasAttribute("aria-pressed")) { opener.setAttribute("aria-pressed", "true"); d._toggle = opener; }
      }
      return;
    }
    var closer = e.target.closest("[data-close]");
    if (closer) { var dlg = closer.closest("dialog"); if (dlg) { e.preventDefault(); dlg.close(); } }
  });
  doc.querySelectorAll("dialog.o-dialog").forEach(function (d) {
    d.addEventListener("click", function (e) { if (e.target === d) { d.close(); } });
    d.addEventListener("close", function () { if (d._toggle) { d._toggle.setAttribute("aria-pressed", "false"); } });
  });

  /* ---- Confirmation before destructive forms ---- */
  var confirmDlg = doc.getElementById("o-confirm");
  doc.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (form._confirmed || !confirmDlg) { return; }
      e.preventDefault();
      var submitter = e.submitter;
      confirmDlg.querySelector(".o-dialog-title").textContent = form.getAttribute("data-confirm");
      confirmDlg.querySelector(".o-dialog-desc").textContent = form.getAttribute("data-confirm-detail") || "";
      var ok = confirmDlg.querySelector("[data-confirm-ok]");
      ok.textContent = form.getAttribute("data-confirm-label") || ok.getAttribute("data-default");
      ok.onclick = function () {
        form._confirmed = true;
        confirmDlg.close();
        if (submitter && submitter.name) {
          var hidden = doc.createElement("input");
          hidden.type = "hidden"; hidden.name = submitter.name; hidden.value = submitter.value;
          form.appendChild(hidden);
        }
        form.submit();
      };
      confirmDlg.showModal();
    });
  });

  /* ---- Toasts built here (after a command or a tick) look like the server's ---- */
  function toast(message, opts) {
    opts = opts || {};
    var box = doc.querySelector(".o-toasts");
    if (!box) { box = doc.createElement("div"); box.className = "o-toasts"; box.setAttribute("aria-live", "polite"); doc.body.appendChild(box); }
    var t = doc.createElement("div");
    t.className = "o-toast" + (opts.error ? " o-toast--err" : "");
    t.setAttribute("role", opts.error ? "alert" : "status");
    var tpl = doc.getElementById(opts.error ? "o-icon-toast-err" : "o-icon-toast-ok");
    if (tpl) { t.appendChild(tpl.content.cloneNode(true)); }
    var msg = doc.createElement("div"); msg.className = "o-toast-msg"; msg.textContent = message; t.appendChild(msg);
    if (opts.link) {
      var a = doc.createElement("a"); a.className = "o-toast-action"; a.href = opts.link; a.textContent = opts.linkLabel || "Open"; t.appendChild(a);
    }
    if (opts.action) {
      var ab = doc.createElement("button"); ab.type = "button"; ab.className = "o-toast-action"; ab.textContent = opts.action.label;
      ab.addEventListener("click", function () { t.remove(); opts.action.run(); });
      t.appendChild(ab);
    }
    var x = doc.createElement("button"); x.type = "button"; x.className = "o-dialog-close";
    x.setAttribute("aria-label", (doc.getElementById("o-icon-toast-x") || {}).title || "×");
    var xi = doc.getElementById("o-icon-toast-x");
    if (xi) { x.appendChild(xi.content.cloneNode(true)); } else { x.textContent = "×"; }
    x.addEventListener("click", function () { t.remove(); });
    t.appendChild(x);
    box.appendChild(t);
    setTimeout(function () { t.remove(); }, 6000);
  }
  function sendJSON(method, url, data) {
    return fetch(url, { method: method, credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Content-Type": "application/json" },
      body: JSON.stringify(data || {}) }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) { if (!r.ok) { throw body; } return body; });
    });
  }

  /* Page script API for apps (core API 1.2): window.oustal.toast(message, {error, link, linkLabel, action: {label, run}}),
     sendJSON(method, url, data) -> Promise of the JSON answer (CSRF header included), post(url, data, json). */
  window.oustal = { toast: toast, sendJSON: sendJSON, post: post, csrf: csrf };

  /* ---- "Add anything" palette (Ctrl K) ---- */
  var search = doc.getElementById("o-search");
  var openSearch = function () {};
  if (search) {
    var input = search.querySelector("input[name=q]");
    var list = search.querySelector(".o-palette-list");
    var empty = search.querySelector(".o-palette-empty");
    var help = search.querySelector(".o-palette-help");
    var spin = search.querySelector(".o-palette-spin");
    var enterLabel = search.querySelector("[data-enter]");
    var timer = null, seq = 0, rows = [], active = -1, busy = false, lastQuery = null;
    /* Date filter (chats only): today, yesterday, 7d, 30d, month or a custom range. */
    var dateBox = search.querySelector("[data-pal-date]"), dateLabel = search.querySelector("[data-date-label]");
    var dateClear = search.querySelector("[data-date-clear]");
    var when = "", frm = "", to = "";
    var dateQuery = function () { return when ? "&when=" + encodeURIComponent(when) + "&frm=" + encodeURIComponent(frm) + "&to=" + encodeURIComponent(to) : ""; };
    var setWhen = function (value, label) {
      when = value; dateLabel.textContent = value ? label : dateLabel.getAttribute("data-default");
      dateBox.classList.toggle("is-on", !!value); dateClear.hidden = !value; dateBox.open = false;
      lastQuery = null; load(input.value.trim()); input.focus();
    };
    if (dateBox) {
      dateBox.addEventListener("click", function (e) {
        var b = e.target.closest("[data-when]");
        if (!b) { return; }
        e.preventDefault();
        var v = b.getAttribute("data-when");
        if (v === "custom") {
          frm = search.querySelector("[data-date-from]").value; to = search.querySelector("[data-date-to]").value;
          if (!frm && !to) { return; }
          setWhen(v, (frm || "…") + " – " + (to || "…"));
        } else { frm = ""; to = ""; setWhen(v, b.textContent); }
      });
      dateClear.addEventListener("click", function () { frm = ""; to = ""; setWhen("", ""); });
    }
    var icon = function (name) {
      var tpl = doc.getElementById("o-icon-" + name) || doc.getElementById("o-icon-default");
      return tpl ? tpl.content.cloneNode(true) : doc.createTextNode("");
    };
    var setActive = function (i) {
      active = i;
      list.querySelectorAll(".o-pal-row").forEach(function (el, j) {
        el.classList.toggle("is-active", j === i);
        el.setAttribute("aria-selected", j === i ? "true" : "false");
      });
      var row = rows[i];
      enterLabel.textContent = row && row.kind !== "link" ? search.getAttribute("data-do") : search.getAttribute("data-open");
      var el = list.querySelectorAll(".o-pal-row")[i];
      if (el) { el.scrollIntoView({ block: "nearest" }); }
    };
    var render = function (data) {
      list.textContent = "";
      rows = [];
      data.sections.forEach(function (sec) {
        var head = doc.createElement("div"); head.className = "o-pal-group"; head.setAttribute("role", "presentation");
        if (sec.icon) { head.appendChild(icon(sec.icon)); }
        head.appendChild(doc.createTextNode(sec.label));
        list.appendChild(head);
        sec.rows.forEach(function (r) {
          var i = rows.length; rows.push(r);
          var el = doc.createElement(r.kind === "link" ? "a" : "button");
          if (r.kind === "link") { el.href = r.link; } else { el.type = "button"; }
          el.className = "o-pal-row" + (r.sure ? " is-sure" : "");
          el.setAttribute("role", "option"); el.setAttribute("data-index", String(i)); el.tabIndex = -1;
          var ic = doc.createElement("span"); ic.className = "o-pal-icon"; ic.appendChild(icon(r.icon)); el.appendChild(ic);
          var box = doc.createElement("span"); box.className = "o-pal-text";
          var title = doc.createElement("span"); title.className = "o-pal-title"; title.textContent = r.title; box.appendChild(title);
          if (r.detail) { var dd = doc.createElement("span"); dd.className = "o-pal-detail"; dd.textContent = r.detail; box.appendChild(dd); }
          el.appendChild(box);
          if (r.badge) { var bd = doc.createElement("span"); bd.className = "o-pal-badge"; bd.textContent = r.badge; el.appendChild(bd); }
          var k = doc.createElement("kbd"); k.className = "o-pal-enter"; k.textContent = "⏎"; el.appendChild(k);
          el.addEventListener("mousemove", function () { if (active !== i) { setActive(i); } });
          el.addEventListener("click", function (e) { e.preventDefault(); act(i); });
          list.appendChild(el);
        });
      });
      help.hidden = !!data.query || !!data.dated;
      empty.hidden = !((data.query || data.dated) && rows.length === 0);
      if (!empty.hidden) { empty.textContent = data.none || search.getAttribute("data-none").replace("{q}", data.query); }
      setActive(data.preselect);
    };
    var load = function (q) {
      var mine = ++seq;
      spin.hidden = false;
      fetch("/api/palette?q=" + encodeURIComponent(q) + dateQuery(), { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) { if (mine === seq) { lastQuery = q; render(data); } })
        .catch(function () {})
        .then(function () { if (mine === seq) { spin.hidden = true; } });
    };
    var reset = function () {
      input.value = ""; lastQuery = null; list.textContent = ""; rows = []; active = -1; busy = false;
      if (dateBox) { when = ""; frm = ""; to = ""; dateLabel.textContent = dateLabel.getAttribute("data-default"); dateBox.classList.remove("is-on"); dateClear.hidden = true; dateBox.open = false; }
    };
    var close = function () { if (search.open) { reset(); search.close(); } };
    var act = function (i) {
      var r = rows[i];
      if (!r || busy) { return; }
      if (r.kind === "link") { close(); window.location = r.link; return; }
      if (r.prefill !== undefined) { input.value = r.prefill; input.focus(); load(input.value.trim()); return; }
      busy = true;
      var el = list.querySelectorAll(".o-pal-row")[i];
      if (el) { el.classList.add("is-busy"); el.querySelector(".o-pal-enter").textContent = search.getAttribute("data-working"); }
      sendJSON("POST", "/api/palette/run", { command: r.command, text: r.text || "" }).then(function (res) {
        busy = false;
        close();
        if (res.navigate && res.link) { window.location = res.link; return; }
        toast(res.message || search.getAttribute("data-do"), { link: res.link, linkLabel: search.getAttribute("data-open-label") });
        doc.dispatchEvent(new CustomEvent("oustal:changed"));
      }).catch(function () {
        busy = false;
        if (el) { el.classList.remove("is-busy"); }
        toast(search.getAttribute("data-error"), { error: true });
      });
    };
    openSearch = function (text) {
      if (!search.open) { search.showModal(); }
      if (typeof text === "string") { input.value = text; }
      input.focus(); input.select();
      var q = input.value.trim();
      if (q !== lastQuery) { load(q); }
    };
    search.addEventListener("close", function () {
      /* The close event is queued: when the palette was opened again meanwhile (Ctrl K right after a command), the
         late event must not wipe what is being typed. */
      if (!search.open) { reset(); }
    });
    doc.addEventListener("click", function (e) {
      var b = e.target.closest("[data-search]");
      if (b) { e.preventDefault(); closeNav(); openSearch(); }
    });
    doc.addEventListener("keydown", function (e) {
      var tag = (e.target.tagName || "").toLowerCase();
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (search.open) { input.focus(); input.select(); } else { openSearch(); } }
      else if (e.key === "/" && !search.open && tag !== "input" && tag !== "textarea" && tag !== "select" && !e.target.isContentEditable) { e.preventDefault(); openSearch(); }
    });
    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { load(input.value.trim()); }, 200);
    });
    input.addEventListener("keydown", function (e) {
      var n = rows.length;
      if (e.key === "ArrowDown") { e.preventDefault(); if (n) { setActive(active < 0 ? 0 : Math.min(n - 1, active + 1)); } }
      else if (e.key === "ArrowUp") { e.preventDefault(); if (n) { setActive(Math.max(0, active - 1)); } }
      else if (e.key === "Enter") {
        e.preventDefault();
        if (input.value.trim() !== lastQuery) { clearTimeout(timer); var q = input.value.trim(); var mine = ++seq;
          fetch("/api/palette?q=" + encodeURIComponent(q) + dateQuery(), { credentials: "same-origin" }).then(function (r) { return r.json(); })
            .then(function (data) { if (mine === seq) { lastQuery = q; render(data); act(active); } });
          return; }
        act(active);
      }
    });
    if (/[?&]search=1\b/.test(window.location.search)) { openSearch(); }
  }

  /* ---- Today: Customise, ticks, Needs you, recents, morning card, refresh ---- */
  var todayBody = doc.getElementById("today-body");
  if (todayBody) {
    var customList = doc.getElementById("today-custom-list");
    var customForm = doc.querySelector("form.js-customise");
    var refreshing = null;
    var customOpen = function () { var c = doc.getElementById("today-customise"); try { return !!c && c.matches(":popover-open"); } catch (err) { return false; } };
    var refresh = function (focus) {
      if (refreshing) { return refreshing; }
      refreshing = fetch(window.location.pathname, { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) { throw r; } return r.text(); })
        .then(function (html) {
          var page = new DOMParser().parseFromString(html, "text/html");
          var body = page.getElementById("today-body"), lst = page.getElementById("today-custom-list");
          if (body) { todayBody.innerHTML = body.innerHTML; }
          if (lst && customList) { customList.innerHTML = lst.innerHTML; }
          if (focus) { var f = customList.querySelector(focus); if (f && !f.disabled) { f.focus(); } }
        })
        .catch(function () {})
        .then(function () { refreshing = null; });
      return refreshing;
    };
    var layout = function () {
      var hidden = [], order = [];
      customList.querySelectorAll(".o-custom-row").forEach(function (row) {
        var key = row.getAttribute("data-key");
        if (!row.querySelector("[data-toggle]").checked) { hidden.push(key); }
        if (row.querySelector("[data-move]")) { order.push(key); }
      });
      return { hidden: hidden, order: order };
    };
    var saveLayout = function (data, focus) {
      return sendJSON("PUT", "/api/today/layout", data).then(function () { return refresh(focus); }).catch(function () {
        toast(customForm.getAttribute("data-error"), { error: true });
        return refresh();
      });
    };
    if (customForm) {
      customForm.addEventListener("change", function (e) {
        if (e.target.matches("[data-toggle]")) { saveLayout({ hidden: layout().hidden }); }
      });
      customForm.addEventListener("click", function (e) {
        var mv = e.target.closest("[data-move]");
        if (mv) {
          e.preventDefault();
          var row = mv.closest(".o-custom-row"), key = row.getAttribute("data-key"), order = layout().order;
          var i = order.indexOf(key), j = i + (mv.getAttribute("data-move") === "up" ? -1 : 1);
          if (i < 0 || j < 0 || j >= order.length) { return; }
          order[i] = order[j]; order[j] = key;
          saveLayout({ order: order }, '[data-key="' + key + '"] [data-move="' + mv.getAttribute("data-move") + '"]');
          return;
        }
        if (e.target.closest("[data-reset]")) { e.preventDefault(); saveLayout({ hidden: [], order: [] }); }
      });
      customForm.addEventListener("submit", function (e) { e.preventDefault(); });
    }
    todayBody.addEventListener("click", function (e) {
      var tick = e.target.closest(".o-tick[data-check]");
      if (tick) {
        e.preventDefault();
        tick.disabled = true; tick.setAttribute("aria-pressed", "true");
        sendJSON("POST", tick.getAttribute("data-check"), {}).then(function (res) {
          if (res && res.message) { toast(res.message); }
          refresh();
        }).catch(function () { tick.disabled = false; tick.removeAttribute("aria-pressed"); toast(todayBody.getAttribute("data-error") || "×", { error: true }); });
        return;
      }
      var pill = e.target.closest("[data-card-target]");
      if (pill) {
        var target = doc.getElementById(pill.getAttribute("data-card-target"));
        if (target) { e.preventDefault(); target.scrollIntoView({ behavior: "smooth", block: "center" }); target.classList.add("is-flash"); setTimeout(function () { target.classList.remove("is-flash"); }, 1200); }
        return;
      }
      if (e.target.closest("[data-attn-more]")) { e.target.closest(".o-attn-strip").classList.add("show-all"); }
    });
    todayBody.addEventListener("submit", function (e) {
      var form = e.target;
      if (form.matches(".js-recents-clear")) {
        e.preventDefault();
        post(form.action, {}).then(function () { var s = form.closest(".o-recent"); if (s) { s.remove(); } });
      } else if (form.matches(".js-morning")) { e.preventDefault(); }
    });
    todayBody.addEventListener("change", function (e) {
      var form = e.target.closest("form.js-morning");
      if (!form) { return; }
      var on = form.querySelector("[name=on]").checked, time = form.querySelector("[name=time]");
      time.hidden = !on;
      if (time.value === "" && e.target === time) { return; }
      sendJSON("PUT", "/api/today/morning", { on: on, time: time.value }).then(function (res) {
        time.value = res.time; time.hidden = !res.on; form.querySelector("[name=on]").checked = res.on;
      }).catch(function () { toast(todayBody.getAttribute("data-error") || "×", { error: true }); });
    });
    doc.addEventListener("oustal:changed", function () { refresh(); });
    var every = parseInt(todayBody.getAttribute("data-refresh") || "0", 10);
    if (every > 0) {
      setInterval(function () { if (!doc.hidden && !(search && search.open) && !customOpen()) { refresh(); } }, every * 1000);
      doc.addEventListener("visibilitychange", function () { if (!doc.hidden) { refresh(); } });
    }
  }

  /* ---- Toasts ---- */
  doc.querySelectorAll(".o-toast").forEach(function (t) {
    var hide = function () { t.remove(); };
    var timer = setTimeout(hide, 6000);
    t.addEventListener("mouseenter", function () { clearTimeout(timer); });
    t.addEventListener("mouseleave", function () { timer = setTimeout(hide, 3000); });
    var x = t.querySelector("[data-dismiss]");
    if (x) { x.addEventListener("click", hide); }
  });

  /* ---- Drag and drop ordering (Apps page in edit mode, pinned list) ---- */
  doc.querySelectorAll(".js-sortable").forEach(function (box) {
    var dragged = null;
    box.addEventListener("dragstart", function (e) {
      var item = e.target.closest("[data-id]");
      if (!item || item.parentNode !== box) { return; }
      dragged = item; item.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", item.getAttribute("data-id")); } catch (err) {}
    });
    box.addEventListener("dragover", function (e) {
      if (!dragged) { return; }
      e.preventDefault();
      var over = e.target.closest("[data-id]");
      if (!over || over === dragged || over.parentNode !== box) { return; }
      var r = over.getBoundingClientRect();
      var horizontal = box.getAttribute("data-axis") !== "y";
      var after = horizontal ? (e.clientX > r.left + r.width / 2) : (e.clientY > r.top + r.height / 2);
      box.insertBefore(dragged, after ? over.nextSibling : over);
    });
    box.addEventListener("dragend", function () {
      if (!dragged) { return; }
      dragged.classList.remove("is-dragging"); dragged = null;
      var order = Array.prototype.map.call(box.querySelectorAll(":scope > [data-id]"), function (el) { return el.getAttribute("data-id"); });
      post(box.getAttribute("data-url"), { order: order }, true);
    });
  });
  doc.querySelectorAll("[data-leave-edit]").forEach(function (area) {
    area.addEventListener("click", function (e) {
      if (e.target === area) { window.location = area.getAttribute("data-leave-edit"); }
    });
  });

  /* ---- Account page: rail follows the visible section ---- */
  var rail = doc.querySelector(".o-settings-rail[data-spy]");
  if (rail && "IntersectionObserver" in window) {
    var links = rail.querySelectorAll("a[href^='#']");
    var obs = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          links.forEach(function (l) { l.classList.toggle("is-current", l.getAttribute("href") === "#" + en.target.id); });
        }
      });
    }, { rootMargin: "-80px 0px -60% 0px" });
    links.forEach(function (l) { var s = doc.querySelector(l.getAttribute("href")); if (s) { obs.observe(s); } });
  }

  /* ---- Password rules, checked while typing ---- */
  doc.querySelectorAll("[data-pw-rules]").forEach(function (field) {
    var rules = doc.getElementById(field.getAttribute("data-pw-rules"));
    if (!rules) { return; }
    var check = function () {
      var v = field.value;
      var ok = { length: v.length >= 10, digit: /\d/.test(v), symbol: /[^\w\s]|_/.test(v) };
      rules.querySelectorAll("[data-rule]").forEach(function (li) { li.classList.toggle("is-ok", !!ok[li.getAttribute("data-rule")]); });
    };
    field.addEventListener("input", check); check();
  });

  /* ---- Temporary chat: nothing is kept, leaving is enough (decision 17) ---- */
  doc.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { if (el.form) { el.form.requestSubmit(); } });   // a form marked so submits itself (its app's script)
  });
})();
