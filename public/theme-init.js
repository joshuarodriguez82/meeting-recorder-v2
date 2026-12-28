// Applies the saved appearance before first paint, so a dark screen
// never flashes white while the app loads. A file, not an inline script:
// the webview's policy allows scripts from 'self' only. Does what
// applyTheme() in src/lib/theme.ts does; keep the two in step.
(function () {
  try {
    var raw = localStorage.getItem("mr-theme");
    var t = (raw && JSON.parse(raw)) || {};
    // Nothing saved means light.
    var dark = t.mode === "dark" ||
      (t.mode === "system" &&
       window.matchMedia("(prefers-color-scheme: dark)").matches);
    if (!dark) return;
    document.documentElement.classList.add("dark");
    // This runs in <head>, before there is a <body> to mark. The observer
    // is called as soon as there is, and before anything is painted.
    new MutationObserver(function (_, observer) {
      if (!document.body) return;
      document.body.classList.add("awsui-dark-mode");
      observer.disconnect();
    }).observe(document.documentElement, { childList: true });
  } catch (e) {
    // Nothing saved, or storage blocked: light stands.
  }
})();
