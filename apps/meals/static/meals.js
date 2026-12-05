/* Meals — page script (no inline script: strict CSP). Every page also works without it (links and form posts).
   With it: forms marked data-fetch answer in place (a toast, with "Undo" when the change can be taken back), the
   servings stepper rescales the ingredients without reloading, the recipe is shared with the phone's share sheet or
   copied, the print page opens the print window, the cooking mode shows one step at a time and keeps the screen on
   (Screen Wake Lock), the week's menu takes recipes dragged onto a day, and the shopping list ticks in place. */
(function () {
  "use strict";
  var root = document.getElementById("ml-root");
  if (!root || !window.oustal) { return; }
  var api = window.oustal;
  var base = root.getAttribute("data-base");
  function t(name) { return root.getAttribute("data-t-" + name) || ""; }

  function send(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin", body: body,
      headers: { "X-CSRF-Token": api.csrf, "X-Requested-With": "fetch", "Accept": "application/json" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (data) { data._status = r.status; return data; }); });
  }

  function undoToast(message, undoUrl, after) {
    api.toast(message || "", undoUrl ? { action: { label: t("undo"), run: function () {
      send(undoUrl, new FormData()).then(function (d) {
        if (d.redirect) { location.href = d.redirect; } else { location.reload(); }
      });
    } } } : {});
    if (after) { after(); }
  }

  /* ---- Forms answering in place: {message, undo, redirect, reload, link} ---- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("form[data-fetch]")) { return; }
    e.preventDefault();
    var btn = form.querySelector("[type=submit]");
    var busy = btn && btn.getAttribute("data-busy-label");
    var label = btn ? btn.innerHTML : "";
    if (btn) { btn.disabled = true; if (busy) { btn.textContent = busy; } }
    var dlg = form.closest("dialog");
    send(form.action, new FormData(form)).then(function (d) {
      if (btn) { btn.disabled = false; if (busy) { btn.innerHTML = label; } }
      if (d._status >= 400 || d.ok === false) {
        if (d.redirect) { location.href = d.redirect; return; }
        api.toast(d.message || t("error"), { error: true });
        return;
      }
      if (dlg && dlg.open) { dlg.close(); }
      var pop = form.closest("[popover]");
      if (pop && pop.hidePopover) { try { pop.hidePopover(); } catch (err) { /* already closed */ } }
      if (form.hasAttribute("data-fav-form")) { toggleFav(form, d.fav); }
      if (d.redirect) {
        if (d.undo || d.message) {
          try { sessionStorage.setItem("ml-toast", JSON.stringify({ message: d.message, undo: d.undo || "" })); } catch (err) { /* no storage */ }
        }
        location.href = d.redirect;
        return;
      }
      if (d.reload) {
        try { sessionStorage.setItem("ml-toast", JSON.stringify({ message: d.message, undo: d.undo || "" })); } catch (err) { /* no storage */ }
        location.reload();
        return;
      }
      if (d.link) { api.toast(d.message || "", { link: d.link, linkLabel: t("open") }); return; }
      undoToast(d.message, d.undo);
    }).catch(function () {
      if (btn) { btn.disabled = false; if (busy) { btn.innerHTML = label; } }
      api.toast(t("error"), { error: true });
    });
  });

  /* A toast carried over a reload or a redirect (so "Undo" stays at hand after the page changed). */
  try {
    var kept = sessionStorage.getItem("ml-toast");
    if (kept) {
      sessionStorage.removeItem("ml-toast");
      var k = JSON.parse(kept);
      if (k.message || k.undo) { undoToast(k.message, k.undo); }
    }
  } catch (err) { /* no storage */ }

  function toggleFav(form, on) {
    var btn = form.querySelector(".ml-favbtn");
    var input = form.querySelector("input[name=on]");
    if (btn) { btn.classList.toggle("is-on", !!on); btn.setAttribute("aria-pressed", on ? "true" : "false"); }
    if (input) { input.value = on ? "0" : "1"; }
  }

  /* A select marked data-autosubmit (aisle of an item) is submitted by the core's script. */

  /* ---- Servings: rescale in place ---- */
  var recipe = document.querySelector("[data-recipe]");
  document.addEventListener("click", function (e) {
    var a = e.target.closest("[data-servings-to]");
    if (!a || !recipe) { return; }
    e.preventDefault();
    var n = a.getAttribute("data-servings-to");
    var id = recipe.getAttribute("data-recipe");
    fetch(base + "/r/" + id + "/ingredients?s=" + n, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { if (!r.ok) { throw r; } return r.text(); })
      .then(function (html) {
        var box = document.getElementById("ml-ings");
        var tmp = document.createElement("div");
        tmp.innerHTML = html;
        var fresh = tmp.querySelector("#ml-ings");
        if (box && fresh) { box.replaceWith(fresh); }
        history.replaceState({}, "", location.pathname + "?s=" + n);
        document.querySelectorAll("[data-servings-input]").forEach(function (i) { i.value = n; });
        document.querySelectorAll("[data-keep-servings]").forEach(function (link) {
          link.href = link.href.replace(/([?&])s=\d+/, "$1s=" + n);
        });
      })
      .catch(function () { location.href = a.href; });
  });

  /* ---- Share: the phone's share sheet with the recipe text, else copy it ---- */
  function recipeText() {
    var url = recipe.getAttribute("data-text-url") + location.search;
    return fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "fetch", "Accept": "application/json" } })
      .then(function (r) { return r.json(); });
  }
  function copy(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { api.toast(t("copied")); }, function () { fallbackCopy(text); });
    }
    fallbackCopy(text);
    return Promise.resolve();
  }
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.className = "ml-offscreen";
    document.body.appendChild(ta); ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    ta.remove();
    api.toast(ok ? t("copied") : t("copy-failed"), { error: !ok });
  }
  document.addEventListener("click", function (e) {
    var share = e.target.closest("[data-share]");
    var copyBtn = e.target.closest("[data-copy-text]");
    if ((!share && !copyBtn) || !recipe) { return; }
    e.preventDefault();
    recipeText().then(function (d) {
      if (share && navigator.share) {
        navigator.share({ title: d.title, text: d.text }).catch(function (err) {
          if (!err || err.name !== "AbortError") { copy(d.text); }
        });
      } else {
        copy(d.text);
      }
    });
  });

  /* ---- Print / PDF: the print window of the browser ("Save as PDF") ---- */
  document.addEventListener("click", function (e) {
    var p = e.target.closest("[data-print]");
    if (!p) { return; }
    e.preventDefault();
    window.print();
  });
  var printNow = document.querySelector("[data-print-now]");
  if (printNow) {
    window.addEventListener("load", function () { setTimeout(function () { window.print(); }, 250); });
  }

  /* ---- Cooking mode: one step at a time, keyboard arrows, the screen kept on ---- */
  var cook = document.querySelector("[data-cook]");
  if (cook) {
    cook.classList.add("is-js");
    var steps = Array.prototype.slice.call(cook.querySelectorAll("[data-step]"));
    var dots = Array.prototype.slice.call(cook.querySelectorAll("[data-dot]"));
    var prev = cook.querySelector("[data-cook-prev]");
    var next = cook.querySelector("[data-cook-next]");
    var done = cook.querySelector("[data-cook-done]");
    var at = 0;
    var m = /^#step-(\d+)$/.exec(location.hash);
    if (m) { at = Math.max(0, Math.min(steps.length - 1, parseInt(m[1], 10) - 1)); }
    var show = function (i) {
      at = Math.max(0, Math.min(steps.length - 1, i));
      steps.forEach(function (s, n) { s.classList.toggle("is-current", n === at); s.setAttribute("aria-hidden", n === at ? "false" : "true"); });
      dots.forEach(function (d, n) { d.classList.toggle("is-current", n === at); d.classList.toggle("is-done", n < at); });
      if (prev) { prev.disabled = at === 0; }
      if (next) { next.hidden = at >= steps.length - 1; }
      if (done) { done.hidden = at < steps.length - 1; }
      history.replaceState({}, "", location.pathname + location.search + "#step-" + (at + 1));
    };
    if (steps.length) { show(at); }
    if (prev) { prev.addEventListener("click", function () { show(at - 1); }); }
    if (next) { next.addEventListener("click", function () { show(at + 1); }); }
    document.addEventListener("keydown", function (e) {
      if (e.target.closest("input, textarea, select")) { return; }
      if (e.key === "ArrowRight" || e.key === " " || e.key === "PageDown") { e.preventDefault(); show(at + 1); }
      if (e.key === "ArrowLeft" || e.key === "PageUp") { e.preventDefault(); show(at - 1); }
    });
    var wake = cook.querySelector("[data-wake]");
    var wakeText = cook.querySelector("[data-wake-text]");
    var lock = null;
    var setWake = function (on) {
      if (!wake) { return; }
      wake.hidden = false;
      wake.classList.toggle("is-off", !on);
      wake.setAttribute("data-wake-state", on ? "on" : "off");
      if (wakeText) { wakeText.textContent = on ? t("wake-on") : t("wake-off"); }
      wake.setAttribute("title", on ? t("wake-on") : t("wake-off"));
    };
    var askWake = function () {
      if (!("wakeLock" in navigator) || document.visibilityState !== "visible") { setWake(false); return; }
      navigator.wakeLock.request("screen").then(function (l) {
        lock = l; setWake(true);
        l.addEventListener("release", function () { setWake(false); });
      }).catch(function () { setWake(false); });
    };
    askWake();
    document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible" && (!lock || lock.released)) { askWake(); } });
  }

  /* ---- Week menu: add dialog, drag a recipe (or a meal) onto a day ---- */
  var dlg = document.getElementById("ml-meal-dlg");
  if (dlg && dlg.hasAttribute("open")) {        // opened by the server (no JavaScript path): reopen as a modal
    dlg.removeAttribute("open");
    dlg.showModal();
  }
  document.addEventListener("click", function (e) {
    var add = e.target.closest("[data-add-meal]");
    if (add && dlg) {
      e.preventDefault();
      dlg.querySelector("[data-meal-day]").value = add.getAttribute("data-day");
      dlg.querySelector("[data-meal-slot]").value = add.getAttribute("data-slot");
      dlg.querySelector("[data-meal-label]").textContent = "· " + add.getAttribute("data-label");
      dlg.querySelector("[data-meal-recipe]").value = "";
      dlg.querySelector("[data-meal-free]").value = "";
      dlg.showModal();
      return;
    }
    var quick = e.target.closest("[data-quick-free]");
    if (quick && dlg) {
      dlg.querySelector("[data-meal-free]").value = quick.getAttribute("data-quick-free");
      dlg.querySelector("[data-meal-recipe]").value = "";
    }
  });
  if (dlg) {
    var pick = dlg.querySelector("[data-meal-recipe]");
    pick.addEventListener("change", function () {
      var opt = pick.options[pick.selectedIndex];
      var sv = dlg.querySelector("[data-meal-servings]");
      if (opt && opt.getAttribute("data-servings") && sv) { sv.value = opt.getAttribute("data-servings"); }
      if (pick.value) { dlg.querySelector("[data-meal-free]").value = ""; }
    });
  }
  var dragData = null;
  document.addEventListener("dragstart", function (e) {
    var r = e.target.closest && e.target.closest("[data-drag-recipe]");
    var m = e.target.closest && e.target.closest("[data-meal]");
    if (r) { dragData = { recipe: r.getAttribute("data-drag-recipe") }; }
    else if (m) { dragData = { day: m.getAttribute("data-day"), slot: m.getAttribute("data-slot") }; }
    else { return; }
    (r || m).classList.add("is-dragging");
    e.dataTransfer.effectAllowed = "copyMove";
    e.dataTransfer.setData("text/plain", JSON.stringify(dragData));
  });
  document.addEventListener("dragend", function (e) {
    var el = e.target.closest && e.target.closest(".is-dragging");
    if (el) { el.classList.remove("is-dragging"); }
    document.querySelectorAll(".ml-cell.is-over").forEach(function (c) { c.classList.remove("is-over"); });
  });
  document.addEventListener("dragover", function (e) {
    var cell = e.target.closest && e.target.closest("[data-drop]");
    if (!cell || !dragData) { return; }
    e.preventDefault();
    cell.classList.add("is-over");
  });
  document.addEventListener("dragleave", function (e) {
    var cell = e.target.closest && e.target.closest("[data-drop]");
    if (cell && !cell.contains(e.relatedTarget)) { cell.classList.remove("is-over"); }
  });
  document.addEventListener("drop", function (e) {
    var cell = e.target.closest && e.target.closest("[data-drop]");
    if (!cell) { return; }
    e.preventDefault();
    cell.classList.remove("is-over");
    var data = dragData;
    try { data = JSON.parse(e.dataTransfer.getData("text/plain")) || dragData; } catch (err) { data = dragData; }
    dragData = null;
    if (!data) { return; }
    var body = new FormData();
    body.append("day", cell.getAttribute("data-day"));
    body.append("slot", cell.getAttribute("data-slot"));
    if (data.recipe) { body.append("recipe_id", data.recipe); }
    else { body.append("from_day", data.day); body.append("from_slot", data.slot); }
    send(base + "/plan/set", body).then(function (d) {
      if (d._status >= 400 || d.ok === false) { api.toast(d.message || t("error"), { error: true }); return; }
      try { sessionStorage.setItem("ml-toast", JSON.stringify({ message: d.message, undo: d.undo || "" })); } catch (err) { /* no storage */ }
      location.reload();
    });
  });

  /* ---- Touch and pen: drag a recipe onto a day with pointer events (HTML drag and drop is mouse only on phones).
     A press held still for 350 ms on a recipe, or a press on its grip, picks it up; a copy follows the finger, the
     day under it lights up, the page scrolls near the top and bottom edges, and lifting the finger plans it there.
     Moving before the press is held scrolls the list as usual. The "+" of each slot stays for anyone. ---- */
  var touch = null;
  function cellAt(x, y) {
    var el = document.elementFromPoint(x, y);
    return el && el.closest ? el.closest("[data-drop]") : null;
  }
  function scroller(el) {
    for (var n = el; n && n !== document.body; n = n.parentElement) {
      var o = getComputedStyle(n).overflowY;
      if ((o === "auto" || o === "scroll") && n.scrollHeight > n.clientHeight) { return n; }
    }
    return document.scrollingElement || document.documentElement;
  }
  function touchEnd(drop) {
    if (!touch) { return; }
    var g = touch;
    touch = null;
    clearTimeout(g.timer);
    cancelAnimationFrame(g.raf || 0);
    if (g.ghost) { g.ghost.remove(); }
    g.el.classList.remove("is-dragging");
    document.documentElement.classList.remove("ml-touch-dragging");
    if (g.over) { g.over.classList.remove("is-over"); }
    if (!drop || !g.on || !g.over) { return; }
    var body = new FormData();
    body.append("day", g.over.getAttribute("data-day"));
    body.append("slot", g.over.getAttribute("data-slot"));
    body.append("recipe_id", g.id);
    send(base + "/plan/set", body).then(function (d) {
      if (d._status >= 400 || d.ok === false) { api.toast(d.message || t("error"), { error: true }); return; }
      try { sessionStorage.setItem("ml-toast", JSON.stringify({ message: d.message, undo: d.undo || "" })); } catch (err) { /* no storage */ }
      location.reload();
    });
  }
  function touchMove(x, y) {
    var t = touch;
    t.x = x; t.y = y;
    t.ghost.style.transform = "translate(" + (x - t.dx) + "px," + (y - t.dy) + "px)";
    var cell = cellAt(x, y);
    if (cell !== t.over) {
      if (t.over) { t.over.classList.remove("is-over"); }
      if (cell) { cell.classList.add("is-over"); }
      t.over = cell;
    }
  }
  function touchScroll() {
    if (!touch || !touch.on) { return; }
    var edge = 64, h = window.innerHeight, step = 0;
    if (touch.y < edge) { step = -Math.ceil((edge - touch.y) / 4); }
    else if (touch.y > h - edge) { step = Math.ceil((touch.y - (h - edge)) / 4); }
    if (step) { touch.scroller.scrollTop += step; touchMove(touch.x, touch.y); }
    touch.raf = requestAnimationFrame(touchScroll);
  }
  function touchStart() {
    var t = touch;
    if (!t || t.on) { return; }
    t.on = true;
    var box = t.el.getBoundingClientRect();
    t.dx = t.x - box.left; t.dy = t.y - box.top;
    t.ghost = t.el.cloneNode(true);
    t.ghost.removeAttribute("data-drag-recipe");
    t.ghost.classList.add("ml-ghost");
    t.ghost.style.width = box.width + "px";
    document.body.appendChild(t.ghost);
    t.el.classList.add("is-dragging");
    document.documentElement.classList.add("ml-touch-dragging");
    t.scroller = scroller(document.querySelector(".ml-week") || document.body);
    if (navigator.vibrate) { try { navigator.vibrate(12); } catch (err) { /* not allowed */ } }
    touchMove(t.x, t.y);
    t.raf = requestAnimationFrame(touchScroll);
  }
  document.addEventListener("pointerdown", function (e) {
    if (e.pointerType === "mouse" || !e.isPrimary) { return; }
    var r = e.target.closest && e.target.closest("[data-drag-recipe]");
    if (!r || !document.querySelector("[data-drop]")) { return; }
    touchEnd(false);
    touch = { el: r, id: r.getAttribute("data-drag-recipe"), x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY,
              on: false, over: null, ghost: null, timer: 0 };
    if (e.target.closest("[data-grip]")) { touchStart(); }
    else { touch.timer = setTimeout(touchStart, 350); }
  });
  document.addEventListener("pointermove", function (e) {
    if (!touch || e.pointerType === "mouse") { return; }
    if (!touch.on) {
      if (Math.abs(e.clientX - touch.x0) > 10 || Math.abs(e.clientY - touch.y0) > 10) { touchEnd(false); }      // a scroll
      return;
    }
    e.preventDefault();
    touchMove(e.clientX, e.clientY);
  }, { passive: false });
  document.addEventListener("touchmove", function (e) { if (touch && touch.on) { e.preventDefault(); } }, { passive: false });
  document.addEventListener("pointerup", function (e) { if (touch && e.pointerType !== "mouse") { touchEnd(true); } });
  document.addEventListener("pointercancel", function () { touchEnd(false); });
  document.addEventListener("contextmenu", function (e) { if (touch && e.target.closest && e.target.closest("[data-drag-recipe]")) { e.preventDefault(); } });

  /* ---- Filters of lists (recipes beside the week, recipe picker) ---- */
  document.addEventListener("input", function (e) {
    var f = e.target.closest("[data-filter-recipes], [data-filter-pick]");
    if (!f) { return; }
    var q = f.value.trim().toLowerCase();
    var scope = f.closest("aside, form, dialog") || document;
    scope.querySelectorAll("[data-name]").forEach(function (li) { li.hidden = q && li.getAttribute("data-name").indexOf(q) < 0; });
  });

  /* ---- Shopping list: tick in place ---- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("form[data-check-form]")) { return; }
    e.preventDefault();
    var li = form.closest("[data-item]");
    var input = form.querySelector("input[name=checked]");
    var btn = form.querySelector(".ml-tick");
    var on = input.value === "1";
    li.classList.toggle("is-checked", on);
    btn.classList.toggle("is-on", on);
    btn.setAttribute("aria-checked", on ? "true" : "false");
    input.value = on ? "0" : "1";
    var body = new FormData();
    body.append("checked", on ? "1" : "0");
    send(form.action, body)
      .then(function (d) {
        if (d._status >= 400) { throw d; }
        var clear = document.querySelector("[data-action=clear-checked]");
        if (clear) { clear.disabled = !document.querySelector(".ml-item.is-checked"); }
      })
      .catch(function () { api.toast(t("error"), { error: true }); });
  });

  /* ---- Busy label on plain (non-fetch) forms that wait for the model ---- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("form[data-busy-form]")) { return; }
    var btn = form.querySelector("[data-busy-label]");
    if (btn) { setTimeout(function () { btn.disabled = true; btn.textContent = btn.getAttribute("data-busy-label"); }, 0); }
  });
})();
