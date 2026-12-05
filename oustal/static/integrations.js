/* Settings → Assistant (core 0.6.2). A service's switch is saved without reloading the page: only its own card is
   drawn again from the server, so what is typed and not saved yet in the other cards stays (and in this one too,
   switched off then on again). Whisper's model is chosen from the list the server gives (GET /v1/models, read by
   Oustal), with a free field when the list cannot be read or for a model it does not list. No inline script. */
(function () {
  "use strict";
  var doc = document;
  var root = doc.querySelector("[data-assistant-settings]");
  if (!root) { return; }
  var csrf = (doc.querySelector('meta[name="csrf"]') || {}).content || "";
  var texts = root.dataset;
  var drafts = {};                     /* {service: {field: value typed and not saved}} */

  function toast(message, opts) { if (window.oustal && window.oustal.toast) { window.oustal.toast(message, opts); } }

  function typed(section) {
    var out = {};
    section.querySelectorAll("form input[name], form select[name]").forEach(function (el) {
      if (el.type === "hidden") { return; }
      if (el.type === "checkbox") { if (el.checked !== el.defaultChecked) { out[el.name] = el.checked; } return; }
      if (el.value !== el.defaultValue) { out[el.name] = el.value; }
    });
    return out;
  }
  function restore(section, values) {
    Object.keys(values || {}).forEach(function (name) {
      var el = section.querySelector('form [name="' + name + '"]');
      if (!el) { return; }
      if (el.type === "checkbox") { el.checked = values[name]; } else { el.value = values[name]; }
    });
  }

  root.addEventListener("change", function (e) {
    var box = e.target.closest("[data-integration-switch]");
    if (!box) { return; }
    var name = box.getAttribute("data-integration-switch");
    var section = root.querySelector('[data-integration="' + name + '"]');
    var on = box.checked;
    drafts[name] = Object.assign(drafts[name] || {}, typed(section));
    box.disabled = true;
    var body = new URLSearchParams({ _csrf: csrf, action: "toggle" });
    if (on) { body.append("enabled", "1"); }
    fetch(box.form.getAttribute("action"), { method: "POST", credentials: "same-origin", body: body,
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" } }).then(function (r) {
      if (!r.ok) { throw r; }
      return fetch(window.location.pathname + window.location.search, { credentials: "same-origin" });
    }).then(function (r) {
      if (!r.ok) { throw r; }
      return r.text();
    }).then(function (html) {
      var fresh = new DOMParser().parseFromString(html, "text/html").querySelector('[data-integration="' + name + '"]');
      if (!fresh) { throw new Error("card"); }
      var card = doc.importNode(fresh, true);
      section.replaceWith(card);
      restore(card, drafts[name]);
      setup(card);
      var sw = card.querySelector("[data-integration-switch]");
      if (sw) { sw.focus(); }
    }).catch(function () {
      box.checked = !on; box.disabled = false;
      toast(texts.errSwitch, { error: true });
    });
  });
  /* Saving or testing a card sends its own form only: what is typed in it is saved, the drafts kept here go. */
  root.addEventListener("submit", function (e) {
    var section = e.target.closest("[data-integration]");
    if (section) { delete drafts[section.getAttribute("data-integration")]; }
  });

  /* ---- Whisper: the model chooser ---- */
  function setupWhisper(section) {
    var form = section.querySelector("form:not(.o-prov-toggle)");
    if (!form) { return; }
    var url = form.querySelector('[name="url"]'), key = form.querySelector('[name="api_key"]');
    var model = form.querySelector("[data-whisper-model]"), select = form.querySelector("[data-whisper-models]");
    var status = form.querySelector("[data-whisper-status]");
    if (!url || !model || !select) { return; }
    var seq = 0, last = null, timer = null;
    var free = function (message) {
      select.hidden = true; model.hidden = false;
      if (status) { status.textContent = message || ""; }
    };
    var option = function (value, label) {
      var o = doc.createElement("option"); o.value = value; o.textContent = label; select.appendChild(o);
    };
    var fill = function (d) {
      var current = model.value.trim();
      select.textContent = "";
      var pick = current ? (d.models.indexOf(current) >= 0 ? current : "") : (d.selected || "");
      if (!pick && !current) { option("", texts.modelsPick); }
      d.models.forEach(function (id) { option(id, id); });
      option("__other", texts.modelsOther);
      if (pick) { select.value = pick; model.value = pick; model.hidden = true; }
      else if (current) { select.value = "__other"; model.hidden = false; }          /* typed, and not listed */
      else { select.value = ""; model.hidden = true; }
      select.hidden = false;
      if (status) { status.textContent = String(texts.modelsFound || "").replace("{n}", d.models.length); }
    };
    var load = function () {
      clearTimeout(timer);
      var u = url.value.trim(), k = key ? key.value.trim() : "";
      if (!/^https?:\/\/[^\s/]+/.test(u)) { last = null; free(""); return; }
      var sig = u + "\n" + k;
      if (sig === last) { return; }
      last = sig;
      var mine = ++seq;
      if (status) { status.textContent = texts.modelsLoading; }
      fetch("/admin/assistant/whisper/models", { method: "POST", credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Content-Type": "application/json" },
        body: JSON.stringify({ url: u, api_key: k, model: model.value.trim() }) }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) { if (!r.ok || b.error || !b.models) { throw b; } return b; });
      }).then(function (d) {
        if (mine === seq) { fill(d); }
      }).catch(function (err) {
        if (mine !== seq) { return; }
        last = null;
        free(String(texts.modelsFailed || "").replace("{why}", (err && err.error) || "?"));
      });
    };
    select.addEventListener("change", function () {
      if (select.value === "__other") { model.hidden = false; model.focus(); model.select(); }
      else { model.value = select.value; model.hidden = true; }
    });
    url.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(load, 600); });
    url.addEventListener("change", load);
    if (key) { key.addEventListener("change", function () { last = null; load(); }); }
    if (url.value.trim()) { load(); }
  }
  function setup(section) {
    if (section.getAttribute("data-integration") === "whisper") { setupWhisper(section); }
  }
  root.querySelectorAll("[data-integration]").forEach(setup);
})();
