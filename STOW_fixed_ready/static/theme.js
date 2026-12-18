(function () {
  "use strict";

  var STORAGE_KEY = "stow_theme_pref_v1";
  var VALID_PREFS = { system: true, light: true, dark: true };
  var CYCLE_ORDER = ["system", "light", "dark"];
  var LABELS = { system: "System", light: "Light", dark: "Dark" };

  var mediaQuery =
    window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function readPref() {
    try {
      var saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved && VALID_PREFS[saved]) return saved;
    } catch (_e) {
      // Ignore storage restrictions
    }
    return "system";
  }

  function resolveTheme(pref) {
    if (pref === "dark") return "dark";
    if (pref === "light") return "light";
    return mediaQuery && mediaQuery.matches ? "dark" : "light";
  }

  function updateThemeMeta(resolved) {
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", resolved === "dark" ? "#0B1120" : "#0F172A");
    }
  }

  function updateMarkImages(resolved) {
    document.querySelectorAll("img[data-theme-src-dark]").forEach(function (img) {
      var lightSrc = img.getAttribute("data-theme-src-light") || img.getAttribute("src");
      var darkSrc = img.getAttribute("data-theme-src-dark");
      if (resolved === "dark" && darkSrc) {
        if (img.getAttribute("src") !== darkSrc) img.setAttribute("src", darkSrc);
      } else if (lightSrc) {
        if (img.getAttribute("src") !== lightSrc) img.setAttribute("src", lightSrc);
      }
    });
  }

  function syncControls(pref, resolved) {
    document.querySelectorAll("[data-theme-set]").forEach(function (btn) {
      var target = btn.getAttribute("data-theme-set");
      var active = target === pref;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    document.querySelectorAll("[data-theme-cycle]").forEach(function (btn) {
      var label = LABELS[pref] || "System";
      var detail = pref === "system" ? " (" + LABELS[resolved] + ")" : "";
      var labelNode = btn.querySelector("[data-theme-label]");
      if (labelNode) {
        labelNode.textContent = label;
      } else {
        btn.textContent = "Theme: " + label;
      }
      btn.setAttribute("aria-label", "Appearance: " + label + detail + ". Click to switch.");
      btn.setAttribute("title", "Appearance: " + label + detail);
    });
  }

  function applyTheme(pref) {
    var safePref = VALID_PREFS[pref] ? pref : "system";
    var resolved = resolveTheme(safePref);
    var root = document.documentElement;
    root.dataset.theme = resolved;
    root.dataset.themePref = safePref;
    root.style.colorScheme = resolved;
    updateThemeMeta(resolved);
    if (document.readyState !== "loading") {
      updateMarkImages(resolved);
      syncControls(safePref, resolved);
    }
    return resolved;
  }

  function setPreference(pref) {
    var safePref = VALID_PREFS[pref] ? pref : "system";
    try {
      window.localStorage.setItem(STORAGE_KEY, safePref);
    } catch (_e) {
      // Ignore storage restrictions
    }
    applyTheme(safePref);
  }

  function cyclePreference() {
    var current = readPref();
    var idx = CYCLE_ORDER.indexOf(current);
    var next = CYCLE_ORDER[(idx + 1) % CYCLE_ORDER.length];
    setPreference(next);
    return next;
  }

  function bindControls() {
    var pref = readPref();
    var resolved = resolveTheme(pref);
    updateMarkImages(resolved);
    syncControls(pref, resolved);

    document.querySelectorAll("[data-theme-set]").forEach(function (btn) {
      if (btn.dataset.themeBound === "1") return;
      btn.dataset.themeBound = "1";
      btn.addEventListener("click", function () {
        setPreference(btn.getAttribute("data-theme-set") || "system");
      });
    });

    document.querySelectorAll("[data-theme-cycle]").forEach(function (btn) {
      if (btn.dataset.themeBound === "1") return;
      btn.dataset.themeBound = "1";
      btn.addEventListener("click", function () {
        cyclePreference();
      });
    });
  }

  // Apply synchronously before first paint to prevent light/dark flash
  applyTheme(readPref());

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindControls);
  } else {
    bindControls();
  }

  // Live-track OS system appearance changes when set to "system"
  if (mediaQuery) {
    var onMediaChange = function () {
      if (readPref() === "system") {
        applyTheme("system");
      }
    };
    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", onMediaChange);
    } else if (typeof mediaQuery.addListener === "function") {
      mediaQuery.addListener(onMediaChange);
    }
  }

  // Sync theme across open tabs
  window.addEventListener("storage", function (e) {
    if (e.key === STORAGE_KEY) {
      applyTheme(readPref());
    }
  });

  window.STOWTheme = {
    getPreference: readPref,
    getResolved: function () {
      return resolveTheme(readPref());
    },
    setPreference: setPreference,
    cyclePreference: cyclePreference,
    syncUI: bindControls
  };
})();
