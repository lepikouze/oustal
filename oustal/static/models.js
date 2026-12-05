/* Settings → Models: the "Add a provider" dialog follows the chosen type (name, key link, base URL), and the model
   picker filters its list and selects all / none. Everything works without it (plain forms). No inline script. */
(function () {
  "use strict";
  var doc = document;

  var form = doc.querySelector("[data-addprov]");
  if (form) {
    var name = form.querySelector("[data-addprov-name]");
    var key = form.querySelector("[data-addprov-key]");
    var keyLabel = form.querySelector("[data-addprov-keylabel]");
    var keyHelp = form.querySelector("[data-addprov-keyhelp]");
    var keyLink = form.querySelector("[data-addprov-keylink]");
    var keyless = form.querySelector("[data-addprov-keyless]");
    var url = form.querySelector("[data-addprov-url]");
    var urlHelp = form.querySelector("[data-addprov-urlhelp]");
    var local = form.querySelector("[data-addprov-local]");
    var lastDefault = "";
    var apply = function () {
      var r = form.querySelector("input[name=kind]:checked");
      if (!r) { return; }
      var isKeyless = r.hasAttribute("data-keyless");
      var needsUrl = r.hasAttribute("data-needs-url");
      // The display name follows the type until the person types their own (like the reference app).
      if (!name.value || name.value === lastDefault) { name.value = r.getAttribute("data-name"); }
      name.placeholder = r.getAttribute("data-name");
      lastDefault = r.getAttribute("data-name");
      key.placeholder = isKeyless ? "" : (r.getAttribute("data-key-hint") || "");
      key.required = !isKeyless && !needsUrl;
      key.disabled = isKeyless;
      if (isKeyless) { key.value = ""; }
      keyLabel.textContent = keyLabel.getAttribute(key.required ? "data-req" : "data-opt");
      var link = r.getAttribute("data-key-url");
      keyHelp.hidden = isKeyless || !link;
      keyless.hidden = !isKeyless;
      if (link) {
        keyLink.href = link;
        keyLink.textContent = keyLink.getAttribute("data-tpl").replace("__NAME__", r.getAttribute("data-label"));
      }
      url.placeholder = r.getAttribute("data-url") || "http://192.168.1.10:8080/v1";
      url.required = needsUrl;
      urlHelp.textContent = urlHelp.getAttribute(needsUrl ? "data-req" : "data-opt");
      local.hidden = r.value !== "openai_compatible";
    };
    form.addEventListener("change", function (e) {
      if (e.target.name === "kind") { key.value = ""; apply(); }
    });
    apply();
  }

  doc.querySelectorAll("[data-pick]").forEach(function (pick) {
    var rows = Array.prototype.slice.call(pick.querySelectorAll("[data-pick-row]"));
    var filter = pick.querySelector("[data-pick-filter]");
    var count = pick.querySelector("[data-pick-count]");
    var visible = function () { return rows.filter(function (r) { return !r.hidden; }); };
    var update = function () {
      var n = pick.querySelectorAll("input[name=models]:checked").length;
      count.textContent = count.getAttribute("data-tpl").replace("__N__", String(n));
    };
    filter.addEventListener("input", function () {
      var q = filter.value.trim().toLowerCase();
      rows.forEach(function (r) { r.hidden = q !== "" && r.getAttribute("data-text").indexOf(q) < 0; });
    });
    var setAll = function (on) {
      visible().forEach(function (r) { r.querySelector("input").checked = on; });
      update();
    };
    pick.querySelector("[data-pick-all]").addEventListener("click", function () { setAll(true); });
    pick.querySelector("[data-pick-none]").addEventListener("click", function () { setAll(false); });
    pick.addEventListener("change", update);
  });
})();
