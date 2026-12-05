/* Trips — page script (no inline script: strict CSP). Every page also works without it (links and form posts).
   With it: forms marked data-fetch answer in place (a toast, with "Undo" when the change can be taken back), dialogs
   asked for in the address open as dialogs, the booking form shows only the fields of the chosen type and fills the
   time zone from the airport code, the expense form switches between an equal and an exact split, and the packing
   list ticks in place. No drag and drop anywhere: "Placer le…" menus do the same on a phone and with a mouse. */
(function () {
  "use strict";
  var root = document.getElementById("tp-root");
  if (!root || !window.oustal) { return; }
  var api = window.oustal;
  var base = root.getAttribute("data-base");
  function t(name) { return root.getAttribute("data-t-" + name) || ""; }

  function send(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin", body: body,
      headers: { "X-CSRF-Token": api.csrf, "X-Requested-With": "fetch", "Accept": "application/json" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (data) { data._status = r.status; return data; }); });
  }
  function keep(d) {
    try { sessionStorage.setItem("tp-toast", JSON.stringify({ message: d.message || "", undo: d.undo || "", link: d.link || "" })); } catch (err) { /* no storage */ }
  }
  function show(d) {
    if (d.link) { api.toast(d.message || "", { link: d.link, linkLabel: t("open") }); return; }
    api.toast(d.message || "", d.undo ? { action: { label: t("undo"), run: function () {
      send(d.undo, new FormData()).then(function (r) {
        if (r._status >= 400 || r.ok === false) { api.toast(r.message || t("error"), { error: true }); return; }
        if (r.redirect) { location.href = r.redirect; } else { location.reload(); }
      });
    } } } : {});
  }

  /* ---- Forms answering in place: {message, undo, redirect, reload, link} ---- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("form[data-fetch]")) { return; }
    e.preventDefault();
    var body = new FormData(form);
    if (e.submitter && e.submitter.name) { body.append(e.submitter.name, e.submitter.value); }
    if (form.hasAttribute("data-pack-form")) { return pack(form, body); }
    var btn = e.submitter || form.querySelector("[type=submit]");
    var busy = btn && btn.getAttribute("data-busy-label");
    var label = btn ? btn.innerHTML : "";
    if (btn) { btn.disabled = true; if (busy) { btn.textContent = busy; } }
    send(form.action, body).then(function (d) {
      if (btn) { btn.disabled = false; if (busy) { btn.innerHTML = label; } }
      if (d._status >= 400 || d.ok === false) {
        api.toast(d.message || t("error"), { error: true });
        return;
      }
      var dlg = form.closest("dialog");
      if (dlg && dlg.open) { dlg.close(); }
      var pop = form.closest("[popover]");
      if (pop && pop.hidePopover) { try { pop.hidePopover(); } catch (err) { /* already closed */ } }
      if (d.redirect) { keep(d); location.href = d.redirect; return; }
      if (d.reload) { keep(d); location.reload(); return; }
      show(d);
    }).catch(function () {
      if (btn) { btn.disabled = false; if (busy) { btn.innerHTML = label; } }
      api.toast(t("error"), { error: true });
    });
  });

  /* A toast carried over a reload or a redirect (so "Undo" stays at hand after the page changed). */
  try {
    var kept = sessionStorage.getItem("tp-toast");
    if (kept) {
      sessionStorage.removeItem("tp-toast");
      var k = JSON.parse(kept);
      if (k.message || k.undo) { show(k); }
    }
  } catch (err) { /* no storage */ }

  /* ---- Packing: tick in place ---- */
  function pack(form, body) {
    var li = form.closest("[data-pack]");
    var input = form.querySelector("input[name=packed]");
    var box = form.querySelector(".tp-box");
    var on = input.value === "1";
    li.classList.toggle("is-packed", on); box.classList.toggle("is-on", on); box.setAttribute("aria-pressed", on ? "true" : "false");
    input.value = on ? "0" : "1";
    send(form.action, body).then(function (d) {
      if (d._status >= 400 || d.ok === false) { api.toast(d.message || t("error"), { error: true }); location.reload(); return; }
      var text = document.querySelector("[data-progress-text]");
      var bar = document.querySelector("[data-progress-bar]");
      if (text && d.message) { text.textContent = d.message; }
      if (bar && d.progress) { bar.className = bar.className.replace(/tp-w\d+/, "tp-w" + (Math.floor(d.progress.pct / 5) * 5)); }
    }).catch(function () { api.toast(t("error"), { error: true }); });
  }

  /* ---- Dialogs asked for in the address (?add=1, ?paste=1, /new) open as real dialogs ---- */
  document.querySelectorAll("dialog[data-autoopen]").forEach(function (dlg) {
    if (dlg.open) { dlg.close(); }
    try { dlg.showModal(); } catch (err) { dlg.setAttribute("open", ""); }
  });

  /* ---- Booking form: the fields of the chosen type; the zone from the airport code ---- */
  function bkType(form) {
    var sel = form.querySelector("[data-bk-type]");
    if (!sel) { return; }
    var ty = sel.value;
    form.querySelectorAll("[data-for]").forEach(function (el) {
      var on = (" " + el.getAttribute("data-for") + " ").indexOf(" " + ty + " ") >= 0;
      el.hidden = !on;
      el.querySelectorAll("input, select, textarea").forEach(function (i) { i.disabled = !on; });
      if (el.matches("input, select, textarea")) { el.disabled = !on; }
    });
  }
  document.querySelectorAll("form[data-bk-form]").forEach(bkType);
  document.addEventListener("change", function (e) {
    if (e.target.matches("[data-bk-type]")) { bkType(e.target.form); }
    if (e.target.matches("[data-split-mode]")) { split(e.target.form); }
  });
  document.addEventListener("input", function (e) {
    var code = e.target.closest("[data-airport]");
    if (!code) { return; }
    var v = code.value.trim().toUpperCase();
    if (v.length !== 3) { return; }
    fetch(base + "/airport?q=" + encodeURIComponent(v), { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.found) { return; }
        var sel = code.form.querySelector("[data-zone=" + code.getAttribute("data-airport") + "]");
        if (!sel) { return; }
        if (!Array.prototype.some.call(sel.options, function (o) { return o.value === d.tz; })) {
          var o = document.createElement("option"); o.value = d.tz; o.textContent = d.tz; sel.appendChild(o);
        }
        sel.value = d.tz;
        code.title = d.city;
      }).catch(function () { /* the server fills it anyway */ });
  });

  /* ---- Expense form: equal or exact split ---- */
  function split(form) {
    if (!form) { return; }
    var mode = form.querySelector("[data-split-mode]:checked");
    var exact = mode && mode.value === "exact";
    var eq = form.querySelector("[data-split-equal]");
    var ex = form.querySelector("[data-split-exact]");
    if (eq) { eq.hidden = exact; }
    if (ex) { ex.hidden = !exact; }
  }
  document.querySelectorAll("form[data-split-form]").forEach(split);
})();
