/* Notes — the page script of the app. Every action also works as a plain form post; this file makes the app feel
   instant: the composer (a draft kept in the page until it closes), the note dialog with autosave and a conflict
   notice, the light rich-text editor, the list editor (Enter, Backspace, Tab, drag and drop), colours, labels,
   sharing, the masonry grid, drag and drop of cards, selection, instant search, toasts with Undo. No inline script
   or style attribute (strict CSP; positions are set through the CSSOM). Uses the core page API window.oustal. */
(function () {
  "use strict";
  var doc = document;
  var root = doc.getElementById("notes-main");
  if (!root) { return; }
  var O = window.oustal || {};
  var base = root.getAttribute("data-base");
  var csrf = O.csrf || (doc.querySelector('meta[name="csrf"]') || {}).content || "";
  var noteDlg = doc.getElementById("nt-note");
  var tasksDlg = doc.getElementById("nt-tasks");
  var labelsDlg = doc.getElementById("nt-labels");
  var cardColor = doc.getElementById("nt-card-color");
  var cardMore = doc.getElementById("nt-card-more");
  var view = root.getAttribute("data-view");
  var listUrl = /\/n\//.test(location.pathname) ? base + ({ archive: "/archive", trash: "/trash" }[view] || "/") : location.pathname + location.search;

  function t(name) { return root.getAttribute("data-t-" + name) || ""; }
  function count(name, n) { return fill(n === 1 && t(name + "-one") ? t(name + "-one") : t(name), { n: n }); }
  function fill(text, vars) { return text.replace(/\{(\w+)\}/g, function (m, k) { return vars[k] !== undefined ? vars[k] : m; }); }
  function toast(msg, opts) { if (msg && O.toast) { O.toast(msg, opts); } }
  function failed() { toast(t("error"), { error: true }); }
  function uuid() {
    if (window.crypto && crypto.randomUUID) { try { return crypto.randomUUID(); } catch (e) {} }
    var b = new Uint8Array(16); crypto.getRandomValues(b);
    b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    var h = Array.prototype.map.call(b, function (x) { return (x + 256).toString(16).slice(1); }).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }
  function headers(json) {
    var h = { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Accept": "application/json" };
    if (json) { h["Content-Type"] = "application/json"; }
    return h;
  }
  function answer(r) {
    return r.json().catch(function () { return {}; }).then(function (j) {
      if (!r.ok) { var err = new Error("http " + r.status); err.status = r.status; err.body = j; throw err; }
      return j;
    });
  }
  /* POST JSON (or a FormData) to an app path; resolves with the JSON answer, rejects with {status, body}. */
  function send(url, data, keepalive) {
    var form = data instanceof FormData;
    return fetch(url, { method: "POST", credentials: "same-origin", headers: headers(!form), keepalive: !!keepalive,
      body: form ? data : JSON.stringify(data || {}) }).then(answer);
  }
  function ask(question, detail, label) {
    var d = doc.getElementById("o-confirm");
    if (!d) { return Promise.resolve(window.confirm(question)); }
    return new Promise(function (resolve) {
      d.querySelector(".o-dialog-title").textContent = question;
      d.querySelector(".o-dialog-desc").textContent = detail || "";
      var ok = d.querySelector("[data-confirm-ok]");
      ok.textContent = label || ok.getAttribute("data-default");
      var yes = false;
      ok.onclick = function () { yes = true; d.close(); };
      d.addEventListener("close", function () { resolve(yes); }, { once: true });
      d.showModal();
    });
  }

  /* ---- Popovers inside the editor: placed next to the button that opened them (CSSOM positions) ---- */
  function place(pop, anchor) {
    if (!anchor) { return; }
    var r = anchor.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    var left = r.left, top = r.bottom + 6;
    if (top + h > vh - 8 && r.top - h - 6 > 8) { top = r.top - h - 6; }
    left = Math.max(8, Math.min(left, vw - w - 8));
    top = Math.max(8, Math.min(top, vh - h - 8));
    pop.style.left = left + "px"; pop.style.top = top + "px";
  }
  doc.addEventListener("toggle", function (e) {
    var pop = e.target;
    if (!pop || !pop.hasAttribute || !pop.hasAttribute("data-nt-place") || e.newState !== "open") { return; }
    place(pop, pop._opener);
    if (pop.hasAttribute("data-labels-pop")) {
      var find = pop.querySelector("[data-labels-find]");
      if (find) { find.value = ""; filterLabels(pop); setTimeout(function () { find.focus(); }, 0); }
    }
  }, true);
  doc.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[popovertarget]");
    if (b) { var p = doc.getElementById(b.getAttribute("popovertarget")); if (p) { p._opener = b; } }
  }, true);

  /* ---- Masonry: cards dealt left to right, one per column in turn (reading goes along the rows) ---- */
  function layout(force) {
    var asList = root.classList.contains("is-list");
    var boxes = Array.prototype.slice.call(doc.querySelectorAll("#nt-board [data-cards]"));
    var most = 0;
    boxes.forEach(function (box) {
      if (!box._cards) { box._cards = Array.prototype.slice.call(box.querySelectorAll(".nt-card")); }
      most = Math.max(most, box._cards.length);
    });
    boxes.forEach(function (box) {
      var cards = box._cards;
      var width = box.parentElement.clientWidth;
      var fluid = asList || width < 600;
      var cols = asList ? 1 : (width < 600 ? 2 : Math.max(2, Math.min(6, Math.floor((width + 16) / 256))));
      /* Fewer notes than columns: only the columns needed, the same for every section so they line up. */
      if (!fluid) { cols = Math.max(1, Math.min(cols, most)); }
      if (!force && box._cols === cols && box._fluid === fluid && box._n === cards.length) { return; }
      box._cols = cols; box._fluid = fluid; box._n = cards.length;
      box.textContent = "";
      var columns = [];
      for (var i = 0; i < cols; i++) { var c = doc.createElement("div"); c.className = "nt-col"; columns.push(c); box.appendChild(c); }
      cards.forEach(function (card, j) { columns[j % cols].appendChild(card); });
      box.classList.add("is-masonry");
      box.classList.toggle("is-fluid", fluid);
      var title = box.parentElement.querySelector(".nt-section-title");
      if (title) {
        title.style.maxWidth = fluid ? "" : (cols * 240 + (cols - 1) * 16) + "px";
        title.style.marginLeft = fluid ? "" : "auto"; title.style.marginRight = fluid ? "" : "auto";
      }
    });
  }
  if (window.ResizeObserver) {
    var lastW = 0;
    new ResizeObserver(function (entries) {
      var w = entries[0].contentRect.width;
      if (Math.abs(w - lastW) > 2) { lastW = w; layout(); }
    }).observe(root.querySelector(".nt-main"));
  }
  layout(true);

  /* ---- Refresh: fetch the list page again and swap the regions (board, filters, rail labels, label dialog) ---- */
  var refreshing = null, again = false;
  function refresh() {
    if (refreshing) { again = true; return refreshing; }
    refreshing = fetch(listUrl, { credentials: "same-origin" }).then(function (r) { if (!r.ok) { throw r; } return r.text(); })
      .then(function (html) { swap(new DOMParser().parseFromString(html, "text/html")); })
      .catch(function () {})
      .then(function () { refreshing = null; if (again) { again = false; refresh(); } });
    return refreshing;
  }
  function swap(page) {
    doc.querySelectorAll("[data-region]").forEach(function (el) {
      var fresh = page.getElementById(el.id);
      if (!fresh) { return; }
      if (el.id === "nt-labels-body" && labelsDlg && labelsDlg.open) { return; }      /* do not redraw under the cursor */
      el.innerHTML = fresh.innerHTML;
      if (el.id === "nt-filters") { el.hidden = fresh.hidden && !(doc.activeElement && doc.activeElement.hasAttribute("data-search-input")); }
    });
    var title = page.querySelector(".nt-title"), mine = doc.querySelector(".nt-title");
    if (title && mine) { mine.textContent = title.textContent; }
    var hasComposer = !!page.querySelector("[data-composer]"), composerEl = doc.querySelector("[data-composer]");
    if (composerEl && !composerEl.classList.contains("is-open")) { composerEl.hidden = !hasComposer; }
    var clear = page.querySelector("[data-search-clear]"), myClear = doc.querySelector("[data-search-clear]");
    if (clear && !myClear) { doc.querySelector("form[data-nt-search]").appendChild(clear.cloneNode(true)); }
    if (!clear && myClear) { myClear.remove(); }
    var fabs = doc.querySelector(".nt-fabs"); if (fabs) { fabs.hidden = !page.querySelector(".nt-fabs"); }
    selected = {}; updateSelection();
    layout(true);
  }

  /* ---- Instant search (keywords, decision 10): the list page answers, the regions are swapped ---- */
  var searchForm = doc.querySelector("form[data-nt-search]"), searchInput = doc.querySelector("[data-search-input]"), searchTimer = null;
  function runSearch() {
    var q = searchInput.value.trim();
    var params = new URLSearchParams(new FormData(searchForm));
    if (!q) { params.delete("q"); }
    var qs = params.toString();
    listUrl = base + "/" + (qs ? "?" + qs : (view === "home" ? "" : ""));
    if (!qs && view !== "home") { listUrl = base + ({ archive: "/archive", trash: "/trash" }[view] || (view === "label" ? "/label/" + root.getAttribute("data-label") : "/")); }
    history.replaceState(null, "", listUrl);
    refresh();
  }
  if (searchForm) {
    searchForm.addEventListener("submit", function (e) { e.preventDefault(); clearTimeout(searchTimer); runSearch(); });
    searchInput.addEventListener("input", function () { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 300); });
    searchInput.addEventListener("focus", function () { var f = doc.getElementById("nt-filters"); if (f && view !== "trash") { f.hidden = false; } });
    searchInput.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && searchInput.value) { e.preventDefault(); searchInput.value = ""; runSearch(); }
    });
    searchForm.addEventListener("click", function (e) {
      var c = e.target.closest("[data-search-clear]");
      if (c) { e.preventDefault(); searchInput.value = ""; searchForm.querySelectorAll('input[type="hidden"]').forEach(function (x) { x.remove(); }); listUrl = base + "/"; history.replaceState(null, "", listUrl); refresh(); }
    });
  }
  root.addEventListener("click", function (e) {
    var chip = e.target.closest("#nt-filters a");
    if (!chip) { return; }
    e.preventDefault();
    var u = new URL(chip.href, location.href);
    searchForm.querySelectorAll('input[type="hidden"]').forEach(function (x) { x.remove(); });
    ["kind", "shared", "color", "label"].forEach(function (k) {
      if (u.searchParams.get(k)) { var h = doc.createElement("input"); h.type = "hidden"; h.name = k; h.value = u.searchParams.get(k); searchForm.appendChild(h); }
    });
    searchInput.value = u.searchParams.get("q") || searchInput.value;
    runSearch();
  });

  /* ---- Grid / list layout (saved on the server for this person) ---- */
  var viewForm = doc.querySelector("[data-viewform]");
  if (viewForm) {
    viewForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var input = viewForm.querySelector('[name="view"]'), btn = viewForm.querySelector("[data-view-toggle]");
      var next = input.value;
      root.classList.toggle("is-list", next === "list");
      var board = doc.getElementById("nt-board"); if (board) { board.classList.toggle("is-list", next === "list"); }
      input.value = next === "list" ? "grid" : "list";
      var label = next === "list" ? btn.getAttribute("data-grid-label") : btn.getAttribute("data-list-label");
      btn.setAttribute("aria-label", label); btn.setAttribute("title", label);
      layout(true);
      send(base + "/view", { view: next }).catch(failed);
    });
  }

  /* ---- Cards: open, quick actions, colour, menu ---- */
  function cardOf(el) { return el && el.closest ? el.closest(".nt-card") : null; }
  var menuNote = null;
  root.addEventListener("click", function (e) {
    var open = e.target.closest("[data-open-note]");
    if (open) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) { e.preventDefault(); toggleSelect(cardOf(open)); return; }
      if (Object.keys(selected).length) { e.preventDefault(); toggleSelect(cardOf(open)); return; }
      e.preventDefault(); openNote(open.getAttribute("data-open-note")); return;
    }
    var sel = e.target.closest("[data-select]");
    if (sel) { e.preventDefault(); toggleSelect(cardOf(sel)); return; }
    var share = e.target.closest("[data-card-share]");
    if (share) { e.preventDefault(); openNote(cardOf(share).getAttribute("data-note"), function (ed) { ed.openShare(); }); return; }
    var col = e.target.closest("[data-card-color]");
    if (col) { menuNote = cardOf(col); markSwatches(cardColor, menuNote.getAttribute("data-color")); return; }
    var more = e.target.closest("[data-card-more]");
    if (more) {
      menuNote = cardOf(more);
      var pin = cardMore.querySelector("[data-pin-label]");
      pin.textContent = menuNote.getAttribute("data-pinned") ? pin.getAttribute("data-unpin") : pin.getAttribute("data-pin");
      var tr = cardMore.querySelector("[data-trash-label]");
      tr.textContent = menuNote.getAttribute("data-owner") ? tr.getAttribute("data-owner") : tr.getAttribute("data-member");
    }
  });
  var selColor = doc.querySelector("[data-sel-color]");
  if (selColor) { selColor.addEventListener("click", function () { menuNote = null; markSwatches(cardColor, ""); }); }
  function markSwatches(pop, current) {
    pop.querySelectorAll("[data-set-color]").forEach(function (b) {
      var on = b.getAttribute("data-set-color") === current;
      b.classList.toggle("is-current", on); b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  if (cardColor) {
    cardColor.addEventListener("click", function (e) {
      var b = e.target.closest("[data-set-color]");
      if (!b) { return; }
      var color = b.getAttribute("data-set-color");
      cardColor.hidePopover();
      if (!menuNote) { bulk("color", { color: color }); return; }
      var card = menuNote, id = card.getAttribute("data-note");
      card.className = card.className.replace(/\bnt-c-[a-z]+\b/, "nt-c-" + color);
      card.setAttribute("data-color", color);
      send(base + "/n/" + id, { color: color }).then(function () { refresh(); }).catch(function () { failed(); refresh(); });
    });
  }
  if (cardMore) {
    cardMore.addEventListener("click", function (e) {
      var b = e.target.closest("[data-card-act]");
      if (!b || !menuNote) { return; }
      cardMore.hidePopover();
      var card = menuNote, id = card.getAttribute("data-note"), act = b.getAttribute("data-card-act");
      if (act === "pin") { send(base + "/n/" + id + "/state", { pinned: card.getAttribute("data-pinned") ? 0 : 1 }).then(function () { refresh(); }).catch(failed); }
      else if (act === "labels") { openNote(id, function (ed) { ed.openPopover("labels"); }); }
      else if (act === "share") { openNote(id, function (ed) { ed.openShare(); }); }
      else if (act === "copy") { send(base + "/n/" + id + "/copy", {}).then(function (r) { toast(r.message); refresh(); }).catch(failed); }
      else if (act === "trash") { trashNote(id, card.getAttribute("data-owner")); }
    });
  }
  function trashNote(id, owner) {
    return send(base + "/n/" + id + "/trash", {}).then(function (r) {
      var opts = {};
      if (!r.left) { opts.action = { label: t("undo"), run: function () { send(base + "/n/" + id + "/restore", {}).then(function () { refresh(); }).catch(failed); } }; }
      toast(r.message, opts);
      refresh();
    }).catch(failed);
  }
  function archiveUndo(id, before) {
    return { label: t("undo"), run: function () {
      send(base + "/n/" + id + "/state", { archived: before.archived ? 1 : 0, pinned: before.pinned ? 1 : 0 }).then(function () { refresh(); }).catch(failed);
    } };
  }
  /* Small forms of the cards (pin, archive, restore, delete forever, empty trash). */
  root.addEventListener("submit", function (e) {
    var form = e.target.closest("form[data-card-form]");
    if (!form) { return; }
    e.preventDefault();
    var go = function () {
      var id = (cardOf(form) || { getAttribute: function () { return ""; } }).getAttribute("data-note");
      send(form.action, new FormData(form)).then(function (r) {
        var opts = {};
        if (form.hasAttribute("data-archive-form") && r.before) { opts.action = archiveUndo(id, r.before); }
        if (r.message && !/\/state$/.test(form.action) || form.hasAttribute("data-archive-form")) { toast(r.message, opts); }
        refresh();
      }).catch(failed);
    };
    if (form.hasAttribute("data-ask")) {
      ask(form.getAttribute("data-ask"), form.getAttribute("data-ask-detail"), form.getAttribute("data-ask-label")).then(function (ok) { if (ok) { go(); } });
    } else { go(); }
  });

  /* ---- Selection (Ctrl/Cmd/Shift + click, or the round check): pin, colour, archive, delete, restore ---- */
  var selected = {};
  var selbar = doc.querySelector("[data-selbar]"), head = doc.querySelector("[data-head]");
  function toggleSelect(card) {
    if (!card || !card.querySelector("[data-select]")) { return; }
    var id = card.getAttribute("data-note");
    if (selected[id]) { delete selected[id]; } else { selected[id] = true; }
    updateSelection();
  }
  function updateSelection() {
    var ids = Object.keys(selected);
    doc.querySelectorAll("#nt-board .nt-card").forEach(function (c) {
      var on = !!selected[c.getAttribute("data-note")];
      c.classList.toggle("is-selected", on);
      var b = c.querySelector("[data-select]"); if (b) { b.setAttribute("aria-pressed", on ? "true" : "false"); }
    });
    root.classList.toggle("is-selecting", ids.length > 0);
    if (selbar && head) {
      selbar.hidden = !ids.length; head.hidden = !!ids.length;
      selbar.querySelector("[data-sel-count]").textContent = count("selected", ids.length);
    }
  }
  function bulk(op, extra) {
    var ids = Object.keys(selected);
    if (!ids.length) { return; }
    var data = { op: op, ids: ids };
    Object.keys(extra || {}).forEach(function (k) { data[k] = extra[k]; });
    send(base + "/bulk", data).then(function (r) { selected = {}; updateSelection(); toast(r.message); refresh(); }).catch(failed);
  }
  if (selbar) {
    selbar.addEventListener("click", function (e) {
      if (e.target.closest("[data-sel-clear]")) { selected = {}; updateSelection(); return; }
      var b = e.target.closest("[data-sel-op]");
      if (b) { bulk(b.getAttribute("data-sel-op")); }
    });
  }
  doc.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && Object.keys(selected).length && !doc.querySelector("dialog[open]")) { selected = {}; updateSelection(); }
  });

  /* ---- Drag and drop of cards inside their section (Pinned / Others): the manual order, per person ---- */
  var dragCard = null;
  root.addEventListener("dragstart", function (e) {
    var card = e.target.closest && e.target.closest(".nt-card[draggable]");
    if (!card || e.target.closest(".nt-item")) { return; }
    dragCard = card; card.classList.add("is-dragging");
    e.dataTransfer.effectAllowed = "move";
    try { e.dataTransfer.setData("text/plain", card.getAttribute("data-note")); } catch (err) {}
  });
  function clearDrop() { doc.querySelectorAll(".is-drop-before, .is-drop-after").forEach(function (x) { x.classList.remove("is-drop-before", "is-drop-after"); }); }
  root.addEventListener("dragover", function (e) {
    if (!dragCard) { return; }
    var card = e.target.closest && e.target.closest(".nt-card");
    if (!card || card === dragCard || card.closest("[data-cards]") !== dragCard.closest("[data-cards]")) { return; }
    e.preventDefault();
    var r = card.getBoundingClientRect(), after = e.clientY > r.top + r.height / 2;
    clearDrop(); card.classList.add(after ? "is-drop-after" : "is-drop-before");
  });
  root.addEventListener("drop", function (e) {
    if (!dragCard) { return; }
    var target = doc.querySelector(".nt-card.is-drop-before, .nt-card.is-drop-after");
    if (!target) { return; }
    e.preventDefault();
    var box = dragCard.closest("[data-cards]"), list = box._cards.filter(function (c) { return c !== dragCard; });
    var at = list.indexOf(target) + (target.classList.contains("is-drop-after") ? 1 : 0);
    list.splice(at, 0, dragCard);
    box._cards = list;
    clearDrop();
    layout(true);
    send(base + "/order", { ids: list.map(function (c) { return c.getAttribute("data-note"); }) }).catch(failed);
  });
  root.addEventListener("dragend", function () {
    if (dragCard) { dragCard.classList.remove("is-dragging"); dragCard = null; clearDrop(); }
  });

  /* ======================================================================================================================
     The editor: one controller per editor element (the composer's draft or the open note).
     ====================================================================================================================== */
  function Editor(el, hooks) {
    var mode = el.getAttribute("data-mode");
    var draft = mode === "draft";
    var id = el.getAttribute("data-id");
    var titleEl = el.querySelector("[data-title]");
    var bodyEl = el.querySelector("[data-body]");
    var status = el.querySelector("[data-status]");
    var pending = {}, saveTimer = null, chain = Promise.resolve(), itemTimers = {}, lastSent = null;
    var api = { el: el, draft: draft };
    hooks = hooks || {};

    function url(path) { return base + "/n/" + id + (path || ""); }
    function setStatus(text) { if (status) { status.textContent = text; } }
    function serial(fn) {
      chain = chain.then(fn, fn);
      return chain;
    }
    function fail(err) {
      if (err && err.status === 404) { toast(t("gone"), { error: true }); if (hooks.gone) { hooks.gone(); } return; }
      if (err && err.status === 413) { toast(t("too-long"), { error: true }); return; }
      failed();
    }

    /* --- Autosave of title and text (500 / 600 ms after the last key, and on leaving) --- */
    function queue(field, value, delay) {
      if (draft) { return; }
      pending[field] = value;
      setStatus(t("saving"));
      clearTimeout(saveTimer);
      saveTimer = setTimeout(flush, delay);
    }
    function flush(keepalive) {
      clearTimeout(saveTimer);
      if (draft || !Object.keys(pending).length) { return chain; }
      var data = pending; pending = {};
      return serial(function () {
        data.revision = el.getAttribute("data-revision");
        lastSent = data;
        return send(url(""), data, keepalive).then(function (r) {
          el.setAttribute("data-revision", r.revision);
          setStatus(r.edited || t("saved"));
          var state = doc.querySelector("[data-save-state]");
          if (state) { state.classList.remove("o-save-state--warn"); }
        }).catch(function (err) {
          if (err && err.status === 409) { conflict(err.body, data); return; }
          Object.keys(data).forEach(function (k) { if (k !== "revision" && !(k in pending)) { pending[k] = data[k]; } });
          fail(err);
        });
      });
    }
    api.flush = function (keepalive) {
      Object.keys(itemTimers).forEach(function (k) { clearTimeout(itemTimers[k].timer); itemTimers[k].run(); });
      return flush(keepalive);
    };

    /* --- Changed elsewhere: show their version or keep mine (no merge: simple conflict protection) --- */
    var bar = el.querySelector("[data-conflict]"), theirs = null, mine = null;
    function conflict(cur, data) {
      theirs = cur; mine = data;
      if (!bar) { return; }
      bar.querySelector("[data-conflict-text]").textContent = cur.message || "";
      bar.hidden = false;
      setStatus("");
    }
    if (bar) {
      bar.addEventListener("click", function (e) {
        if (e.target.closest("[data-conflict-reload]") && theirs) {
          if (titleEl) { titleEl.value = theirs.title || ""; }
          if (bodyEl) { bodyEl.innerHTML = theirs.body || ""; }
          el.setAttribute("data-revision", theirs.revision);
          pending = {}; bar.hidden = true; setStatus(theirs.edited || "");
        }
        if (e.target.closest("[data-conflict-keep]") && theirs) {
          el.setAttribute("data-revision", theirs.revision);
          bar.hidden = true;
          Object.keys(mine).forEach(function (k) { if (k !== "revision") { pending[k] = mine[k]; } });
          if (titleEl) { pending.title = titleEl.value; }
          if (bodyEl) { pending.body = bodyEl.innerHTML; }
          flush();
        }
      });
    }

    /* --- Title: Enter goes to the text (or the list) --- */
    if (titleEl) {
      titleEl.addEventListener("input", function () { queue("title", titleEl.value, 500); });
      titleEl.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          e.preventDefault();
          var next = bodyEl || el.querySelector(".nt-item-text") || el.querySelector("[data-add-item]");
          if (next) { next.focus(); }
        }
      });
      titleEl.addEventListener("blur", function () { flush(); });
    }

    /* --- The text: paragraphs, H1, H2, bold, italic, underline, links (cleaned on the server) --- */
    if (bodyEl && bodyEl.isContentEditable) {
      try { doc.execCommand("defaultParagraphSeparator", false, "p"); } catch (err) {}
      bodyEl.addEventListener("input", function () {
        if (bodyEl.innerHTML === "<br>" || bodyEl.innerHTML === "<p><br></p>") { bodyEl.innerHTML = ""; }
        queue("body", bodyEl.innerHTML, 600);
      });
      bodyEl.addEventListener("blur", function () { flush(); });
      bodyEl.addEventListener("paste", function (e) {
        var text = (e.clipboardData || window.clipboardData).getData("text/plain");
        if (text === undefined) { return; }
        e.preventDefault();
        doc.execCommand("insertText", false, text);
      });
      bodyEl.addEventListener("focus", function () {
        if (!bodyEl.innerHTML.trim()) { try { doc.execCommand("formatBlock", false, "p"); } catch (err) {} }
      });
      bodyEl.addEventListener("click", function (e) {
        var a = e.target.closest("a[href]");
        if (a && (e.ctrlKey || e.metaKey)) { window.open(a.href, "_blank", "noopener"); }
      });
    }
    var fmt = el.querySelector("[data-format]"), linkbar = el.querySelector("[data-linkbar]"), savedRange = null;
    function inBody(node) { return bodyEl && node && bodyEl.contains(node.nodeType === 1 ? node : node.parentNode); }
    function blockTag() {
      try { return String(doc.queryCommandValue("formatBlock") || "").toLowerCase().replace(/[<>]/g, ""); } catch (err) { return ""; }
    }
    function fmtState() {
      if (!fmt) { return; }
      var s = window.getSelection();
      var inside = s && s.rangeCount && inBody(s.anchorNode);
      fmt.querySelectorAll("[data-fmt]").forEach(function (b) {
        var k = b.getAttribute("data-fmt"), on = false;
        if (inside) {
          try {
            if (k === "bold" || k === "italic" || k === "underline") { on = doc.queryCommandState(k); }
            else if (k === "h1" || k === "h2") { on = blockTag() === k; }
            else if (k === "link") { on = !!(s.anchorNode && (s.anchorNode.nodeType === 1 ? s.anchorNode : s.anchorNode.parentNode).closest("a")); }
          } catch (err) {}
        }
        b.classList.toggle("is-on", !!on);
      });
    }
    if (fmt) {
      doc.addEventListener("selectionchange", fmtState);
      fmt.addEventListener("mousedown", function (e) { if (e.target.closest("[data-fmt]")) { e.preventDefault(); } });
      fmt.addEventListener("click", function (e) {
        var b = e.target.closest("[data-fmt]");
        if (!b) { return; }
        var k = b.getAttribute("data-fmt");
        var s = window.getSelection();
        if (!s.rangeCount || !inBody(s.anchorNode)) { bodyEl.focus(); }
        if (k === "bold" || k === "italic" || k === "underline") { doc.execCommand(k, false, null); }
        else if (k === "h1" || k === "h2") { doc.execCommand("formatBlock", false, blockTag() === k ? "p" : k); }
        else if (k === "clear") { doc.execCommand("removeFormat", false, null); doc.execCommand("unlink", false, null); doc.execCommand("formatBlock", false, "p"); }
        else if (k === "link") { openLink(); return; }
        queue("body", bodyEl.innerHTML, 300);
        fmtState();
      });
    }
    function openLink() {
      var s = window.getSelection();
      savedRange = s.rangeCount ? s.getRangeAt(0).cloneRange() : null;
      var node = s.anchorNode && (s.anchorNode.nodeType === 1 ? s.anchorNode : s.anchorNode.parentNode);
      var a = node && node.closest ? node.closest("a") : null;
      var input = linkbar.querySelector("[data-link-input]");
      input.value = a ? a.getAttribute("href") : "";
      linkbar.hidden = false; fmt.hidden = true;
      linkLabel();
      input.focus();
    }
    function linkLabel() {
      var btn = linkbar.querySelector("[data-link-apply]"), input = linkbar.querySelector("[data-link-input]");
      btn.textContent = input.value.trim() ? btn.getAttribute("data-add") : btn.getAttribute("data-remove");
    }
    function closeLink() { linkbar.hidden = true; fmt.hidden = false; }
    function applyLink() {
      var input = linkbar.querySelector("[data-link-input]"), href = input.value.trim();
      closeLink();
      bodyEl.focus();
      if (savedRange) { var s = window.getSelection(); s.removeAllRanges(); s.addRange(savedRange); }
      if (!href) { doc.execCommand("unlink", false, null); }
      else {
        if (!/^(https?:|mailto:|\/)/i.test(href)) { href = (/^[^\s@]+@[^\s@]+$/.test(href) ? "mailto:" : "https://") + href; }
        if (savedRange && savedRange.collapsed) { doc.execCommand("insertHTML", false, '<a href="' + href.replace(/"/g, "&quot;").replace(/</g, "&lt;") + '">' + href.replace(/&/g, "&amp;").replace(/</g, "&lt;") + "</a>"); }
        else { doc.execCommand("createLink", false, href); }
      }
      queue("body", bodyEl.innerHTML, 200);
    }
    if (linkbar) {
      linkbar.querySelector("[data-link-input]").addEventListener("input", linkLabel);
      linkbar.querySelector("[data-link-input]").addEventListener("keydown", function (e) {
        if (e.key === "Enter") { e.preventDefault(); applyLink(); }
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeLink(); bodyEl.focus(); }
      });
      linkbar.querySelector("[data-link-apply]").addEventListener("click", applyLink);
    }

    /* --- Pin, archive, colour --- */
    var pinBtn = el.querySelector("[data-ed-pin]");
    if (pinBtn) {
      pinBtn.addEventListener("click", function () {
        var on = pinBtn.getAttribute("aria-pressed") !== "true";
        pinBtn.setAttribute("aria-pressed", on ? "true" : "false");
        var label = on ? pinBtn.getAttribute("data-unpin") : pinBtn.getAttribute("data-pin");
        pinBtn.setAttribute("aria-label", label); pinBtn.setAttribute("title", label);
        el.setAttribute("data-pinned", on ? "1" : "");
        if (!draft) { send(url("/state"), { pinned: on ? 1 : 0 }).then(function () { refresh(); }).catch(fail); }
      });
    }
    var archBtn = el.querySelector("[data-ed-archive]");
    if (archBtn) {
      archBtn.addEventListener("click", function () {
        var archiving = !el.getAttribute("data-archived");
        api.flush().then(function () {
          return send(url("/state"), { archived: archiving ? 1 : 0 });
        }).then(function (r) {
          toast(r.message, { action: archiveUndo(id, r.before) });
          if (hooks.close) { hooks.close(true); }
          refresh();
        }).catch(fail);
      });
    }
    el.addEventListener("click", function (e) {
      var b = e.target.closest("[data-set-color]");
      if (!b || !el.contains(b)) { return; }
      var color = b.getAttribute("data-set-color");
      el.className = el.className.replace(/\bnt-c-[a-z]+\b/, "nt-c-" + color);
      el.setAttribute("data-color", color);
      var pop = b.closest("[popover]");
      markSwatches(pop, color);
      if (!draft) { send(url(""), { color: color }).then(function () { refresh(); }).catch(fail); }
    });

    /* --- Labels: the person's own (core tags, decision 13) --- */
    var labelsPop = el.querySelector("[data-labels-pop]");
    function chosenLabels() {
      return Array.prototype.map.call(el.querySelectorAll("[data-label-cb]:checked"), function (c) { return c.value; });
    }
    function drawChips(labels) {
      var box = el.querySelector("[data-ed-chips]");
      box.querySelectorAll("[data-label-chip]").forEach(function (c) { c.remove(); });
      labels.forEach(function (l) {
        var chip = doc.createElement("span");
        chip.className = "nt-chip o-tagc-" + l.tone; chip.setAttribute("data-label-chip", l.id);
        var dot = doc.createElement("span"); dot.className = "o-tagdot"; chip.appendChild(dot);
        var txt = doc.createElement("span"); txt.className = "nt-chip-text"; txt.textContent = l.name; chip.appendChild(txt);
        var x = doc.createElement("button"); x.type = "button"; x.className = "nt-chip-x"; x.setAttribute("data-unlabel", l.id);
        x.setAttribute("aria-label", l.name);
        var xi = doc.getElementById("nt-i-x"); if (xi) { x.appendChild(xi.content.cloneNode(true)); } else { x.textContent = "×"; }
        chip.appendChild(x);
        box.appendChild(chip);
      });
    }
    function labelInfo(cb) {
      var row = cb.closest(".nt-label-row"), dot = row.querySelector(".o-tagdot");
      var m = dot.className.match(/o-tagc-(\d)/);
      return { id: cb.value, name: row.textContent.trim(), tone: m ? m[1] : 0 };
    }
    function saveLabels(make) {
      el.setAttribute("data-labels", chosenLabels().join(","));
      if (draft && !make) {
        drawChips(Array.prototype.map.call(el.querySelectorAll("[data-label-cb]:checked"), labelInfo));
        return Promise.resolve();
      }
      var target = draft ? base + "/labels" : url("/labels");
      var data = draft ? { name: make } : { labels: chosenLabels() };
      if (make && !draft) { data.make = make; }
      return send(target, data).then(function (r) {
        var made = draft ? r : r.made;
        if (made) { addLabelRow(made); }
        if (draft) { drawChips(Array.prototype.map.call(el.querySelectorAll("[data-label-cb]:checked"), labelInfo)); el.setAttribute("data-labels", chosenLabels().join(",")); }
        else { drawChips(r.labels || []); }
        refresh();
      }).catch(fail);
    }
    function addLabelRow(tag) {
      var list = labelsPop.querySelector("[data-labels-list]");
      var existing = list.querySelector('[data-label-cb][value="' + tag.id + '"]');
      if (existing) { existing.checked = true; return; }
      var row = doc.createElement("label"); row.className = "nt-label-row"; row.setAttribute("data-name", tag.name.toLowerCase());
      var cb = doc.createElement("input"); cb.type = "checkbox"; cb.className = "nt-cb"; cb.value = tag.id; cb.checked = true; cb.setAttribute("data-label-cb", "");
      var dot = doc.createElement("span"); dot.className = "o-tagdot o-tagc-" + tag.tone;
      var name = doc.createElement("span"); name.className = "nt-ellipsis"; name.textContent = tag.name;
      row.appendChild(cb); row.appendChild(dot); row.appendChild(name);
      list.appendChild(row);
      var none = labelsPop.querySelector("[data-labels-none]"); if (none) { none.hidden = true; }
    }
    if (labelsPop) {
      labelsPop.addEventListener("change", function (e) { if (e.target.hasAttribute("data-label-cb")) { saveLabels(); } });
      var find = labelsPop.querySelector("[data-labels-find]");
      find.addEventListener("input", function () { filterLabels(labelsPop); });
      find.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          e.preventDefault();
          var name = find.value.replace(/^#/, "").trim().slice(0, 40);
          if (!name) { return; }
          var hit = null;
          labelsPop.querySelectorAll(".nt-label-row").forEach(function (row) { if (row.getAttribute("data-name") === name.toLowerCase()) { hit = row.querySelector("[data-label-cb]"); } });
          if (hit) { hit.checked = !hit.checked; saveLabels(); } else { saveLabels(name); }
          find.value = ""; filterLabels(labelsPop);
        }
      });
      labelsPop.querySelector("[data-labels-make]").addEventListener("click", function () {
        var name = find.value.replace(/^#/, "").trim().slice(0, 40);
        if (name) { saveLabels(name); find.value = ""; filterLabels(labelsPop); }
      });
    }
    el.addEventListener("click", function (e) {
      var x = e.target.closest("[data-unlabel]");
      if (!x) { return; }
      var cb = el.querySelector('[data-label-cb][value="' + x.getAttribute("data-unlabel") + '"]');
      if (cb) { cb.checked = false; }
      saveLabels();
    });

    /* --- Sharing (owner) / people on the note (member) --- */
    var shareDlg = el.querySelector("[data-share]");
    api.openShare = function () { if (shareDlg) { shareDlg.showModal(); shareState(); } };
    function shareRoles() {
      var roles = {};
      shareDlg.querySelectorAll("[data-role-select]").forEach(function (sel) { roles[sel.name.slice(5)] = sel.value; });
      return roles;
    }
    function shareState() {
      var btn = shareDlg.querySelector("[data-share-submit]");
      var changed = Array.prototype.some.call(shareDlg.querySelectorAll("[data-role-select]"), function (sel) {
        return sel.closest("[data-member]") && sel.value !== sel.getAttribute("data-was");
      });
      if (btn) { btn.disabled = !shareDlg.querySelector("[data-share-cb]:checked") && !changed; }
    }
    el.addEventListener("click", function (e) { if (e.target.closest("[data-open-share]")) { api.openShare(); } });
    if (shareDlg) {
      shareDlg.addEventListener("change", shareState);
      shareDlg.querySelector("form").addEventListener("submit", function (e) {
        e.preventDefault();
        var sub = e.submitter, action = sub && sub.getAttribute("formaction");
        if (draft) {
          el.setAttribute("data-members", Array.prototype.map.call(shareDlg.querySelectorAll("[data-share-cb]:checked"), function (c) { return c.value; }).join(","));
          el.setAttribute("data-roles", JSON.stringify(shareRoles()));
          shareDlg.close();
          return;
        }
        if (sub && sub.hasAttribute("data-leave")) {
          var box = shareDlg.querySelector("[data-leave-confirm]");
          if (box.hidden) { box.hidden = false; sub.querySelector("span").textContent = sub.getAttribute("data-confirm-label"); return; }
          api.flush().then(function () { return send(action, {}); }).then(function (r) {
            toast(r.message); shareDlg.close(); if (hooks.close) { hooks.close(true); } refresh();
          }).catch(fail);
          return;
        }
        var body = action ? {} : { share: Array.prototype.map.call(shareDlg.querySelectorAll("[data-share-cb]:checked"), function (c) { return c.value; }), roles: shareRoles() };
        send(action || url("/share"), body).then(function (r) {
          toast(r.message); shareDlg.close();
          if (hooks.reload) { hooks.reload(); }
          refresh();
        }).catch(fail);
      });
    }

    /* --- Remind me (1.2.0): presets, a day and time with a repeat, remove; this person's only --- */
    el.querySelectorAll("[data-remind-form]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var data = {};
        new FormData(form).forEach(function (v, k) { if (k !== "_csrf") { data[k] = v; } });
        if (e.submitter && e.submitter.name) { data[e.submitter.name] = e.submitter.value; }
        var pop = el.querySelector("[data-remind-pop]");
        send(url("/reminder"), data).then(function (r) {
          try { pop.hidePopover(); } catch (err) {}
          toast(r.message);
          if (hooks.reload) { hooks.reload(); }
          refresh();
        }).catch(function (err) {
          if (err && err.status === 400) { toast(t("error"), { error: true }); return; }
          fail(err);
        });
      });
    });

    /* --- Pictures (1.2.0): the picker, paste and drop send each image as it is; the server checks it --- */
    var imagesBox = el.querySelector("[data-images]");
    function upload(files) {
      var list = Array.prototype.filter.call(files || [], function (f) { return f && /^image\//.test(f.type || "image/"); });
      if (!list.length || draft || el.getAttribute("data-locked")) { return; }
      var h = headers(false);
      var jobs = list.map(function (f) {
        return fetch(url("/images"), { method: "POST", credentials: "same-origin", headers: h, body: f }).then(answer);
      });
      Promise.all(jobs.map(function (j) { return j.then(function () { return true; }, function (err) { return err; }); })).then(function (res) {
        var bad = res.filter(function (x) { return x !== true; });
        if (bad.length) { toast(bad[0].status === 413 ? t("image-big") : t("image-bad"), { error: true }); }
        if (res.length > bad.length) { toast(t("image-added")); }
        if (hooks.reload) { hooks.reload(); }
        refresh();
      });
    }
    var picker = el.querySelector("[data-image-input]");
    if (picker) { picker.addEventListener("change", function () { upload(picker.files); picker.value = ""; }); }
    if (imagesBox || picker) {
      el.addEventListener("paste", function (e) {
        var files = Array.prototype.map.call((e.clipboardData && e.clipboardData.items) || [], function (it) {
          return it.kind === "file" ? it.getAsFile() : null;
        }).filter(function (f) { return f && /^image\//.test(f.type); });
        if (files.length) { e.preventDefault(); upload(files); }
      });
      el.addEventListener("dragover", function (e) {
        if (e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0) { e.preventDefault(); el.classList.add("is-dropping"); }
      });
      el.addEventListener("dragleave", function (e) { if (!el.contains(e.relatedTarget)) { el.classList.remove("is-dropping"); } });
      el.addEventListener("drop", function (e) {
        if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) { return; }
        e.preventDefault(); el.classList.remove("is-dropping"); upload(e.dataTransfer.files);
      });
    }
    el.querySelectorAll("[data-image-delete]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        send(form.action, {}).then(function (r) { toast(r.message); if (hooks.reload) { hooks.reload(); } refresh(); }).catch(fail);
      });
    });

    /* --- More: checkboxes on/off, list tools, Turn into tasks, copy, delete, discard --- */
    var moreMenu = el.querySelector("[data-more-menu]");
    if (moreMenu) {
      moreMenu.addEventListener("click", function (e) {
        var b = e.target.closest("button");
        if (!b) { return; }
        try { moreMenu.hidePopover(); } catch (err) {}
        if (b.hasAttribute("data-ed-kind")) {
          var kind = b.getAttribute("data-ed-kind");
          if (draft) { if (hooks.kind) { hooks.kind(kind); } return; }
          api.flush().then(function () { return send(url("/kind"), { kind: kind }); }).then(function () { if (hooks.reload) { hooks.reload(); } refresh(); }).catch(fail);
        } else if (b.hasAttribute("data-ed-bulk")) {
          api.flush().then(function () { return send(url("/items/bulk"), { op: b.getAttribute("data-ed-bulk") }); })
            .then(function (r) { toast(r.message); reloadItems(); refresh(); }).catch(fail);
        } else if (b.hasAttribute("data-ed-tasks")) {
          api.flush().then(function () { openTasks(id); });
        } else if (b.hasAttribute("data-ed-suggest")) {
          api.flush().then(function () { suggestTitle(el, url("/suggest-title")); });
        } else if (b.hasAttribute("data-ed-copy")) {
          api.flush().then(function () { return send(url("/copy"), {}); }).then(function (r) { toast(r.message); refresh(); }).catch(fail);
        } else if (b.hasAttribute("data-ed-trash")) {
          api.flush().then(function () {
            if (hooks.close) { hooks.close(true); }
            trashNote(id, el.getAttribute("data-owner"));
          });
        } else if (b.hasAttribute("data-ed-discard")) {
          if (hooks.discard) { hooks.discard(); }
        }
      });
    }
    el.querySelectorAll("form[data-ed-action]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var go = function () {
          send(form.action, {}).then(function (r) { toast(r.message); if (hooks.close) { hooks.close(true); } refresh(); }).catch(fail);
        };
        if (form.hasAttribute("data-ask")) { ask(form.getAttribute("data-ask")).then(function (ok) { if (ok) { go(); } }); } else { go(); }
      });
    });
    el.querySelector("[data-ed-form]").addEventListener("submit", function (e) { e.preventDefault(); flush(); });
    var closeBtn = el.querySelector("[data-close-editor]");
    if (closeBtn) { closeBtn.addEventListener("click", function () { if (hooks.close) { hooks.close(); } }); }

    /* --- The list: one row per item; Enter, Backspace, Tab, arrows; drag by the grip; ticked ones fold away --- */
    var items = el.querySelector("[data-items]");
    function rows(sel) { return Array.prototype.slice.call(el.querySelectorAll(sel || ".nt-item")); }
    function openRows() { return rows("[data-open-items] > .nt-item"); }
    function newRow(text, checked, sub) {
      var tpl = doc.getElementById("nt-item-tpl");
      var row = tpl.content.firstElementChild.cloneNode(true);
      var iid = uuid();
      row.setAttribute("data-item", iid);
      row.querySelector(".nt-item-text").value = text || "";
      row.querySelector(".nt-check-form").action = url("/items/" + iid);
      if (checked) { row.classList.add("is-checked"); row.querySelector(".nt-check").setAttribute("aria-checked", "true"); }
      if (sub) { row.classList.add("is-sub"); }
      return row;
    }
    function itemSave(row) {
      if (draft) { return; }
      var iid = row.getAttribute("data-item");
      if (itemTimers[iid]) { clearTimeout(itemTimers[iid].timer); }
      var run = function () {
        delete itemTimers[iid];
        var text = row.querySelector(".nt-item-text").value;
        serial(function () { return send(url("/items/" + iid), { text: text }).then(function () { setStatus(t("saved")); }).catch(fail); });
      };
      itemTimers[iid] = { run: run, timer: setTimeout(run, 400) };
      setStatus(t("saving"));
    }
    function parentFor(row) {
      var prev = row.previousElementSibling;
      while (prev && prev.classList.contains("is-sub")) { prev = prev.previousElementSibling; }
      return prev;
    }
    function reloadItems(focusId) {
      if (draft) { return Promise.resolve(); }
      return fetch(url("/items"), { credentials: "same-origin" }).then(function (r) { if (!r.ok) { throw r; } return r.text(); }).then(function (html) {
        var fresh = doc.createElement("div"); fresh.innerHTML = html;
        var next = fresh.querySelector("[data-items]");
        items.replaceWith(next); items = next;
        bindItems();
        if (focusId) { var f = items.querySelector('[data-item="' + focusId + '"] .nt-item-text'); if (f) { f.focus(); } }
        var count = rows(".nt-item.is-checked").length + rows("[data-ticked-items] .nt-item").length;
        moreMenu && moreMenu.querySelectorAll('[data-ed-bulk="untick_all"], [data-ed-bulk="delete_ticked"]').forEach(function (b) { b.hidden = !items.querySelector("[data-ticked-items] .nt-item"); });
        return count;
      }).catch(fail);
    }
    function tickedCount() {
      var ticked = el.querySelector("[data-ticked]");
      if (!ticked) { return; }
      var n = rows("[data-ticked-items] > .nt-item").length;
      ticked.hidden = !n;
      ticked.querySelector("[data-ticked-count]").textContent = count("ticked-n", n);
    }
    function caretAtStart(ta) { return ta.selectionStart === 0 && ta.selectionEnd === 0; }
    function caretAtEnd(ta) { return ta.selectionStart === ta.value.length; }
    function focusEnd(ta) { if (!ta) { return; } ta.focus(); var n = ta.value.length; ta.setSelectionRange(n, n); }
    function bindItems() {
      if (!items || items._bound) { return; }
      items._bound = true;
      items.addEventListener("input", function (e) {
        if (e.target.classList.contains("nt-item-text")) { itemSave(e.target.closest(".nt-item")); return; }
        if (e.target.hasAttribute("data-add-item")) {
          var add = e.target, text = add.value;
          if (!text) { return; }
          add.value = "";
          var row = newRow(text, false, false);
          items.querySelector("[data-open-items]").appendChild(row);
          var ta = row.querySelector(".nt-item-text"); focusEnd(ta);
          if (!draft) {
            var iid = row.getAttribute("data-item");
            serial(function () { return send(url("/items"), { id: iid, text: text }).catch(fail); });
          }
        }
      });
      items.addEventListener("keydown", function (e) {
        var ta = e.target.closest(".nt-item-text");
        if (e.target.hasAttribute && e.target.hasAttribute("data-add-item") && e.key === "Enter") { e.preventDefault(); return; }
        if (!ta) { return; }
        var row = ta.closest(".nt-item"), iid = row.getAttribute("data-item");
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          var before = ta.value.slice(0, ta.selectionStart), after = ta.value.slice(ta.selectionEnd);
          ta.value = before;
          var sub = row.classList.contains("is-sub");
          var nrow = newRow(after, false, sub);
          row.after(nrow);
          var nta = nrow.querySelector(".nt-item-text"); nta.focus(); nta.setSelectionRange(0, 0);
          if (!draft) {
            if (itemTimers[iid]) { clearTimeout(itemTimers[iid].timer); delete itemTimers[iid]; }
            var parent = sub ? parentFor(row) : null;
            serial(function () { return send(url("/items/" + iid), { text: before }); });
            serial(function () {
              return send(url("/items"), { id: nrow.getAttribute("data-item"), text: after, after: iid, parent_id: parent ? parent.getAttribute("data-item") : "" }).catch(fail);
            });
          }
        } else if (e.key === "Backspace" && ta.value === "") {
          e.preventDefault();
          var prev = row.previousElementSibling;
          row.remove();
          focusEnd(prev ? prev.querySelector(".nt-item-text") : items.querySelector("[data-add-item]"));
          if (!draft) { serial(function () { return send(url("/items/" + iid + "/delete"), {}).catch(fail); }); }
          tickedCount();
        } else if (e.key === "Tab") {
          if (row.closest("[data-ticked-items]")) { return; }
          e.preventDefault();
          var indent = !e.shiftKey;
          if (indent && (row.classList.contains("is-sub") || !parentFor(row))) { return; }
          if (!indent && !row.classList.contains("is-sub")) { return; }
          if (indent && row.nextElementSibling && row.nextElementSibling.classList.contains("is-sub")) { return; }   /* one level only */
          row.classList.toggle("is-sub", indent);
          if (!draft) {
            api.flush();
            serial(function () {
              return send(url("/items/" + iid), { indent: indent ? 1 : 0 }).then(function () { if (!indent) { return reloadItems(iid); } }).catch(fail);
            });
          }
        } else if (e.key === "ArrowUp" && caretAtStart(ta)) {
          var p = row.previousElementSibling; if (p) { e.preventDefault(); focusEnd(p.querySelector(".nt-item-text")); }
        } else if (e.key === "ArrowDown" && caretAtEnd(ta)) {
          var n = row.nextElementSibling;
          e.preventDefault();
          if (n) { n.querySelector(".nt-item-text").focus(); } else { var add = items.querySelector("[data-add-item]"); if (add) { add.focus(); } }
        }
      });
      items.addEventListener("focusout", function (e) {
        var ta = e.target.closest && e.target.closest(".nt-item-text");
        if (ta) { var iid = ta.closest(".nt-item").getAttribute("data-item"); if (itemTimers[iid]) { clearTimeout(itemTimers[iid].timer); itemTimers[iid].run(); } }
      });
      items.addEventListener("submit", function (e) {
        e.preventDefault();
        var form = e.target;
        if (!form.classList.contains("nt-check-form")) { return; }
        var row = form.closest(".nt-item"), btn = form.querySelector(".nt-check");
        var on = btn.getAttribute("aria-checked") !== "true";
        btn.setAttribute("aria-checked", on ? "true" : "false");
        row.classList.toggle("is-checked", on);
        if (draft) {
          var dest = on ? items.querySelector("[data-ticked-items]") : items.querySelector("[data-open-items]");
          row.classList.remove("is-sub");
          dest.appendChild(row);
          tickedCount();
          return;
        }
        var iid = row.getAttribute("data-item");
        api.flush();
        serial(function () { return send(url("/items/" + iid), { checked: on ? 1 : 0 }).then(function () { return reloadItems(); }).catch(fail); });
      });
      items.addEventListener("click", function (e) {
        var x = e.target.closest("[data-remove-item]");
        if (!x) { return; }
        var row = x.closest(".nt-item"), iid = row.getAttribute("data-item");
        if (itemTimers[iid]) { clearTimeout(itemTimers[iid].timer); delete itemTimers[iid]; }
        row.remove();
        tickedCount();
        if (!draft) { serial(function () { return send(url("/items/" + iid + "/delete"), {}).then(function () { if (!row.classList.contains("is-sub")) { return reloadItems(); } }).catch(fail); }); }
      });
      var ticked = items.querySelector("[data-ticked]");
      if (ticked) {
        ticked.addEventListener("toggle", function () {
          if (!draft) { send(url(""), { ticked_open: ticked.open ? 1 : 0 }).catch(function () {}); }
        });
      }
      /* Drag by the grip: a top-level item takes its sub-items along. */
      var dragRow = null;
      items.addEventListener("mousedown", function (e) {
        var g = e.target.closest(".nt-grip");
        if (g) { g.closest(".nt-item").setAttribute("draggable", "true"); }
      });
      items.addEventListener("dragstart", function (e) {
        var row = e.target.closest && e.target.closest(".nt-item[draggable]");
        if (!row) { return; }
        e.stopPropagation();
        dragRow = row; row.classList.add("is-dragging");
        e.dataTransfer.effectAllowed = "move";
        try { e.dataTransfer.setData("text/plain", row.getAttribute("data-item")); } catch (err) {}
      });
      items.addEventListener("dragover", function (e) {
        if (!dragRow) { return; }
        var row = e.target.closest(".nt-item");
        if (!row || row === dragRow || row.parentNode !== dragRow.parentNode) { return; }
        e.preventDefault(); e.stopPropagation();
        var r = row.getBoundingClientRect();
        items.querySelectorAll(".is-drop-before, .is-drop-after").forEach(function (x) { x.classList.remove("is-drop-before", "is-drop-after"); });
        row.classList.add(e.clientY > r.top + r.height / 2 ? "is-drop-after" : "is-drop-before");
      });
      items.addEventListener("drop", function (e) {
        if (!dragRow) { return; }
        var target = items.querySelector(".is-drop-before, .is-drop-after");
        e.preventDefault(); e.stopPropagation();
        if (!target) { return; }
        var group = [dragRow];
        if (!dragRow.classList.contains("is-sub")) {
          var nx = dragRow.nextElementSibling;
          while (nx && nx.classList.contains("is-sub")) { group.push(nx); nx = nx.nextElementSibling; }
        }
        if (group.indexOf(target) >= 0) { return; }
        var after = target.classList.contains("is-drop-after");
        if (after && !target.classList.contains("is-sub") && !dragRow.classList.contains("is-sub")) {
          var last = target; while (last.nextElementSibling && last.nextElementSibling.classList.contains("is-sub")) { last = last.nextElementSibling; }
          target = last;
        }
        group.forEach(function (g) { if (after) { target.after(g); target = g; } else { target.before(g); } });
        var list = dragRow.parentNode;
        if (list.firstElementChild && list.firstElementChild.classList.contains("is-sub")) { list.firstElementChild.classList.remove("is-sub"); }
        if (!draft) {
          var order = rows("[data-open-items] > .nt-item").concat(rows("[data-ticked-items] > .nt-item")).map(function (r) {
            return [r.getAttribute("data-item"), r.classList.contains("is-sub")];
          });
          api.flush();
          serial(function () { return send(url("/items/order"), { order: order }).catch(fail); });
        }
      });
      items.addEventListener("dragend", function () {
        if (dragRow) { dragRow.classList.remove("is-dragging"); dragRow.removeAttribute("draggable"); dragRow = null; }
        items.querySelectorAll(".is-drop-before, .is-drop-after").forEach(function (x) { x.classList.remove("is-drop-before", "is-drop-after"); });
      });
    }
    bindItems();

    /* --- What a draft holds, to create the note when the composer closes --- */
    api.collect = function () {
      var data = { id: uuid(), kind: el.getAttribute("data-kind"), title: titleEl ? titleEl.value.trim() : "", color: el.getAttribute("data-color"),
        pinned: !!el.getAttribute("data-pinned"), labels: (el.getAttribute("data-labels") || "").split(",").filter(Boolean),
        share: (el.getAttribute("data-members") || "").split(",").filter(Boolean) };
      try { data.roles = JSON.parse(el.getAttribute("data-roles") || "{}"); } catch (err) { data.roles = {}; }
      if (bodyEl) { data.body = bodyEl.innerHTML; data.text_empty = !bodyEl.textContent.trim(); }
      data.items = rows().map(function (r) {
        return { id: r.getAttribute("data-item"), text: r.querySelector(".nt-item-text").value, checked: r.classList.contains("is-checked"),
          indent: r.classList.contains("is-sub") };
      }).filter(function (i) { return i.text.trim(); });
      data.empty = !data.title && (data.kind === "list" ? !data.items.length : data.text_empty);
      return data;
    };
    api.openPopover = function (name) {
      var pop = el.querySelector("#nt-pop-" + name + "-" + (id || "draft"));
      var opener = el.querySelector('[popovertarget="nt-pop-' + name + "-" + (id || "draft") + '"]');
      if (pop) { pop._opener = opener; try { pop.showPopover(); } catch (err) {} }
    };
    api.focusStart = function () {
      var target = el.getAttribute("data-kind") === "list" ? el.querySelector("[data-add-item]") : bodyEl;
      if (target) { target.focus(); }
    };
    return api;
  }

  function filterLabels(pop) {
    var find = pop.querySelector("[data-labels-find]");
    var q = find.value.replace(/^#/, "").trim().toLowerCase();
    var exact = false;
    pop.querySelectorAll(".nt-label-row").forEach(function (row) {
      var name = row.getAttribute("data-name");
      row.hidden = q && name.indexOf(q) < 0;
      if (name === q) { exact = true; }
    });
    var make = pop.querySelector("[data-labels-make]");
    make.hidden = !q || exact;
    make.querySelector("[data-labels-make-text]").textContent = fill(t("make"), { name: find.value.replace(/^#/, "").trim().slice(0, 40) });
  }

  /* ---- The note dialog: /n/<id> in the address; the editor saves as you type ---- */
  var current = null, closing = false;
  function noteHooks() {
    return {
      close: function (skipFlush) { closeNote(skipFlush); },
      reload: function () { if (current) { var nid = current.el.getAttribute("data-id"); loadNote(nid); } },
      gone: function () { closeNote(true); refresh(); },
    };
  }
  function loadNote(nid, then) {
    var body = noteDlg.querySelector("[data-note-body]");
    return fetch(base + "/n/" + encodeURIComponent(nid) + "?panel=1", { credentials: "same-origin" }).then(function (r) {
      if (r.status === 404) { var err = new Error("gone"); err.status = 404; throw err; }
      if (!r.ok) { throw r; }
      return r.text();
    }).then(function (html) {
      body.innerHTML = html;
      current = Editor(body.querySelector("[data-editor]"), noteHooks());
      if (then) { then(current); }
    });
  }
  function openNote(nid, then) {
    if (!noteDlg) { location.href = base + "/n/" + nid; return; }
    var body = noteDlg.querySelector("[data-note-body]");
    body.innerHTML = '<div class="nt-loading"></div>';
    if (!noteDlg.open) { noteDlg.showModal(); }
    if (!/\/n\//.test(location.pathname)) { history.pushState({ note: nid }, "", base + "/n/" + nid); }
    loadNote(nid, then).catch(function (err) {
      noteDlg.close();
      if (err && err.status === 404) { toast(t("gone"), { error: true }); refresh(); } else { failed(); }
    });
  }
  function closeNote(skipFlush) {
    if (closing) { return; }
    var done = function () { if (noteDlg.open) { noteDlg.close(); } };
    if (current && !skipFlush) { current.flush().then(done, done); } else { done(); }
  }
  if (noteDlg) {
    noteDlg.addEventListener("cancel", function (e) {
      if (noteDlg.querySelector("[popover]:popover-open")) { return; }
      e.preventDefault(); closeNote();
    });
    noteDlg.addEventListener("close", function () {
      closing = true;
      var ed = current; current = null;
      var after = function () {
        noteDlg.querySelector("[data-note-body]").innerHTML = "";
        closing = false;
        refresh();
      };
      if (ed) { ed.flush().then(after, after); } else { after(); }
      if (/\/n\//.test(location.pathname)) {
        if (history.state && history.state.note && history.length > 1 && history.state.pushed) { history.back(); }
        else { history.replaceState(null, "", listUrl); }
      }
    });
    if (noteDlg.hasAttribute("data-open-on-load")) {
      /* Not close(): its "close" event comes after showModal() below and would empty the editor just opened. */
      noteDlg.removeAttribute("open");
      var ed0 = noteDlg.querySelector("[data-editor]");
      if (ed0) {
        noteDlg.showModal();
        current = Editor(ed0, noteHooks());
      }
    }
  }
  window.addEventListener("popstate", function () {
    var m = location.pathname.match(/\/n\/([0-9a-fA-F-]+)$/);
    if (m && !noteDlg.open) { openNote(m[1]); }
    else if (!m && noteDlg.open) { closeNote(); }
  });
  window.addEventListener("pagehide", function () {
    if (current) { current.flush(true); }
  });
  /* pushState entries made by openNote come back with history.back() when the dialog closes. */
  var push = history.pushState.bind(history);
  history.pushState = function (state, title, u) { push(Object.assign({ pushed: true }, state || {}), title, u); };

  /* ---- Turn into tasks (through the Tasks app's public action) ---- */
  function openTasks(nid) {
    if (!tasksDlg) { return; }
    var body = tasksDlg.querySelector("[data-tasks-body]");
    fetch(base + "/n/" + nid + "/to-tasks", { credentials: "same-origin" }).then(function (r) { if (!r.ok) { throw r; } return r.text(); }).then(function (html) {
      body.innerHTML = html;
      tasksDlg.showModal();
      var form = body.querySelector("[data-tasks-form]");
      var count = function () {
        var n = form.querySelectorAll("[data-task-line]:checked").length, btn = form.querySelector("[data-tasks-submit]");
        if (btn) { btn.textContent = count("add-tasks", n); btn.disabled = !n; }
      };
      form.addEventListener("change", count);
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        send(form.action, new FormData(form)).then(function (r) {
          tasksDlg.close();
          toast(r.message, { action: { label: t("undo"), run: function () {
            send(base + "/tasks-undo", { ids: r.ids }).then(function (u) { toast(u.message); }).catch(failed);
          } } });
        }).catch(failed);
      });
    }).catch(failed);
  }

  /* ---- Edit labels (rename, colour, delete: the core's tags, everywhere) ---- */
  if (labelsDlg) {
    labelsDlg.addEventListener("submit", function (e) {
      var form = e.target;
      e.preventDefault();
      if (form.hasAttribute("data-rename")) { form.querySelector("input[name=name]").blur(); return; }
      if (form.hasAttribute("data-tag-confirm")) {
        send(form.action, {}).then(function (r) { toast(r.message); form.closest(".nt-lrow").remove(); refresh(); }).catch(failed);
      }
    });
    labelsDlg.addEventListener("change", function (e) {
      var input = e.target.closest(".nt-lrow-name");
      if (!input) { return; }
      var name = input.value.trim(), orig = input.getAttribute("data-orig");
      if (!name || name === orig) { input.value = orig; return; }
      send(input.form.action, { name: name }).then(function (r) { input.setAttribute("data-orig", r.name); input.value = r.name; refresh(); })
        .catch(function (err) { input.value = orig; toast((err && err.body && err.body.message) || t("error"), { error: true }); });
    });
    labelsDlg.addEventListener("keydown", function (e) {
      var input = e.target.closest(".nt-lrow-name");
      if (input && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); input.value = input.getAttribute("data-orig"); input.blur(); }
    });
    labelsDlg.addEventListener("click", function (e) {
      var row = e.target.closest(".nt-lrow");
      if (!row) { return; }
      if (e.target.closest("[data-tag-colors]")) { var p = row.querySelector("[data-tag-palette]"); p.hidden = !p.hidden; return; }
      var sw = e.target.closest("[data-tag-color]");
      if (sw) {
        var tone = sw.getAttribute("data-tag-color");
        send(base + "/labels/" + row.getAttribute("data-tag"), { color: tone }).then(function (r) {
          var dot = row.querySelector("[data-tag-colors]");
          dot.className = dot.className.replace(/o-tagc-\d/, "o-tagc-" + r.tone);
          row.querySelectorAll("[data-tag-color]").forEach(function (b) { b.classList.toggle("is-current", b === sw); });
          row.querySelector("[data-tag-palette]").hidden = true;
          refresh();
        }).catch(failed);
        return;
      }
      if (e.target.closest("[data-tag-delete]")) { row.querySelector("[data-tag-confirm]").hidden = false; return; }
      if (e.target.closest("[data-tag-keep]")) { row.querySelector("[data-tag-confirm]").hidden = true; }
    });
  }

  /* ---- The composer: "Take a note…" grows into a draft; closing it creates the note (an empty one vanishes) ---- */
  var composer = doc.querySelector("[data-composer]");
  var compEd = composer && composer.querySelector("[data-composer-ed]");
  var draftEd = null, finishing = false;
  function compose(kind, keep) {
    if (!composer) { location.href = base + "/?new=" + (kind === "list" ? "list" : "note"); return; }
    composer.hidden = false;
    var tpl = doc.getElementById(kind === "list" ? "nt-draft-list" : "nt-draft-text");
    compEd.innerHTML = "";
    compEd.appendChild(tpl.content.cloneNode(true));
    compEd.hidden = false;
    composer.classList.add("is-open");
    var el = compEd.querySelector("[data-editor]");
    var label = composer.getAttribute("data-label");
    if (label) { var cb = el.querySelector('[data-label-cb][value="' + label + '"]'); if (cb) { cb.checked = true; el.setAttribute("data-labels", label); } }
    draftEd = Editor(el, {
      close: function () { finishDraft(); },
      discard: function () { resetComposer(); },
      kind: function (k) { switchDraftKind(k); },
    });
    if (keep) { keep(draftEd); }
    if (label && el.querySelector("[data-label-cb]:checked")) { el.querySelector("[data-label-cb]:checked").dispatchEvent(new Event("change", { bubbles: true })); }
    draftEd.focusStart();
  }
  function switchDraftKind(kind) {
    var data = draftEd.collect();
    var lines = kind === "list" ? (draftEd.el.querySelector("[data-body]") ? draftEd.el.querySelector("[data-body]").innerText.split("\n").filter(function (l) { return l.trim(); }) : [])
      : data.items.map(function (i) { return (i.indent ? "  " : "") + i.text; });
    compose(kind, function (ed) {
      var el = ed.el;
      if (el.querySelector("[data-title]")) { el.querySelector("[data-title]").value = data.title; }
      el.className = el.className.replace(/\bnt-c-[a-z]+\b/, "nt-c-" + data.color); el.setAttribute("data-color", data.color);
      el.setAttribute("data-labels", data.labels.join(",")); el.setAttribute("data-members", data.share.join(","));
      data.labels.forEach(function (lid) { var cb = el.querySelector('[data-label-cb][value="' + lid + '"]'); if (cb) { cb.checked = true; } });
      if (data.pinned) { el.querySelector("[data-ed-pin]").click(); }
      if (kind === "list") {
        var list = el.querySelector("[data-open-items]");
        lines.forEach(function (line) {
          var row = doc.getElementById("nt-item-tpl").content.firstElementChild.cloneNode(true);
          row.setAttribute("data-item", uuid()); row.querySelector(".nt-item-text").value = line.trim();
          list.appendChild(row);
        });
      } else {
        var body = el.querySelector("[data-body]");
        lines.forEach(function (line) { var p = doc.createElement("p"); p.textContent = line; body.appendChild(p); });
      }
    });
  }
  function resetComposer() {
    if (!composer) { return; }
    draftEd = null;
    compEd.innerHTML = ""; compEd.hidden = true;
    composer.classList.remove("is-open");
  }
  function finishDraft() {
    if (!draftEd || finishing) { return Promise.resolve(); }
    var data = draftEd.collect();
    if (data.empty) { resetComposer(); return Promise.resolve(); }
    finishing = true;
    delete data.empty; delete data.text_empty;
    if (data.kind === "list") { delete data.body; }
    return send(base + "/notes", data).then(function () {
      resetComposer(); refresh();
    }).catch(failed).then(function () { finishing = false; });
  }
  doc.addEventListener("click", function (e) {
    var c = e.target.closest("[data-compose]");
    if (c) { e.preventDefault(); compose(c.getAttribute("data-compose")); return; }
    var primary = e.target.closest(".o-appbar-primary");
    if (primary && composer) { e.preventDefault(); compose("text"); return; }
    var menuNew = e.target.closest('#o-app-menu a[href$="?new=list"]');
    if (menuNew && composer) { e.preventDefault(); try { doc.getElementById("o-app-menu").hidePopover(); } catch (err) {} compose("list"); }
  });
  /* A click outside the draft (and outside its menus and dialogs) closes it. */
  doc.addEventListener("mousedown", function (e) {
    if (!draftEd || !composer.classList.contains("is-open")) { return; }
    if (composer.contains(e.target) || e.target.closest("[popover], dialog, .o-toasts")) { return; }
    finishDraft();
  });
  if (composer) {
    composer.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && draftEd && !composer.querySelector("[popover]:popover-open") && !composer.querySelector("dialog[open]")) {
        e.preventDefault(); finishDraft();
      }
    });
  }
  var wanted = new URLSearchParams(location.search).get("new");
  if (wanted && composer) {
    history.replaceState(null, "", location.pathname);
    listUrl = location.pathname;
    compose(wanted === "list" ? "list" : "text");
  }
}());
  /* "Suggest a title" (decision 19): ask the model, show the proposal, apply it only with "Use this" (Undo after). */
  function suggestTitle(editor, endpoint) {
    var dlg = doc.getElementById("nt-title-dlg");
    if (!dlg) { return; }
    var out = dlg.querySelector("[data-proposal]"), err = dlg.querySelector("[data-proposal-error]");
    var use = dlg.querySelector("[data-proposal-use]"), retry = dlg.querySelector("[data-proposal-retry]");
    var proposal = "";
    var load = function () {
      out.textContent = dlg.getAttribute("data-working"); err.hidden = true; use.disabled = true; retry.disabled = true;
      send(endpoint, {}).then(function (r) { proposal = r.title || ""; out.textContent = proposal; use.disabled = !proposal; retry.disabled = false; })
        .catch(function (e) { out.textContent = ""; err.hidden = false; err.textContent = (e.body && e.body.error) || t("error"); retry.disabled = false; });
    };
    retry.onclick = load;
    use.onclick = function () {
      var field = editor.querySelector("[data-title]");
      if (!field || !proposal) { return; }
      var before = field.value;
      field.value = proposal;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      dlg.close();
      toast(dlg.getAttribute("data-applied"), { action: { label: dlg.getAttribute("data-undo"), run: function () {
        field.value = before; field.dispatchEvent(new Event("input", { bubbles: true }));
      } } });
    };
    dlg.showModal();
    load();
  }

