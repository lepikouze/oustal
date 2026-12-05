/* Daily — page script (no inline script: strict CSP). Everything also works without it: rows are links to the
   story's page, actions are form posts. With it: the reader opens in the panel (a sheet on phones), actions answer in
   place, "Actualiser" runs in the background and the page reloads when it is done, and the keyboard works:
   j / k move (and open), o opens the original, s saves for later, + / − react, Esc closes the reader. */
(function () {
  "use strict";
  var root = document.getElementById("dl-root");
  if (!root || !window.oustal) { return; }
  var base = root.getAttribute("data-base");
  var reader = document.getElementById("dl-reader");
  var app = document.querySelector(".dl-app");
  var api = window.oustal;
  var listUrl = location.pathname + location.search;

  function rows() { return Array.prototype.slice.call(document.querySelectorAll(".dl-row")); }
  function current() { return document.querySelector(".dl-row.is-current"); }

  /* ---- The reader panel ---- */
  function openStory(id, push) {
    if (!reader || !app || app.classList.contains("dl-app--story")) { location.href = base + "/s/" + id; return; }
    rows().forEach(function (r) { r.classList.toggle("is-current", r.getAttribute("data-story") === String(id)); });
    var row = current();
    if (row) { row.classList.remove("is-unread"); row.scrollIntoView({ block: "nearest" }); }
    reader.setAttribute("aria-busy", "true");
    var from = listUrl.replace(base, "") || "/";
    return fetch(base + "/s/" + id + "?panel=1&from=" + encodeURIComponent(from), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { if (!r.ok) { throw r; } return r.text(); })
      .then(function (html) {
        reader.innerHTML = html;
        reader.removeAttribute("aria-busy");
        app.classList.add("has-open");
        if (push !== false) { history.replaceState({ story: id }, "", base + "/s/" + id + "?from=" + encodeURIComponent(from)); }
        var sc = reader.querySelector(".dl-rd-scroll"); if (sc) { sc.scrollTop = 0; }
      })
      .catch(function () { reader.removeAttribute("aria-busy"); api.toast(root.getAttribute("data-t-error"), { error: true }); });
  }

  function closeReader() {
    if (!app || !app.classList.contains("has-open")) { return false; }
    app.classList.remove("has-open");
    history.replaceState({}, "", listUrl);
    var row = current(); if (row) { var a = row.querySelector(".dl-row-main"); if (a) { a.focus(); } }
    return true;
  }

  document.addEventListener("click", function (e) {
    var open = e.target.closest("[data-open]");
    if (open && reader && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0 && !(app && app.classList.contains("dl-app--story"))) {
      e.preventDefault();
      openStory(open.getAttribute("data-open"));
      return;
    }
    var close = e.target.closest("[data-close-reader]");
    if (close && app && !app.classList.contains("dl-app--story")) {
      e.preventDefault();
      closeReader();
    }
  });

  /* ---- Actions: thumbs up / down, save (rows and reader share the same story state) ---- */
  function paint(state) {
    document.querySelectorAll('[data-act-form="' + state.id + '"]').forEach(function (form) {
      form.querySelectorAll("[data-act]").forEach(function (b) {
        var act = b.getAttribute("data-act");
        var on = (act === "up" && state.reaction === 1) || (act === "down" && state.reaction === -1) || (act === "save" && state.saved);
        b.classList.toggle("is-on", !!on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
    });
  }

  function act(id, what) {
    return api.sendJSON("POST", base + "/s/" + id + "/act", { act: what }).then(function (res) {
      paint(res);
      if (res.message) { api.toast(res.message); }
      if (what === "save" && !res.saved && root.getAttribute("data-view") === "saved") {
        var row = document.querySelector('.dl-row[data-story="' + id + '"]'); if (row) { row.remove(); }
      }
      return res;
    }).catch(function () { api.toast(root.getAttribute("data-t-error"), { error: true }); });
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.hasAttribute("data-act-form")) {
      e.preventDefault();
      var b = e.submitter || form.querySelector("[data-act]");
      act(form.getAttribute("data-act-form"), b.value);
      return;
    }
    if (form.hasAttribute("data-tag-form")) {
      e.preventDefault();
      var data = {};
      new FormData(form).forEach(function (v, k) { if (k !== "_csrf") { data[k] = v; } });
      var id = form.closest("[data-reader]").getAttribute("data-reader");
      api.sendJSON("POST", base + "/s/" + id + "/tags", data).then(function () { openStory(id, false); })
        .catch(function () { api.toast(root.getAttribute("data-t-error"), { error: true }); });
      return;
    }
    if (form.querySelector("[data-refresh]")) { e.preventDefault(); refresh(); }
  });

  /* ---- Auto-submit (filters, a source's topic / weight / switch) ---- */
  document.addEventListener("change", function (e) {
    var el = e.target;
    if (el.hasAttribute("data-autosubmit")) { el.form.submit(); return; }
    var form = el.closest("form[data-autosave]");
    if (!form) { return; }
    var data = {};
    new FormData(form).forEach(function (v, k) { if (k !== "_csrf") { data[k] = v; } });
    if (!form.querySelector('input[name="active"]').checked) { data.active = "0"; }
    api.sendJSON("POST", form.getAttribute("action"), data).then(function (res) {
      if (res.message) { api.toast(res.message); }
      form.closest(".dl-src").classList.toggle("is-off", data.active === "0");
    }).catch(function () { api.toast(root.getAttribute("data-t-error"), { error: true }); });
  });

  /* ---- Actualiser: collection + ranking in the background, then reload ---- */
  function refresh() {
    var btn = document.querySelector(".o-appbar-primary");
    if (btn) { btn.setAttribute("aria-busy", "true"); btn.classList.add("dl-busy"); }
    api.sendJSON("POST", base + "/refresh", {}).then(function (res) {
      api.toast(res.message || root.getAttribute("data-t-refreshing"));
      var tries = 0;
      (function poll() {
        fetch(base + "/status", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
          .then(function (r) { return r.json(); })
          .then(function (st) {
            if (!st.pending || ++tries > 240) { location.reload(); return; }
            setTimeout(poll, 1500);
          }).catch(function () { setTimeout(poll, 3000); });
      })();
    }).catch(function () {
      if (btn) { btn.removeAttribute("aria-busy"); btn.classList.remove("dl-busy"); }
      api.toast(root.getAttribute("data-t-error"), { error: true });
    });
  }
  var primary = document.querySelector(".o-appbar-primary");
  if (primary && /\/refresh$/.test(primary.getAttribute("href") || "")) {
    primary.addEventListener("click", function (e) { e.preventDefault(); refresh(); });
  }

  /* ---- Keyboard ---- */
  document.addEventListener("keydown", function (e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) { return; }
    var tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable) { return; }
    if (document.querySelector("dialog[open]") || document.querySelector(".o-aipanel:not([hidden])")) { return; }
    var list = rows();
    var cur = current();
    var at = cur ? list.indexOf(cur) : -1;
    var id = cur ? cur.getAttribute("data-story") : (reader && reader.querySelector("[data-reader]") ? reader.querySelector("[data-reader]").getAttribute("data-reader") : null);
    var k = e.key;
    if (k === "j" || k === "k") {
      if (!list.length) { return; }
      var next = k === "j" ? Math.min(list.length - 1, at + 1) : Math.max(0, at < 0 ? 0 : at - 1);
      e.preventDefault();
      openStory(list[next].getAttribute("data-story"));
    } else if (k === "o" && id) {
      var link = (cur && cur.getAttribute("data-link")) || (reader.querySelector("[data-reader]") || {}).getAttribute && reader.querySelector("[data-reader]").getAttribute("data-link");
      if (link) { e.preventDefault(); window.open(link, "_blank", "noopener"); }
    } else if (k === "s" && id) {
      e.preventDefault(); act(id, "save");
    } else if ((k === "+" || k === "=") && id) {
      e.preventDefault(); act(id, "up");
    } else if ((k === "-" || k === "−") && id) {
      e.preventDefault(); act(id, "down");
    } else if (k === "Escape") {
      if (closeReader()) { e.preventDefault(); }
    }
  });
})();
