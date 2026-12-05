/* Domus — page script (no inline script: strict CSP). Every page also works without it (links and form posts), the
   plan editor and the AI reading excepted. With it: forms marked data-fetch answer in place (a toast, with "Undo"),
   dialogs asked for in the address open as dialogs, a button with data-confirm asks first, the clothes fields show
   for clothes, "Lire une facture ou une étiquette" fills the item's form, "Photo du contenu" and the rooms read on a
   plan become lists to tick before anything is saved. */
(function () {
  "use strict";
  var root = document.getElementById("dm-root");
  if (!root || !window.oustal) { return; }
  var api = window.oustal;
  function t(name) { return root.getAttribute("data-t-" + name) || ""; }
  function csrf() { return api.csrf || root.getAttribute("data-csrf"); }

  function send(url, body, json) {
    var headers = { "X-CSRF-Token": csrf(), "X-Requested-With": "fetch", "Accept": "application/json" };
    if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
    return fetch(url, { method: "POST", credentials: "same-origin", body: body, headers: headers })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { d._status = r.status; return d; }); });
  }
  function failed(d) { return d._status >= 400 || d.ok === false; }
  function keep(d) {
    try { sessionStorage.setItem("dm-toast", JSON.stringify({ message: d.message || "", undo: d.undo || "", link: d.link || "" })); } catch (err) { /* no storage */ }
  }
  function show(d) {
    if (d.link) { api.toast(d.message || "", { link: d.link, linkLabel: t("open") }); return; }
    api.toast(d.message || "", d.undo ? { action: { label: t("undo"), run: function () {
      send(d.undo, new FormData()).then(function (r) {
        if (failed(r)) { api.toast(r.message || t("error"), { error: true }); return; }
        if (r.redirect) { location.href = r.redirect; } else { reload(); }
      });
    } } } : {});
  }
  /* A reload without the parameters that open a dialog ("?add=1", "?spot=1"…): the saved dialog does not come back. */
  function reload() {
    var u = new URL(location.href), had = false;
    var keys = ["add", "spot", "move", "complete", "new", "bg", "scale", "u"];
    if (!/\/plan$/.test(u.pathname)) { keys.push("edit"); }              // on the plan, edit=1 is the editor itself
    keys.forEach(function (k) { if (u.searchParams.has(k)) { u.searchParams.delete(k); had = true; } });
    if (had) { location.replace(u.toString()); } else { location.reload(); }
  }
  function after(form, d) {
    var dlg = form && form.closest("dialog");
    if (dlg && dlg.open) { dlg.close(); }
    var pop = form && form.closest("[popover]");
    if (pop && pop.hidePopover) { try { pop.hidePopover(); } catch (err) { /* closed */ } }
    if (d.redirect) { keep(d); location.href = d.redirect; return; }
    if (d.reload) { keep(d); reload(); return; }
    show(d);
  }
  function busy(btn, on) {
    if (!btn) { return; }
    if (on) { btn._label = btn.innerHTML; btn.disabled = true; if (btn.getAttribute("data-busy-label")) { btn.textContent = btn.getAttribute("data-busy-label"); } }
    else { btn.disabled = false; if (btn._label) { btn.innerHTML = btn._label; } }
  }

  /* A button that asks first (the core's confirmation dialog, else the browser's). */
  function ask(text, go) {
    var dlg = document.getElementById("o-confirm");
    if (!dlg) { if (window.confirm(text)) { go(); } return; }
    dlg.querySelector(".o-dialog-title").textContent = text;
    var desc = dlg.querySelector(".o-dialog-desc"); if (desc) { desc.textContent = ""; }
    var ok = dlg.querySelector("[data-confirm-ok]");
    ok.textContent = ok.getAttribute("data-default") || "OK";
    ok.onclick = function () { dlg.close(); go(); };
    dlg.showModal();
  }

  /* ---- Forms answering in place ---- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (e.defaultPrevented) { return; }
    var sub = e.submitter;
    if (sub && sub.hasAttribute("data-confirm") && !sub._ok) {
      e.preventDefault();
      ask(sub.getAttribute("data-confirm"), function () { sub._ok = true; form.requestSubmit(sub); });
      return;
    }
    if (form.matches("[data-ai-things-form]")) { e.preventDefault(); return things(form); }
    if (form.matches("[data-ai-rooms-form]")) { e.preventDefault(); return rooms(form); }
    if (!form.matches("form[data-fetch]")) { return; }
    e.preventDefault();
    var body = new FormData(form);
    if (sub && sub.name) { body.append(sub.name, sub.value); }
    var btn = sub || form.querySelector("[type=submit]");
    busy(btn, true);
    send(form.action, body).then(function (d) {
      busy(btn, false);
      if (sub) { sub._ok = false; }
      if (failed(d)) { api.toast(d.message || t("error"), { error: true }); return; }
      after(form, d);
    }).catch(function () { busy(btn, false); api.toast(t("error"), { error: true }); });
  });

  try {
    var kept = sessionStorage.getItem("dm-toast");
    if (kept) { sessionStorage.removeItem("dm-toast"); var k = JSON.parse(kept); if (k.message || k.undo) { show(k); } }
  } catch (err) { /* no storage */ }

  document.querySelectorAll("dialog[data-autoopen]").forEach(function (dlg) {
    if (dlg.open) { dlg.close(); }
    try { dlg.showModal(); } catch (err) { dlg.setAttribute("open", ""); }
  });


  /* ---- Clothes: their own fields ---- */
  function cat(sel) {
    var form = sel.form; if (!form) { return; }
    form.querySelectorAll("[data-for-cat]").forEach(function (el) { el.hidden = el.getAttribute("data-for-cat") !== sel.value; });
  }
  document.addEventListener("change", function (e) { if (e.target.matches("[data-cat-select]")) { cat(e.target); } });

  /* ---- "Lire une facture ou une étiquette" ---- */
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (input.matches("[data-ai-read]")) { return readInvoice(input); }
    if (input.matches("[data-ai-box]")) { return readBox(input); }
  });
  function readInvoice(input) {
    var file = input.files && input.files[0];
    var form = input.closest("form");
    if (!file || !form) { return; }
    var status = form.querySelector("[data-ai-status]");
    var label = input.closest("label");
    if (status) { status.textContent = t("reading"); }
    if (label) { label.classList.add("is-busy"); }
    var body = new FormData(); body.append("file", file);
    send(input.getAttribute("data-ai-read"), body).then(function (d) {
      if (label) { label.classList.remove("is-busy"); }
      input.value = "";
      if (failed(d)) { if (status) { status.textContent = d.message || t("error"); } api.toast(d.message || t("error"), { error: true }); return; }
      Object.keys(d.fields || {}).forEach(function (key) {
        var el = form.querySelector("[data-f=" + key + "]");
        if (!el || d.fields[key] === "" || d.fields[key] === null) { return; }
        if (el.value && key === "name" && el.value.trim()) { return; }        // a name typed by the person stays
        el.value = d.fields[key];
        el.classList.add("dm-ai-filled");
        if (el.matches("[data-cat-select]")) { cat(el); }
      });
      var holder = form.querySelector("[data-papers]");
      if (holder && d.paper_id) {
        var h = document.createElement("input"); h.type = "hidden"; h.name = "papers[]"; h.value = d.paper_id; holder.appendChild(h);
      }
      if (status) { status.textContent = d.message || ""; }
    }).catch(function () { if (label) { label.classList.remove("is-busy"); } if (status) { status.textContent = t("error"); } });
  }

  /* ---- Lists to tick (things seen in a box, rooms read on a plan) ---- */
  function tickRow(list, name, extra, extraName) {
    var li = document.createElement("li");
    var box = document.createElement("input"); box.type = "checkbox"; box.checked = true; box.setAttribute("data-tick", "");
    box.setAttribute("aria-label", name);
    li.appendChild(box);
    if (extraName === "qty") {
      var q = document.createElement("input"); q.className = "o-input dm-tick-qty"; q.type = "number"; q.min = "1"; q.max = "999"; q.value = extra || 1;
      q.setAttribute("data-qty", ""); li.appendChild(q);
    }
    var n = document.createElement("input"); n.className = "o-input dm-tick-name"; n.value = name; n.maxLength = 120; n.setAttribute("data-name", "");
    li.appendChild(n);
    if (extraName === "area") {
      var a = document.createElement("input"); a.className = "o-input dm-tick-qty"; a.value = extra || ""; a.placeholder = "m²"; a.setAttribute("data-area", "");
      a.inputMode = "decimal"; li.appendChild(a);
    }
    list.appendChild(li);
    return li;
  }
  function readBox(input) {
    var file = input.files && input.files[0];
    if (!file) { return; }
    var dlg = document.getElementById(input.getAttribute("data-target"));
    var label = input.closest("label");
    if (label) { busy(label, true); label.textContent = t("reading"); }
    var body = new FormData(); body.append("file", file);
    send(input.getAttribute("data-ai-box"), body).then(function (d) {
      if (label) { busy(label, false); }
      input.value = "";
      if (failed(d)) { api.toast(d.message || t("error"), { error: true }); return; }
      if (!d.things || !d.things.length) { api.toast(d.message || ""); return; }
      var list = dlg.querySelector("[data-ai-things-list]");
      list.textContent = "";
      d.things.forEach(function (th) { tickRow(list, th.name, th.qty, "qty"); });
      dlg.showModal();
    }).catch(function () { if (label) { busy(label, false); } api.toast(t("error"), { error: true }); });
  }
  function things(form) {
    var out = [];
    form.querySelectorAll("[data-ai-things-list] li").forEach(function (li) {
      if (!li.querySelector("[data-tick]").checked) { return; }
      var name = li.querySelector("[data-name]").value.trim();
      if (name) { out.push({ name: name, qty: parseInt(li.querySelector("[data-qty]").value, 10) || 1 }); }
    });
    if (!out.length) { form.closest("dialog").close(); return; }
    send(form.action, { things: out }, true).then(function (d) {
      if (failed(d)) { api.toast(d.message || t("error"), { error: true }); return; }
      after(form, d);
    });
  }
  function rooms(form) {
    var out = [];
    form.querySelectorAll("[data-ai-rooms-list] li").forEach(function (li) {
      if (!li.querySelector("[data-tick]").checked) { return; }
      var name = li.querySelector("[data-name]").value.trim();
      var area = li.querySelector("[data-area]");
      if (name) { out.push({ name: name, level: li.getAttribute("data-level") || "", area: area ? area.value.trim() : "" }); }
    });
    if (!out.length) { form.closest("dialog").close(); return; }
    send(form.action, { rooms: out }, true).then(function (d) {
      if (failed(d)) { api.toast(d.message || t("error"), { error: true }); return; }
      after(form, d);
    });
  }
  /* The plan editor fills the rooms read on a plan (plan.js). */
  window.domusTickRooms = function (list, roomsFound) {
    list.textContent = "";
    roomsFound.forEach(function (r) {
      var li = tickRow(list, r.name, r.area ? String(r.area).replace(".", ",") : "", "area");
      li.setAttribute("data-level", r.level || "");
    });
  };
  window.domusSend = send;
  window.domusShow = show;
})();
