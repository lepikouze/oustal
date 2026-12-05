/* Runs before the page is drawn (a small file, not deferred: the CSP allows no inline script). When the "Ask AI"
   panel was open on the previous page of this tab, it opens again on this one (on this page's own place, core 0.5.6):
   the header button is hidden from the first paint (class "askai-open" on <html>); assistant.js then opens the panel
   and keeps the class in step with it.
   Core 0.5.7: on medium widths (1160–1399 px) the open panel folds the sidebar to its rail so that the page keeps
   at least 720 px; "askai-fold" draws the rail from the first paint, unless the person folded it themselves
   (data-rail) or unfolded it again while the panel was open (oustal.askai.side). assistant.js takes over. */
(function () {
  try {
    var d = document.documentElement, scope = d.getAttribute("data-ask-scope"), w = window.innerWidth;
    if (scope && window.sessionStorage.getItem("oustal.askai")) {
      d.classList.add("askai-open");
      if (w >= 1160 && w < 1400 && !d.hasAttribute("data-rail") && !window.sessionStorage.getItem("oustal.askai.side")) {
        d.classList.add("askai-fold");
      }
    }
  } catch (e) { /* storage unavailable: the button shows, as before */ }
})();
