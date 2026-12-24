// Applies a saved theme choice before first paint (an external file: the CSP forbids inline scripts).
try {
  var t = localStorage.getItem("theme");
  if (t === "light" || t === "dark" || t === "sunset") document.documentElement.dataset.theme = t;
} catch {
  // storage blocked (private mode, a policy): the default theme it is
}
