/* Language switch fade: cross-fade the page when #lang-toggle is clicked.
   Intercepts the click in the capture phase, fades the body out, replays the click so the
   page's own handler swaps the text, then fades back in. Pages that swap screenshots with a
   flip animation keep their own animation (it runs on the replayed click). */
(function () {
  var root = document.documentElement;
  if (!root || !document.addEventListener) { return; }
  var style = document.createElement("style");
  style.textContent =
    "body{transition:opacity .22s ease !important}" +
    "html.bt-lang-fade body{opacity:0 !important}";
  (document.head || root).appendChild(style);

  var busy = false, replaying = false, timer = 0;

  document.addEventListener("click", function (e) {
    var t = e.target;
    var btn = t && t.closest ? t.closest("#lang-toggle") : null;
    if (!btn) { return; }
    if (replaying) { return; }
    e.preventDefault();
    e.stopPropagation();
    if (busy) { return; }
    busy = true;
    root.classList.add("bt-lang-fade");
    timer = setTimeout(function () {
      replaying = true;
      try { btn.click(); } finally { replaying = false; }
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          root.classList.remove("bt-lang-fade");
          setTimeout(function () { busy = false; }, 260);
        });
      });
    }, 190);
  }, true);

  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") { return; }
    var btn = e.target && e.target.closest ? e.target.closest("#lang-toggle") : null;
    if (btn && !replaying) { /* keyboard activation fires a click too; let the click handler above run */ }
  });
})();
