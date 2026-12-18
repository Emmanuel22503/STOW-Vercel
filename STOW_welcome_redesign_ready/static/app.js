(function () {
  "use strict";

  const DRAFTS_KEY = "stow_offline_drafts_v1";

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function ghs(num) {
    const n = Number(num || 0);
    return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtQty(num) {
    const n = Number(num || 0);
    return Number.isInteger(n) ? String(n) : n.toLocaleString("en-US", { maximumFractionDigits: 3 });
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {
        // Ignore service worker registration errors in unsupported contexts
      });
    });
  }

  const pageKind = document.body.dataset.page || "";

  // Capture the native installation prompt only on the dedicated installation guide.
  // This prevents a welcome-page navigation from consuming the browser prompt.
  let deferredInstallPrompt = null;
  let isInstalledStandalone =
    (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) ||
    window.navigator.standalone === true;

  window.addEventListener("beforeinstallprompt", function (e) {
    if (pageKind !== "install") return;
    e.preventDefault();
    deferredInstallPrompt = e;
    window.dispatchEvent(new Event("stow:installable"));
  });

  window.addEventListener("appinstalled", function () {
    deferredInstallPrompt = null;
    isInstalledStandalone = true;
    window.dispatchEvent(new Event("stow:installable"));
  });


  function bindPasswordToggles(scope) {
    (scope || document).querySelectorAll(".password-toggle").forEach(function (btn) {
      if (btn.dataset.bound === "1") return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", function () {
        const targetId = btn.dataset.toggleTarget;
        const input = targetId ? document.getElementById(targetId) : null;
        if (!input) return;
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        btn.textContent = showing ? "Show" : "Hide";
        btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
        btn.setAttribute("aria-pressed", showing ? "false" : "true");
      });
    });
  }

  // --- Mobile web installation guide ---
  if (pageKind === "install") {
    const installButton = document.getElementById("btn-install-app");
    const installStatus = document.getElementById("install-app-status");

    function refreshInstallGuide() {
      if (!installButton || !installStatus) return;
      if (isInstalledStandalone) {
        installButton.classList.add("hidden");
        installStatus.textContent = "STOW is already installed on this device. Open it from your home screen to continue.";
        installStatus.classList.remove("hidden");
      } else if (deferredInstallPrompt) {
        installButton.classList.remove("hidden");
        installStatus.textContent = "Your browser can add STOW to the home screen.";
        installStatus.classList.remove("hidden");
      }
    }

    if (installButton) {
      installButton.addEventListener("click", async function () {
        if (!deferredInstallPrompt) return;
        const promptEvent = deferredInstallPrompt;
        deferredInstallPrompt = null;
        try {
          await promptEvent.prompt();
          const choice = await promptEvent.userChoice;
          if (choice && choice.outcome === "accepted") {
            isInstalledStandalone = true;
            refreshInstallGuide();
          }
        } catch (_err) {
          // The browser may dismiss or reject the prompt; manual instructions remain available.
        }
      });
    }
    window.addEventListener("stow:installable", refreshInstallGuide);
    refreshInstallGuide();
  }

  // --- Welcome Page ---
  if (pageKind === "welcome") {
    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;


    function animateCounter(el) {
      if (!el || el.dataset.counted === "1") return;
      el.dataset.counted = "1";
      const target = Number(el.dataset.countTo || 0);
      const prefix = el.dataset.prefix || "";
      const suffix = el.dataset.suffix || "";
      if (reducedMotion || !window.requestAnimationFrame) {
        el.textContent = prefix + target.toLocaleString("en-US") + suffix;
        return;
      }
      const duration = 1200;
      const start = performance.now();
      function frame(now) {
        const p = Math.min((now - start) / duration, 1);
        const eased = 1 - Math.pow(1 - p, 3);
        const val = Math.round(target * eased);
        el.textContent = prefix + val.toLocaleString("en-US") + suffix;
        if (p < 1) {
          window.requestAnimationFrame(frame);
        }
      }
      window.requestAnimationFrame(frame);
    }

    const counters = document.querySelectorAll("[data-count-to]");
    const sections = document.querySelectorAll(".scroll-section");

    if (reducedMotion || !("IntersectionObserver" in window)) {
      sections.forEach(function (sec) {
        sec.classList.add("is-visible");
        sec.classList.remove("is-leaving");
      });
      counters.forEach(animateCounter);
      return;
    }

    const counterObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          animateCounter(entry.target);
          counterObserver.unobserve(entry.target);
        }
      });
    }, { threshold: 0.2 });

    counters.forEach(function (el) {
      counterObserver.observe(el);
    });

    const sectionObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        const el = entry.target;
        if (entry.isIntersecting) {
          el.classList.add("is-visible");
          el.classList.remove("is-leaving");
        } else if (entry.boundingClientRect.top < 0) {
          el.classList.remove("is-visible");
          el.classList.add("is-leaving");
        } else {
          el.classList.remove("is-visible");
          el.classList.remove("is-leaving");
        }
      });
    }, { threshold: [0, 0.12, 0.3], rootMargin: "-40px 0px -40px 0px" });

    sections.forEach(function (sec) {
      sectionObserver.observe(sec);
    });
    return;
  }

  // --- Shared Fetch Helper ---
  async function api(url, opts) {
    const root = document.getElementById("app-root");
    const csrf = root ? root.dataset.csrf || "" : "";
    const options = Object.assign({ method: "GET", headers: {}, credentials: "same-origin" }, opts || {});
    if (options.method !== "GET" && csrf) {
      options.headers["X-CSRF-Token"] = csrf;
    }
    if (options.body && typeof options.body === "object") {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    let res;
    try {
      res = await fetch(url, options);
    } catch (_netErr) {
      const offlineErr = new Error("You are offline. Save a local draft, then open Offline Drafts to synchronize when online.");
      offlineErr.offline = true;
      throw offlineErr;
    }
    const data = await res.json().catch(function () {
      return { detail: "Unexpected server response." };
    });
    if (!res.ok) {
      let msg = "Request failed.";
      if (typeof data.detail === "string" && data.detail) {
        msg = data.detail;
      } else if (Array.isArray(data.detail) && data.detail.length && data.detail[0].msg) {
        msg = data.detail[0].msg;
      } else if (typeof data.error === "string" && data.error) {
        msg = data.error;
      }
      const err = new Error(msg);
      err.status = res.status;
      if (res.status === 503) err.offline = true;
      throw err;
    }
    return data;
  }

  // --- Printable Waybill Page (A4 + 80mm Thermal + QR Code) ---
  if (pageKind === "print") {
    const printBtn = document.getElementById("btn-print-waybill");
    if (printBtn) {
      printBtn.addEventListener("click", function () {
        window.print();
      });
    }
    const btnA4 = document.getElementById("btn-layout-a4");
    const btn80 = document.getElementById("btn-layout-80mm");
    if (btnA4 && btn80) {
      btnA4.addEventListener("click", function () {
        document.body.classList.remove("thermal-80mm");
        btnA4.classList.add("active");
        btn80.classList.remove("active");
      });
      btn80.addEventListener("click", function () {
        document.body.classList.add("thermal-80mm");
        btn80.classList.add("active");
        btnA4.classList.remove("active");
      });
    }

    const sheet = document.getElementById("waybill-sheet");
    const errBox = document.getElementById("waybill-error");
    const match = window.location.pathname.match(/\/waybill\/(\d+)\/print/);
    const params = new URLSearchParams(window.location.search);
    const tid = match ? match[1] : params.get("id");
    if (sheet && tid) {
      api("/api/transfers/" + encodeURIComponent(tid))
        .then(function (t) {
          const receiveUrl = window.location.origin + "/receive?waybill=" + encodeURIComponent(t.waybill_no);
          const qrSvg = window.StowQR && typeof window.StowQR.renderSvg === "function"
            ? window.StowQR.renderSvg(receiveUrl, 100)
            : "";
          const rows = (t.items || t.lines || []).map(function (it) {
            return (
              "<tr>" +
              "<td class='mono'>" + esc(it.sku) + "</td>" +
              "<td>" + esc(it.item_name) + " (" + esc(it.unit || "unit") + ")</td>" +
              "<td class='right mono tabular'>" + esc(t.blinded ? "Blind" : it.sent_qty) + "</td>" +
              "<td class='right mono tabular'>" + esc(it.counted_qty == null ? "______" : it.counted_qty) + "</td>" +
              "</tr>"
            );
          }).join("");

          sheet.innerHTML =
            '<div class="waybill-head">' +
            '<div class="waybill-brand-col">' +
            '<div class="waybill-lockup"><img src="/static/stow_icon_light.svg" width="26" height="26" alt=""><div><div class="brand-mark">STOW WAYBILL</div><div class="muted text-sm">by SALCOM</div></div></div>' +
            '<h1 class="mono waybill-no">' + esc(t.waybill_no) + "</h1>" +
            "</div>" +
            '<div class="waybill-right">' +
            '<div class="handoff-box"><div class="muted text-sm">Handoff code</div><div class="handoff-val mono">' + esc(t.handoff_code || "BLIND") + "</div></div>" +
            (qrSvg ? '<div class="waybill-qr">' + qrSvg + '<div class="muted text-xs">Scan to receive</div></div>' : "") +
            "</div>" +
            "</div>" +
            '<div class="waybill-meta">' +
            '<div><span class="muted">From</span><strong>' + esc(t.origin_name) + "</strong></div>" +
            '<div><span class="muted">To</span><strong>' + esc(t.dest_name) + "</strong></div>" +
            '<div><span class="muted">Status</span><strong>' + esc(t.status) + "</strong></div>" +
            '<div><span class="muted">Dispatched</span><span>' + esc(t.dispatched_at) + "</span></div>" +
            '<div><span class="muted">Driver</span><span>' + esc(t.driver_name || "-") + "</span></div>" +
            '<div><span class="muted">Vehicle</span><span>' + esc(t.vehicle_plate || "-") + "</span></div>" +
            "</div>" +
            '<table class="data-table"><thead><tr><th>SKU</th><th>Item</th><th class="right">Sent</th><th class="right">Count</th></tr></thead><tbody>' +
            rows +
            "</tbody></table>" +
            '<div class="sign-row">' +
            '<div><div class="sign-line"></div><div class="muted text-sm">Dispatched by (' + esc(t.dispatched_by_name) + ")</div></div>" +
            '<div><div class="sign-line"></div><div class="muted text-sm">Driver signature</div></div>' +
            '<div><div class="sign-line"></div><div class="muted text-sm">Received by (blind count)</div></div>' +
            "</div>" +
            '<div class="waybill-footer-brand muted text-sm">Generated by STOW by SALCOM · Verify physical count before signing</div>';
        })
        .catch(function (err) {
          if (err.status === 401) {
            window.location.href = "/login";
            return;
          }
          if (errBox) {
            errBox.textContent = err.message;
            errBox.classList.remove("hidden");
          }
          sheet.innerHTML = "";
        });
    }
    return;
  }

  // --- First-Run Setup Page ---
  if (pageKind === "setup") {
    bindPasswordToggles(document);
    api("/api/setup/status")
      .then(function (st) {
        if (st && st.setup_required === false) {
          window.location.href = "/login";
        }
      })
      .catch(function () {});
    const form = document.getElementById("setup-form");
    const errBox = document.getElementById("setup-error");
    const submitBtn = document.getElementById("btn-setup-submit") || form.querySelector('button[type="submit"]');
    let submitting = false;
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      if (submitting) return;
      errBox.classList.add("hidden");

      const username = (document.getElementById("setup-user").value || "").trim();
      const pin = document.getElementById("setup-pin").value || "";
      const confirmEl = document.getElementById("setup-pin-confirm");
      const pinConfirm = confirmEl ? (confirmEl.value || "") : pin;

      if (/\s/.test(username)) {
        errBox.textContent = "Owner username cannot contain spaces.";
        errBox.classList.remove("hidden");
        return;
      }
      if (pin.length < 8) {
        errBox.textContent = "Use a password of at least 8 characters.";
        errBox.classList.remove("hidden");
        return;
      }
      if (confirmEl && pin !== pinConfirm) {
        errBox.textContent = "Passwords do not match. Re-enter both fields.";
        errBox.classList.remove("hidden");
        return;
      }

      submitting = true;
      const prevLabel = submitBtn ? submitBtn.textContent : "";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Creating workspace...";
      }
      try {
        await api("/api/setup", {
          method: "POST",
          body: {
            business_name: document.getElementById("setup-biz").value,
            main_store_name: document.getElementById("setup-store").value,
            main_store_address: document.getElementById("setup-addr").value,
            owner_name: document.getElementById("setup-owner").value,
            owner_username: username,
            owner_email: (document.getElementById("setup-email") || {}).value || "",
            owner_phone: (document.getElementById("setup-phone") || {}).value || "",
            owner_pin: pin,
            owner_pin_confirm: pinConfirm
          }
        });
        window.location.href = "/app";
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
        submitting = false;
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = prevLabel || "Create workspace & sign in";
        }
      }
    });
    return;
  }

  // --- Login Page ---
  if (pageKind === "login") {
    bindPasswordToggles(document);
    const params = new URLSearchParams(window.location.search);
    const waybillParam = params.get("waybill");

    function redirectAfterAuth(userObj) {
      if (waybillParam) {
        window.location.href = "/receive?waybill=" + encodeURIComponent(waybillParam);
      } else {
        window.location.href = userObj && userObj.role === "branch_manager" ? "/receive" : "/app";
      }
    }

    // If the user already has a valid session, send them straight into STOW.
    api("/api/me")
      .then(function (meData) {
        if (meData && meData.user) {
          redirectAfterAuth(meData.user);
        }
      })
      .catch(function () {});

    api("/api/setup/status")
      .then(function (st) {
        const hint = document.getElementById("login-setup-hint");
        if (hint && st && st.setup_required === true) {
          hint.classList.remove("hidden");
        }
      })
      .catch(function () {});

    const form = document.getElementById("login-form");
    const errBox = document.getElementById("login-error");
    const submitBtn = document.getElementById("btn-login-submit") || form.querySelector('button[type="submit"]');
    let submitting = false;
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      if (submitting) return;
      errBox.classList.add("hidden");
      submitting = true;
      const prevLabel = submitBtn ? submitBtn.textContent : "";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Signing in...";
      }
      try {
        const res = await api("/api/login", {
          method: "POST",
          body: {
            identifier: (document.getElementById("login-user").value || "").trim(),
            password: document.getElementById("login-pin").value
          }
        });
        redirectAfterAuth(res.user);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
        submitting = false;
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = prevLabel || "Sign in";
        }
      }
    });
    return;
  }

  if (pageKind !== "app") {
    return;
  }

  // --- Workspace App ---
  const rootEl = document.getElementById("app-root");
  let role = rootEl.dataset.role || "";
  let currentUser = null;
  const urlParams = new URLSearchParams(window.location.search);
  const initialWaybillParam = urlParams.get("waybill") || "";
  const defaultView =
    window.location.pathname === "/receive" || initialWaybillParam
      ? "transfers"
      : (rootEl.dataset.defaultView || "overview");

  const state = {
    view: defaultView,
    locations: [],
    items: [],
    transfers: [],
    variances: [],
    movements: [],
    selectedTransferId: null,
    stockFilter: "all",
    transferFilter: "all",
    transferQuery: "",
    movementFilter: ""
  };

  const titles = {
    overview: "Overview",
    stock: "Stock",
    transfers: "Transfers",
    movements: "Movements",
    locations: "Locations",
    discrepancies: "Discrepancies",
    drafts: "Offline Drafts",
    team: "Team",
    activity: "Activity"
  };

  // --- Toast Notifications ---
  function showToast(message, kind) {
    const stack = document.getElementById("toast-stack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = "toast " + (kind === "error" ? "toast-error" : kind === "warn" ? "toast-warn" : "toast-ok");
    el.textContent = message;
    stack.appendChild(el);
    window.setTimeout(function () {
      el.classList.add("toast-out");
      window.setTimeout(function () {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 260);
    }, 3400);
  }

  // --- Offline Draft Queue Storage ---
  function getDrafts() {
    const raw = window.localStorage.getItem(DRAFTS_KEY);
    if (!raw) return [];
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (_e) {
      throw new Error("Offline draft storage is unreadable. Do not clear browser data; contact the STOW administrator before continuing.");
    }
    if (!Array.isArray(parsed)) {
      throw new Error("Offline draft storage has an invalid format. Existing data was left untouched.");
    }
    return parsed;
  }

  function setDrafts(list) {
    try {
      window.localStorage.setItem(DRAFTS_KEY, JSON.stringify(list));
      const saved = window.localStorage.getItem(DRAFTS_KEY);
      if (saved !== JSON.stringify(list)) throw new Error("Storage verification failed.");
    } catch (_e) {
      throw new Error("Could not save the offline draft on this device. Browser storage may be disabled or full. The transaction was not saved.");
    }
    updateDraftBadges();
  }

  function addDraft(entry) {
    const list = getDrafts();
    const record = Object.assign({
      id: "draft_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7),
      created_at: new Date().toISOString().replace("T", " ").slice(0, 19)
    }, entry);
    list.unshift(record);
    setDrafts(list);
    return record;
  }

  function removeDraft(id) {
    setDrafts(getDrafts().filter(function (d) { return d.id !== id; }));
  }

  function updateDraftBadges() {
    let count = 0;
    let storageFailed = false;
    try { count = getDrafts().length; } catch (_e) { storageFailed = true; }
    [document.getElementById("nav-drafts-count"), document.getElementById("mnav-drafts-badge")].forEach(function (el) {
      if (!el) return;
      el.textContent = storageFailed ? "!" : String(count);
      el.title = storageFailed ? "Offline draft storage needs attention" : "Pending offline drafts";
      el.classList.toggle("hidden", !storageFailed && count === 0);
    });
  }

  function updateNetworkUI() {
    const isOnline = navigator.onLine !== false;
    const banner = document.getElementById("offline-banner");
    if (banner) banner.classList.toggle("hidden", isOnline);
    const netLabel = document.getElementById("drafts-net-status");
    if (netLabel) {
      netLabel.textContent = isOnline ? "Online — ready to sync" : "Offline — drafts stored on this device";
    }
  }

  window.addEventListener("online", function () {
    updateNetworkUI();
    showToast("Back online. Open Offline Drafts to sync any queued entries.", "ok");
  });
  window.addEventListener("offline", function () {
    updateNetworkUI();
    showToast("Connection lost. You can still save offline drafts.", "warn");
  });
  updateNetworkUI();
  updateDraftBadges();

  // --- Modal Helpers ---
  const modalBackdrop = document.getElementById("modal-backdrop");
  const modalTitle = document.getElementById("modal-title");
  const modalBody = document.getElementById("modal-body");

  function openModal(title, html) {
    modalTitle.textContent = title;
    modalBody.innerHTML = html;
    bindPasswordToggles(modalBody);
    modalBackdrop.classList.remove("hidden");
  }

  function closeModal() {
    modalBackdrop.classList.add("hidden");
    modalBody.innerHTML = "";
  }

  document.getElementById("btn-close-modal").addEventListener("click", closeModal);
  modalBackdrop.addEventListener("click", function (e) {
    if (e.target === modalBackdrop) closeModal();
  });

  document.getElementById("btn-mobile-nav").addEventListener("click", function () {
    rootEl.classList.toggle("rail-open");
  });

  const mnavMore = document.getElementById("mnav-more");
  if (mnavMore) {
    mnavMore.addEventListener("click", function () {
      rootEl.classList.toggle("rail-open");
    });
  }

  const btnChangePassword = document.getElementById("btn-change-password");
  if (btnChangePassword) {
    btnChangePassword.addEventListener("click", function () {
      rootEl.classList.remove("rail-open");
      openModal(
        "Change your password",
        '<form id="cp-form" class="form-stack">' +
        '<div class="field"><label for="cp-current">Current password</label>' +
        '<div class="password-wrap"><input id="cp-current" type="password" required autocomplete="current-password">' +
        '<button type="button" class="password-toggle" data-toggle-target="cp-current" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
        '<div class="field"><label for="cp-new">New password (min 8 chars)</label>' +
        '<div class="password-wrap"><input id="cp-new" type="password" minlength="8" required autocomplete="new-password">' +
        '<button type="button" class="password-toggle" data-toggle-target="cp-new" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
        '<div class="field"><label for="cp-confirm">Confirm new password</label>' +
        '<div class="password-wrap"><input id="cp-confirm" type="password" minlength="8" required autocomplete="new-password">' +
        '<button type="button" class="password-toggle" data-toggle-target="cp-confirm" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
        '<div id="cp-err" class="form-error hidden" role="alert"></div>' +
        '<button id="btn-cp-submit" type="submit" class="btn btn-primary btn-full">Update password</button></form>'
      );
      document.getElementById("cp-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        const eb = document.getElementById("cp-err");
        eb.classList.add("hidden");
        const cur = document.getElementById("cp-current").value;
        const nextPw = document.getElementById("cp-new").value;
        const confirmPw = document.getElementById("cp-confirm").value;
        if (nextPw !== confirmPw) {
          eb.textContent = "New passwords do not match.";
          eb.classList.remove("hidden");
          return;
        }
        const btn = document.getElementById("btn-cp-submit");
        if (btn) { btn.disabled = true; btn.textContent = "Updating..."; }
        try {
          const res = await api("/api/auth/change-password", {
            method: "POST",
            body: { current_password: cur, new_password: nextPw, confirm_password: confirmPw }
          });
          if (res && res.csrf_token) {
            rootEl.dataset.csrf = res.csrf_token;
          }
          closeModal();
          showToast("Your password has been updated.", "ok");
        } catch (err) {
          eb.textContent = err.message;
          eb.classList.remove("hidden");
          if (btn) { btn.disabled = false; btn.textContent = "Update password"; }
        }
      });
    });
  }

  document.getElementById("btn-logout").addEventListener("click", async function () {
    try {
      await api("/api/logout", { method: "POST", body: {} });
    } catch (_err) {
      // Ignore error and redirect to login
    }
    window.location.href = "/login";
  });

  function statusBadge(status) {
    const labelMap = {
      dispatched: "In transit",
      verified: "Verified",
      disputed: "Discrepancy",
      overridden: "Overridden",
      open: "Open",
      resolved: "Resolved",
      stock_in: "Stock-In",
      stock_out: "Stock-Out",
      wastage: "Wastage",
      write_off_loss: "Write-off"
    };
    const cls = "status-" + esc(String(status || "").replace(/_/g, "-"));
    return '<span class="status-pill ' + cls + '">' + esc(labelMap[status] || status) + "</span>";
  }

  async function setView(viewName) {
    state.view = viewName;
    rootEl.classList.remove("rail-open");
    document.getElementById("page-title").textContent = titles[viewName] || "STOW";
    document.querySelectorAll(".view-section").forEach(function (sec) {
      sec.classList.toggle("hidden", sec.id !== "view-" + viewName);
    });
    document.querySelectorAll(".nav-item").forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.nav === viewName);
    });
    document.querySelectorAll(".mnav-btn[data-mnav]").forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.mnav === viewName);
    });
    await refreshCurrentView();
  }

  document.querySelectorAll(".nav-item").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setView(btn.dataset.nav);
    });
  });

  document.querySelectorAll(".mnav-btn[data-mnav]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setView(btn.dataset.mnav);
    });
  });

  document.querySelectorAll("[data-goto]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setView(btn.dataset.goto);
    });
  });


  // --- First-run guided workspace walkthrough ---
  function startWorkspaceTour(user) {
    const identity = String((user && (user.id || user.username || user.full_name)) || role || "workspace").toLowerCase();
    const safeIdentity = identity.replace(/[^a-z0-9_-]/g, "_").slice(0, 80) || "workspace";
    const storageKey = "stow_workspace_tour_v1:" + safeIdentity;
    try {
      if (window.localStorage.getItem(storageKey) === "done") return;
    } catch (_err) {
      // Continue with the tour when browser storage is unavailable; it will not persist a dismissal.
    }

    const tourSteps = [];
    const initialView = state.view;
    const addStep = function (view, title, description) {
      if (!tourSteps.some(function (step) { return step.view === view; })) {
        tourSteps.push({ view: view, title: title, description: description });
      }
    };

    if (role !== "branch_manager") {
      addStep("overview", "Your workspace overview", "Start here for a summary of available stock value, goods in transit, pending transfers and open discrepancies.");
    }
    addStep("stock", "Your stock register", "Manage product records, SKUs, quantities, unit costs and reorder information. Use this area to keep the item catalogue accurate.");
    addStep("transfers", "Transfers between locations", "Create dispatches, follow their waybills and confirm received quantities. Branch receiving is based on physical counts.");
    addStep("movements", "The movement ledger", "Review stock coming in, stock going out and recorded wastage so that movements remain traceable.");
    addStep("drafts", "Offline Drafts", "When internet access drops, save supported entries on this device. Open Offline Drafts and synchronize them manually after reconnecting.");

    if (!tourSteps.length) return;
    let index = 0;
    let activeTarget = null;
    let closed = false;
    rootEl.classList.add("tour-active");
    const backdrop = document.createElement("div");
    backdrop.className = "workspace-tour-backdrop";
    backdrop.id = "workspace-tour";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-labelledby", "workspace-tour-title");
    backdrop.setAttribute("aria-describedby", "workspace-tour-description");
    backdrop.innerHTML =
      '<section class="workspace-tour-card" tabindex="-1">' +
        '<div class="workspace-tour-topline"><span class="workspace-tour-kicker">Your STOW walkthrough</span><button type="button" class="workspace-tour-skip" id="workspace-tour-skip">Skip tour</button></div>' +
        '<div class="workspace-tour-progress" aria-hidden="true"><span id="workspace-tour-progress-fill"></span></div>' +
        '<div class="workspace-tour-step" id="workspace-tour-step"></div>' +
        '<h2 id="workspace-tour-title"></h2>' +
        '<p id="workspace-tour-description"></p>' +
        '<div class="workspace-tour-actions"><button type="button" class="btn btn-secondary btn-sm" id="workspace-tour-back">Back</button><div class="workspace-tour-actions-right"><button type="button" class="btn btn-primary btn-sm" id="workspace-tour-next">Next</button></div></div>' +
      '</section>';
    document.body.appendChild(backdrop);

    const stepLabel = backdrop.querySelector("#workspace-tour-step");
    const titleEl = backdrop.querySelector("#workspace-tour-title");
    const descriptionEl = backdrop.querySelector("#workspace-tour-description");
    const progressFill = backdrop.querySelector("#workspace-tour-progress-fill");
    const backButton = backdrop.querySelector("#workspace-tour-back");
    const nextButton = backdrop.querySelector("#workspace-tour-next");

    function clearHighlight() {
      if (activeTarget) activeTarget.classList.remove("tour-highlight");
      activeTarget = null;
    }

    function finishTour() {
      if (closed) return;
      closed = true;
      clearHighlight();
      try { window.localStorage.setItem(storageKey, "done"); } catch (_err) { /* optional persistence */ }
      backdrop.remove();
      rootEl.classList.remove("tour-active", "rail-open");
      if (state.view !== initialView) setView(initialView);
    }

    async function renderStep() {
      const step = tourSteps[index];
      if (!step) return finishTour();
      await setView(step.view);
      if (closed) return;
      clearHighlight();
      const isMobileLayout = window.matchMedia && window.matchMedia("(max-width: 720px)").matches;
      const mobileTarget = isMobileLayout ? document.querySelector('[data-mnav="' + step.view + '"]') : null;
      if (mobileTarget) {
        activeTarget = mobileTarget;
      } else {
        if (isMobileLayout) rootEl.classList.add("rail-open");
        activeTarget = document.querySelector('[data-nav="' + step.view + '"]');
      }
      if (activeTarget) activeTarget.classList.add("tour-highlight");
      stepLabel.textContent = "STEP " + (index + 1) + " OF " + tourSteps.length;
      titleEl.textContent = step.title;
      descriptionEl.textContent = step.description;
      progressFill.style.width = (((index + 1) / tourSteps.length) * 100) + "%";
      backButton.disabled = index === 0;
      backButton.style.visibility = index === 0 ? "hidden" : "visible";
      nextButton.textContent = index === tourSteps.length - 1 ? "Finish" : "Next";
      backdrop.querySelector(".workspace-tour-card").focus();
    }

    backdrop.querySelector("#workspace-tour-skip").addEventListener("click", finishTour);
    backButton.addEventListener("click", function () {
      if (index > 0) { index -= 1; renderStep(); }
    });
    nextButton.addEventListener("click", function () {
      if (index < tourSteps.length - 1) { index += 1; renderStep(); }
      else finishTour();
    });
    backdrop.addEventListener("keydown", function (event) {
      if (event.key === "Escape") finishTour();
    });
    renderStep();
  }

  async function loadLocations() {
    const res = await api("/api/locations");
    state.locations = res.locations || [];
  }

  async function loadItems(query) {
    const qs = query ? "?q=" + encodeURIComponent(query) : "";
    const res = await api("/api/items" + qs);
    state.items = res.items || [];
  }

  async function loadTransfers() {
    const res = await api("/api/transfers");
    state.transfers = res.transfers || [];
  }

  async function loadMovements(movementType) {
    const qs = movementType ? "?movement_type=" + encodeURIComponent(movementType) : "";
    const res = await api("/api/movements" + qs);
    state.movements = res.movements || [];
  }

  function pctClass(pct) {
    const clamped = Math.max(0, Math.min(100, Math.round(Number(pct || 0) / 5) * 5));
    return "pct-" + clamped;
  }

  // --- Overview ---
  async function loadOverview() {
    const data = await api("/api/overview");
    document.getElementById("kpi-available").textContent = ghs(data.available_value_ghs);
    document.getElementById("kpi-transit").textContent = data.in_transit_value_ghs == null ? "Hidden" : ghs(data.in_transit_value_ghs);
    document.getElementById("kpi-pending").textContent = String(data.pending_transfers || 0);
    document.getElementById("kpi-variances").textContent = String(data.open_variances || 0);

    // Onboarding checklist for owners/dispatchers until initial setup flow is complete
    const obEl = document.getElementById("overview-onboarding");
    const ob = data.onboarding || {};
    const showOnboarding = (role === "owner" || role === "dispatcher") && (!ob.has_branch || !ob.has_items || !ob.has_transfers);
    if (obEl) {
      if (showOnboarding) {
        obEl.classList.remove("hidden");
        obEl.innerHTML =
          '<div class="onboarding-head"><div><h2>Get your workspace running</h2><p class="muted text-sm">Complete these three steps to start tracking transfers across locations.</p></div></div>' +
          '<div class="onboarding-grid">' +
          '<div class="onboarding-step' + (ob.has_branch ? " done" : "") + '"><div class="ob-title">' + (ob.has_branch ? "✓ " : "1. ") + 'Add a branch</div><p class="muted text-sm">Create your first shop or outlet alongside Main Store.</p>' + (!ob.has_branch && role === "owner" ? '<button type="button" class="btn btn-secondary btn-sm" id="ob-add-loc">Add branch</button>' : '') + '</div>' +
          '<div class="onboarding-step' + (ob.has_items ? " done" : "") + '"><div class="ob-title">' + (ob.has_items ? "✓ " : "2. ") + 'Add or import stock</div><p class="muted text-sm">Enter SKUs, unit costs, and opening quantities.</p>' + (!ob.has_items ? '<button type="button" class="btn btn-secondary btn-sm" id="ob-add-item">Add first item</button>' : '') + '</div>' +
          '<div class="onboarding-step' + (ob.has_transfers ? " done" : "") + '"><div class="ob-title">' + (ob.has_transfers ? "✓ " : "3. ") + 'Dispatch a transfer</div><p class="muted text-sm">Send stock out and print a 6-character QR waybill.</p>' + (!ob.has_transfers ? '<button type="button" class="btn btn-primary btn-sm" id="ob-add-tr">New transfer</button>' : '') + '</div>' +
          "</div>";
        const bLoc = document.getElementById("ob-add-loc");
        if (bLoc) bLoc.addEventListener("click", function () { openLocationModal(); });
        const bItem = document.getElementById("ob-add-item");
        if (bItem) bItem.addEventListener("click", function () { openItemModal(null); });
        const bTr = document.getElementById("ob-add-tr");
        if (bTr) bTr.addEventListener("click", function () { openTransferModal(); });
      } else {
        obEl.classList.add("hidden");
      }
    }

    // Secondary operational strip: Today's Stock-Out/Wastage & Expiry warnings
    const secStrip = document.getElementById("overview-secondary-strip");
    if (secStrip) {
      const todayOut = Number(data.today_stock_out_value_ghs || 0);
      const expSoon = Number(data.expiring_soon_count || 0);
      const expCount = Number(data.expired_count || 0);
      secStrip.classList.remove("hidden");
      secStrip.innerHTML =
        '<button type="button" class="sec-metric" id="sec-btn-movements"><span class="muted text-sm">Today stock-out &amp; wastage</span><strong class="mono tabular">GHS ' + esc(ghs(todayOut)) + "</strong></button>" +
        '<button type="button" class="sec-metric' + (expSoon > 0 ? " warn" : "") + '" id="sec-btn-expsoon"><span class="muted text-sm">Expiring within 30 days</span><strong class="mono tabular">' + esc(expSoon) + " SKU" + (expSoon === 1 ? "" : "s") + "</strong></button>" +
        '<button type="button" class="sec-metric' + (expCount > 0 ? " danger" : "") + '" id="sec-btn-expired"><span class="muted text-sm">Expired items</span><strong class="mono tabular">' + esc(expCount) + " SKU" + (expCount === 1 ? "" : "s") + "</strong></button>";
      document.getElementById("sec-btn-movements").addEventListener("click", function () { setView("movements"); });
      document.getElementById("sec-btn-expsoon").addEventListener("click", function () {
        state.stockFilter = "expiring";
        syncStockFilterButtons();
        setView("stock");
      });
      document.getElementById("sec-btn-expired").addEventListener("click", function () {
        state.stockFilter = "expiring";
        syncStockFilterButtons();
        setView("stock");
      });
    }

    const availVal = Number(data.available_value_ghs || 0);
    const transitVal = Number(data.in_transit_value_ghs || 0);
    const totalCap = availVal + transitVal;
    const availPct = totalCap > 0 ? Math.round((availVal / totalCap) * 100) : 100;
    const transitPct = totalCap > 0 ? 100 - availPct : 0;
    const capEl = document.getElementById("overview-capital-bar");
    if (capEl) {
      capEl.innerHTML =
        '<div class="capital-head"><h2>Stock capital distribution</h2><span class="mono tabular"><strong>GHS ' +
        esc(ghs(totalCap)) +
        "</strong></span></div>" +
        '<div class="capital-track"><div class="seg-avail ' + pctClass(availPct) + '"></div><div class="seg-transit ' + pctClass(transitPct) + '"></div></div>' +
        '<div class="capital-legend">' +
        '<span class="legend-item"><span class="status-dot dot-avail"></span>Available: ' + esc(ghs(availVal)) + "</span>" +
        (data.in_transit_value_ghs == null ? "" : '<span class="legend-item"><span class="status-dot dot-transit"></span>In transit: ' + esc(ghs(transitVal)) + "</span>") +
        "</div>";
    }

    await Promise.all([loadTransfers(), loadItems("")]);
    const recent = state.transfers.slice(0, 5);
    const recentEl = document.getElementById("overview-transfers");
    if (!recent.length) {
      recentEl.innerHTML = '<div class="empty-state">No transfers yet.</div>';
    } else {
      recentEl.innerHTML =
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>Waybill</th><th>Route</th><th class="right">Value</th><th class="right">Status</th></tr></thead><tbody>' +
        recent.map(function (t) {
          const valStr = t.blinded ? "Pending count" : ghs(t.total_value_ghs);
          return (
            "<tr class='clickable' data-ov-tid='" + esc(t.id) + "'><td class='mono'>" + esc(t.waybill_no) + "</td>" +
            "<td>" + esc(t.origin_name) + " → " + esc(t.dest_name) + "</td>" +
            "<td class='right mono tabular'>" + esc(valStr) + "</td>" +
            "<td class='right'>" + statusBadge(t.status) + "</td></tr>"
          );
        }).join("") +
        "</tbody></table></div>";
      recentEl.querySelectorAll("tr[data-ov-tid]").forEach(function (tr) {
        tr.addEventListener("click", async function () {
          state.selectedTransferId = tr.dataset.ovTid;
          await setView("transfers");
          await openTransferDrawer(tr.dataset.ovTid);
        });
      });
    }

    const alertItems = state.items.filter(function (i) {
      return i.low_stock || i.expiry_status === "expired" || i.expiry_status === "expiring_soon";
    }).slice(0, 8);
    const lowEl = document.getElementById("overview-lowstock");
    if (!alertItems.length) {
      lowEl.innerHTML = '<div class="empty-state">No low stock or expiry alerts.</div>';
    } else {
      lowEl.innerHTML =
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>SKU</th><th>Item</th><th class="right">Available</th><th>Alert</th></tr></thead><tbody>' +
        alertItems.map(function (it) {
          const flags = [];
          if (it.low_stock) flags.push('<span class="status-pill status-low">Low stock</span>');
          if (it.expiry_status === "expired") flags.push('<span class="status-pill status-expired">Expired (' + esc(it.expiry_date) + ')</span>');
          else if (it.expiry_status === "expiring_soon") flags.push('<span class="status-pill status-expiring">Exp ' + esc(it.expiry_date) + '</span>');
          return (
            "<tr><td class='mono'>" + esc(it.sku) + "</td>" +
            "<td>" + esc(it.name) + "</td>" +
            "<td class='right mono tabular'>" + esc(fmtQty(it.total_available)) + " " + esc(it.unit) + "</td>" +
            "<td class='flag-cell'>" + flags.join(" ") + "</td></tr>"
          );
        }).join("") +
        "</tbody></table></div>";
    }
  }

  // --- Stock View ---
  function syncStockFilterButtons() {
    document.querySelectorAll("#stock-filter-bar .seg-btn").forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.stockFilter === state.stockFilter);
    });
  }

  document.querySelectorAll("#stock-filter-bar .seg-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.stockFilter = btn.dataset.stockFilter || "all";
      syncStockFilterButtons();
      renderStockTable();
    });
  });

  function renderStockTable() {
    const wrap = document.getElementById("stock-table-wrap");
    const filtered = state.items.filter(function (it) {
      if (state.stockFilter === "low") return Boolean(it.low_stock);
      if (state.stockFilter === "expiring") return it.expiry_status === "expired" || it.expiry_status === "expiring_soon";
      return true;
    });

    if (!filtered.length) {
      wrap.innerHTML = '<div class="empty-state">No matching items found.</div>';
      return;
    }
    const canEdit = role === "owner" || role === "dispatcher";
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr>' +
      '<th>SKU</th><th>Item &amp; Batch</th><th>Category</th><th class="right">Unit cost</th><th class="right">Available</th><th class="right">In transit</th><th class="right">Total value</th><th>Status</th>' +
      (canEdit ? '<th class="right">Actions</th>' : '') +
      '</tr></thead><tbody>' +
      filtered.map(function (it) {
        const badges = [];
        if (it.low_stock) {
          badges.push('<span class="status-pill status-low">Low stock</span>');
        } else {
          badges.push('<span class="status-pill status-ok">In stock</span>');
        }
        if (it.expiry_status === "expired") {
          badges.push('<span class="status-pill status-expired">Expired</span>');
        } else if (it.expiry_status === "expiring_soon") {
          badges.push('<span class="status-pill status-expiring">Exp ' + esc(it.days_to_expiry) + 'd</span>');
        }
        const metaParts = [];
        if (it.batch_no) metaParts.push("Batch: " + esc(it.batch_no));
        if (it.expiry_date) metaParts.push("Exp: " + esc(it.expiry_date));
        return (
          "<tr>" +
          "<td class='mono'>" + esc(it.sku) + "</td>" +
          "<td><strong>" + esc(it.name) + "</strong>" + (metaParts.length ? "<div class='muted text-sm mono'>" + metaParts.join(" · ") + "</div>" : "") + "</td>" +
          "<td>" + esc(it.category || "-") + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(it.unit_cost_ghs)) + "</td>" +
          "<td class='right mono tabular'>" + esc(fmtQty(it.total_available)) + " " + esc(it.unit) + "</td>" +
          "<td class='right mono tabular'>" + esc(it.total_in_transit == null ? "-" : fmtQty(it.total_in_transit)) + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(it.total_value_ghs)) + "</td>" +
          "<td class='flag-cell'>" + badges.join(" ") + "</td>" +
          (canEdit ? "<td class='right'><button type='button' class='btn btn-secondary btn-sm btn-edit-item' data-id='" + esc(it.id) + "'>Edit</button></td>" : "") +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-edit-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const found = state.items.find(function (x) { return String(x.id) === String(btn.dataset.id); });
        if (found) openItemModal(found);
      });
    });
  }

  // --- Transfers & Blind Receiving View ---
  const trSearchInput = document.getElementById("transfers-search");
  if (trSearchInput) {
    trSearchInput.addEventListener("input", function () {
      state.transferQuery = (trSearchInput.value || "").trim().toLowerCase();
      renderTransfersTable();
    });
  }

  document.querySelectorAll("#transfers-filter-bar .seg-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.transferFilter = btn.dataset.trFilter || "all";
      document.querySelectorAll("#transfers-filter-bar .seg-btn").forEach(function (b) {
        b.classList.toggle("active", b === btn);
      });
      renderTransfersTable();
    });
  });

  function renderTransfersTable() {
    const wrap = document.getElementById("transfers-table-wrap");
    const splitEl = document.querySelector("#view-transfers .split-layout");
    const drawer = document.getElementById("transfer-drawer");
    const countLabel = document.getElementById("transfers-count-label");

    const filtered = state.transfers.filter(function (t) {
      if (state.transferFilter !== "all" && t.status !== state.transferFilter) return false;
      if (state.transferQuery) {
        const hay = [t.waybill_no, t.origin_name, t.dest_name, t.driver_name, t.vehicle_plate].join(" ").toLowerCase();
        if (!hay.includes(state.transferQuery)) return false;
      }
      return true;
    });

    if (countLabel) {
      countLabel.textContent = filtered.length + " transfer" + (filtered.length === 1 ? "" : "s");
    }

    if (!filtered.length) {
      if (!state.selectedTransferId) {
        splitEl.classList.add("drawer-closed");
        drawer.classList.add("hidden");
      }
      wrap.innerHTML = '<div class="empty-state">No transfers match the current filter.</div>';
      return;
    }

    if (!state.selectedTransferId) {
      splitEl.classList.add("drawer-closed");
      drawer.classList.add("hidden");
    }

    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Waybill</th><th>Route</th><th>Dispatched</th><th class="right">Value</th><th class="right">Status</th></tr></thead><tbody>' +
      filtered.map(function (t) {
        const valText = t.blinded ? "Enter count" : ghs(t.total_value_ghs);
        const selCls = String(t.id) === String(state.selectedTransferId) ? "clickable selected" : "clickable";
        return (
          '<tr class="' + selCls + '" data-tid="' + esc(t.id) + '">' +
          '<td class="mono">' + esc(t.waybill_no) + "</td>" +
          "<td>" + esc(t.origin_name) + " → " + esc(t.dest_name) + "</td>" +
          '<td class="muted text-sm">' + esc(t.dispatched_at) + "</td>" +
          '<td class="right mono tabular">' + esc(valText) + "</td>" +
          '<td class="right">' + statusBadge(t.status) + "</td>" +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll("tr[data-tid]").forEach(function (tr) {
      tr.addEventListener("click", function () {
        openTransferDrawer(tr.dataset.tid);
      });
    });
  }

  async function renderTransfersView() {
    await loadTransfers();
    renderTransfersTable();
    if (initialWaybillParam && !state.selectedTransferId) {
      const matched = state.transfers.find(function (t) {
        return String(t.waybill_no).toLowerCase() === initialWaybillParam.toLowerCase();
      });
      if (matched) {
        await openTransferDrawer(matched.id);
      }
    }
  }

  function renderResolutionChoices(prefix) {
    return (
      '<div class="resolution-group" role="radiogroup" aria-label="Discrepancy resolution action">' +
      '<label class="resolution-choice">' +
      '<input type="radio" name="' + prefix + '-action" value="write_off_loss" checked>' +
      '<div><strong>Write-off shrinkage loss</strong><div class="muted text-sm">Credit branch with actual physical count, log shortage as loss in Movements, and close transfer.</div></div>' +
      "</label>" +
      '<label class="resolution-choice">' +
      '<input type="radio" name="' + prefix + '-action" value="recount_requested">' +
      '<div><strong>Require blind recount</strong><div class="muted text-sm">Reset counts, reverse partial credits, issue a new 6-character handoff code, and reopen transfer.</div></div>' +
      "</label>" +
      "</div>"
    );
  }

  async function openTransferDrawer(transferId) {
    state.selectedTransferId = transferId;
    const splitEl = document.querySelector("#view-transfers .split-layout");
    const drawer = document.getElementById("transfer-drawer");
    splitEl.classList.remove("drawer-closed");
    drawer.classList.remove("hidden");

    const t = await api("/api/transfers/" + encodeURIComponent(transferId));
    document.getElementById("drawer-waybill").textContent = t.waybill_no;
    document.getElementById("drawer-route").textContent = t.origin_name + " → " + t.dest_name;

    const body = document.getElementById("drawer-content");
    const canReceive = t.status === "dispatched" && (role === "branch_manager" || role === "owner");
    const showExpected = !t.blinded;

    const s1 = '<div class="step-chip done">1. Dispatched</div>';
    const s2 = t.status === "dispatched" ? '<div class="step-chip active">2. Blind count</div>' : '<div class="step-chip done">2. Counted</div>';
    const s3 = t.status === "verified"
      ? '<div class="step-chip done">3. Verified</div>'
      : t.status === "disputed"
        ? '<div class="step-chip warn">3. Discrepancy</div>'
        : t.status === "overridden"
          ? '<div class="step-chip done">3. Write-off closed</div>'
          : '<div class="step-chip">3. Final</div>';

    let html =
      '<div class="stepper-3">' + s1 + s2 + s3 + "</div>" +
      (!t.blinded && t.handoff_code
        ? '<div class="handoff-strip"><span class="muted">Waybill handoff code</span><strong class="mono">' + esc(t.handoff_code) + "</strong></div>"
        : "") +
      '<div class="meta-list">' +
      "<div><dt>Status</dt><dd>" + statusBadge(t.status) + "</dd></div>" +
      "<div><dt>Driver</dt><dd>" + esc(t.driver_name || "-") + " " + esc(t.vehicle_plate || "") + "</dd></div>" +
      "<div><dt>Dispatched by</dt><dd>" + esc(t.dispatched_by_name) + "</dd></div>" +
      (t.received_by_name ? "<div><dt>Counted by</dt><dd>" + esc(t.received_by_name) + "</dd></div>" : "") +
      "</div>";

    if (canReceive) {
      html +=
        '<form id="receive-form" class="form-stack">' +
        '<div class="notice-box">Count each item physically before submitting. Enter the 6-character handoff code from the printed waybill.</div>' +
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th>' +
        (showExpected ? '<th class="right">Sent</th>' : '') +
        '<th class="right">Counted</th></tr></thead><tbody>' +
        t.items.map(function (it) {
          return (
            "<tr>" +
            "<td><div class='mono'>" + esc(it.sku) + "</div><div class='muted text-sm'>" + esc(it.item_name) + " (" + esc(it.unit) + ")</div></td>" +
            (showExpected ? "<td class='right mono tabular'>" + esc(fmtQty(it.sent_qty)) + "</td>" : "") +
            "<td class='right'><input type='number' inputmode='decimal' step='any' min='0' required class='count-input mono right' data-item-id='" + esc(it.item_id) + "' placeholder='0'></td>" +
            "</tr>"
          );
        }).join("") +
        "</tbody></table></div>" +
        '<div class="field"><label for="receive-handoff">6-character waybill handoff code</label><input id="receive-handoff" class="mono upper-input" type="text" required autocomplete="off" placeholder="e.g. 7K9M2P"></div>' +
        '<div id="receive-error" class="form-error hidden" role="alert"></div>' +
        '<div class="btn-stack">' +
        '<button type="submit" class="btn btn-primary btn-full btn-touch">Submit physical count</button>' +
        '<button type="button" id="btn-draft-receive" class="btn btn-secondary btn-full">Save count as offline draft</button>' +
        "</div>" +
        "</form>";
    } else {
      html +=
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th>' +
        (showExpected ? '<th class="right">Sent</th>' : '') +
        '<th class="right">Counted</th>' +
        (t.status !== "dispatched" ? '<th class="right">Diff</th>' : '') +
        "</tr></thead><tbody>" +
        t.items.map(function (it) {
          const counted = it.counted_qty == null ? "-" : fmtQty(it.counted_qty);
          const diff = it.variance_qty == null ? "-" : fmtQty(it.variance_qty);
          return (
            "<tr>" +
            "<td><div class='mono'>" + esc(it.sku) + "</div><div class='muted text-sm'>" + esc(it.item_name) + "</div></td>" +
            (showExpected ? "<td class='right mono tabular'>" + esc(fmtQty(it.sent_qty)) + "</td>" : "") +
            "<td class='right mono tabular'>" + esc(counted) + "</td>" +
            (t.status !== "dispatched" ? "<td class='right mono tabular'>" + esc(diff) + "</td>" : "") +
            "</tr>"
          );
        }).join("") +
        "</tbody></table></div>";
    }

    if (t.status === "disputed" && role === "owner" && t.variance_id) {
      html +=
        '<form id="drawer-override-form" class="form-stack">' +
        '<div class="form-error">Discrepancy recorded: GHS ' + esc(ghs(t.total_loss_ghs)) + "</div>" +
        renderResolutionChoices("dr") +
        '<div class="field"><label for="override-reason">Written reason</label><input id="override-reason" type="text" required placeholder="Explain variance or recount instruction"></div>' +
        '<div id="drawer-override-error" class="form-error hidden" role="alert"></div>' +
        '<button type="submit" class="btn btn-danger btn-full">Apply resolution</button>' +
        "</form>";
    } else if (t.status === "overridden") {
      html += '<div class="notice-box">Resolved by Owner (' + esc(t.overridden_by_name || "") + "): " + esc(t.override_reason || "") + "</div>";
    }

    if (!t.blinded) {
      html += '<a class="btn btn-secondary btn-full" href="/waybill/' + esc(t.id) + '/print" target="_blank" rel="noopener">Print waybill (A4 / 80mm QR)</a>';
    }
    body.innerHTML = html;

    const rForm = document.getElementById("receive-form");
    if (rForm) {
      function collectReceivePayload() {
        const counts = {};
        rForm.querySelectorAll(".count-input").forEach(function (inp) {
          counts[inp.dataset.itemId] = inp.value;
        });
        return {
          handoff_code: (document.getElementById("receive-handoff").value || "").trim().toUpperCase(),
          counts: counts
        };
      }

      rForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        const errBox = document.getElementById("receive-error");
        errBox.classList.add("hidden");
        const payload = collectReceivePayload();
        try {
          const res = await api("/api/transfers/" + encodeURIComponent(t.id) + "/receive", {
            method: "POST",
            body: payload
          });
          showToast(
            res.status === "verified" ? "Transfer verified and credited to branch." : "Discrepancy flagged for owner review.",
            res.status === "verified" ? "ok" : "warn"
          );
          await renderTransfersView();
          await openTransferDrawer(t.id);
        } catch (err) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      });

      const draftRecBtn = document.getElementById("btn-draft-receive");
      if (draftRecBtn) {
        draftRecBtn.addEventListener("click", function () {
          const payload = collectReceivePayload();
          if (!payload.handoff_code) {
            const errBox = document.getElementById("receive-error");
            errBox.textContent = "Enter the 6-character handoff code before saving a draft.";
            errBox.classList.remove("hidden");
            return;
          }
          try { addDraft({
            kind: "receive_count",
            endpoint: "/api/transfers/" + encodeURIComponent(t.id) + "/receive",
            summary: "Blind count for " + t.waybill_no + " (" + t.origin_name + " → " + t.dest_name + ")",
            payload: payload
          }); } catch (err) {
            const errBox = document.getElementById("receive-error");
            errBox.textContent = err.message;
            errBox.classList.remove("hidden");
            return;
          }
          showToast("Physical count saved to Offline Draft Queue.", "ok");
        });
      }
    }

    const oForm = document.getElementById("drawer-override-form");
    if (oForm) {
      oForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        const errBox = document.getElementById("drawer-override-error");
        errBox.classList.add("hidden");
        const picked = oForm.querySelector('input[name="dr-action"]:checked');
        const action = picked ? picked.value : "write_off_loss";
        try {
          const res = await api("/api/variances/" + encodeURIComponent(t.variance_id) + "/resolve", {
            method: "POST",
            body: {
              action: action,
              reason: document.getElementById("override-reason").value
            }
          });
          if (res.action === "recount_requested") {
            showToast("Recount opened. New handoff code: " + res.new_handoff_code, "ok");
          } else {
            showToast("Shrinkage loss written off and actual count credited.", "ok");
          }
          await renderTransfersView();
          await openTransferDrawer(t.id);
        } catch (err) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      });
    }
  }

  document.getElementById("btn-close-drawer").addEventListener("click", function () {
    state.selectedTransferId = null;
    document.getElementById("transfer-drawer").classList.add("hidden");
    document.querySelector("#view-transfers .split-layout").classList.add("drawer-closed");
  });

  // --- Movements Ledger View ---
  document.querySelectorAll("#movements-filter-bar .seg-btn").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      state.movementFilter = btn.dataset.mvFilter || "";
      document.querySelectorAll("#movements-filter-bar .seg-btn").forEach(function (b) {
        b.classList.toggle("active", b === btn);
      });
      await renderMovementsView();
    });
  });

  async function renderMovementsView() {
    await loadMovements(state.movementFilter);
    const wrap = document.getElementById("movements-table-wrap");
    if (!state.movements.length) {
      wrap.innerHTML = '<div class="empty-state">No stock movements recorded yet.</div>';
      return;
    }
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Time</th><th>Type</th><th>Item</th><th>Location</th><th class="right">Qty</th><th class="right">Value (GHS)</th><th>Actor &amp; Note</th></tr></thead><tbody>' +
      state.movements.map(function (m) {
        const isIn = m.movement_type === "stock_in";
        const signedQty = (isIn ? "+" : "-") + fmtQty(m.quantity);
        return (
          "<tr>" +
          "<td class='mono text-sm muted'>" + esc(m.created_at) + "</td>" +
          "<td>" + statusBadge(m.movement_type) + "</td>" +
          "<td><div class='mono'>" + esc(m.sku) + "</div><div class='muted text-sm'>" + esc(m.item_name) + "</div></td>" +
          "<td>" + esc(m.location_name) + "</td>" +
          "<td class='right mono tabular " + (isIn ? "qty-pos" : "qty-neg") + "'>" + esc(signedQty) + " " + esc(m.unit) + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(m.total_value_ghs)) + "</td>" +
          "<td class='text-sm'><strong>" + esc(m.actor_name) + "</strong>" + (m.note ? "<div class='muted'>" + esc(m.note) + "</div>" : "") + "</td>" +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";
  }

  // --- Locations View ---
  async function renderLocationsView() {
    await loadLocations();
    const grid = document.getElementById("locations-grid");
    if (!state.locations.length) {
      grid.innerHTML = '<div class="empty-state">No locations configured.</div>';
      return;
    }
    grid.innerHTML = state.locations.map(function (loc) {
      const badge = loc.is_main
        ? '<span class="status-pill status-neutral">Main store</span>'
        : '<span class="status-pill status-neutral">Branch</span>';
      const av = Number(loc.available_value_ghs || 0);
      const tr = Number(loc.in_transit_value_ghs || 0);
      const tot = av + tr;
      const avPct = tot > 0 ? Math.round((av / tot) * 100) : 100;
      const trPct = tot > 0 ? 100 - avPct : 0;
      const iconSvg = loc.is_main
        ? '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M2 6L8 2.5L14 6V13.5H2V6Z"/><path d="M6 13.5V9H10V13.5"/></svg>'
        : '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M8 14S3 9.8 3 6.2A5 5 0 0 1 13 6.2C13 9.8 8 14 8 14Z"/><circle cx="8" cy="6.2" r="1.6"/></svg>';
      return (
        '<article class="loc-card">' +
        '<div class="loc-head"><div class="loc-id-row"><div class="loc-icon-tile' + (loc.is_main ? "" : " branch") + '">' + iconSvg + '</div><div><h3>' + esc(loc.name) + '</h3><div class="muted text-sm">' + esc(loc.address || "No address") + "</div></div></div>" + badge + "</div>" +
        '<div class="muted text-sm">Manager: ' + esc(loc.manager_name || "-") + " · " + esc(loc.sku_count || 0) + " SKUs</div>" +
        '<div class="loc-progress"><div class="seg-avail ' + pctClass(avPct) + '"></div><div class="seg-transit ' + pctClass(trPct) + '"></div></div>' +
        '<div class="loc-stats"><span>Available: <strong class="mono tabular">' + esc(ghs(av)) + '</strong></span><span class="muted">In transit: ' + esc(loc.in_transit_value_ghs == null ? "Hidden" : ghs(tr)) + "</span></div>" +
        "</article>"
      );
    }).join("");
  }

  // --- Discrepancies View ---
  async function renderVariancesView() {
    const res = await api("/api/variances");
    state.variances = res.variances || [];
    const wrap = document.getElementById("variances-table-wrap");
    if (!state.variances.length) {
      wrap.innerHTML = '<div class="empty-state">No discrepancies recorded.</div>';
      return;
    }
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Waybill</th><th>Route</th><th class="right">Variance (GHS)</th><th>Status</th><th>Resolution</th>' +
      (role === "owner" ? '<th class="right">Action</th>' : '') +
      "</tr></thead><tbody>" +
      state.variances.map(function (v) {
        const resLabel = v.resolution_action === "recount_requested"
          ? "Recount requested"
          : v.resolution_action === "write_off_loss"
            ? "Shrinkage written off"
            : "";
        return (
          "<tr>" +
          "<td class='mono'>" + esc(v.waybill_no) + "</td>" +
          "<td>" + esc(v.origin_name) + " → " + esc(v.dest_name) + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(v.total_loss_ghs)) + "</td>" +
          "<td>" + statusBadge(v.status) + "</td>" +
          "<td class='text-sm muted'>" + (resLabel ? "<strong>" + esc(resLabel) + ":</strong> " : "") + esc(v.override_reason || "-") + "</td>" +
          (role === "owner" ? "<td class='right'>" + (v.status === "open" ? "<button type='button' class='btn btn-secondary btn-sm btn-resolve-var' data-vid='" + esc(v.id) + "'>Resolve</button>" : "-") + "</td>" : "") +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-resolve-var").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openModal(
          "Resolve transfer discrepancy",
          '<form id="modal-override-form" class="form-stack">' +
          renderResolutionChoices("mo") +
          '<div class="field"><label for="m-ov-reason">Written reason</label><input id="m-ov-reason" type="text" required placeholder="Explain cause of difference or recount instructions"></div>' +
          '<div id="m-ov-err" class="form-error hidden"></div>' +
          '<button type="submit" class="btn btn-danger btn-full">Apply resolution</button></form>'
        );
        document.getElementById("modal-override-form").addEventListener("submit", async function (e) {
          e.preventDefault();
          const picked = document.querySelector('#modal-override-form input[name="mo-action"]:checked');
          const action = picked ? picked.value : "write_off_loss";
          try {
            const res = await api("/api/variances/" + encodeURIComponent(btn.dataset.vid) + "/resolve", {
              method: "POST",
              body: {
                action: action,
                reason: document.getElementById("m-ov-reason").value
              }
            });
            closeModal();
            if (res.action === "recount_requested") {
              showToast("Recount opened. New 6-char handoff code: " + res.new_handoff_code, "ok");
            } else {
              showToast("Shrinkage loss written off and actual count credited.", "ok");
            }
            await renderVariancesView();
          } catch (err) {
            const eb = document.getElementById("m-ov-err");
            eb.textContent = err.message;
            eb.classList.remove("hidden");
          }
        });
      });
    });
  }

  // --- Offline Draft Queue View ---
  function renderDraftsView() {
    updateNetworkUI();
    const wrap = document.getElementById("drafts-table-wrap");
    const errBox = document.getElementById("drafts-error");
    if (errBox) errBox.classList.add("hidden");
    let drafts;
    try { drafts = getDrafts(); } catch (err) {
      wrap.innerHTML = '<div class="empty-state" role="alert">' + esc(err.message) + '</div>';
      if (errBox) { errBox.textContent = err.message; errBox.classList.remove("hidden"); }
      return;
    }

    if (!drafts.length) {
      wrap.innerHTML = '<div class="empty-state">No offline drafts queued on this device. When your internet drops, you can save Stock-In, Stock-Out, or Physical Count entries here and sync them later.</div>';
      return;
    }

    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Saved</th><th>Type</th><th>Summary</th><th class="right">Actions</th></tr></thead><tbody>' +
      drafts.map(function (d) {
        const typeLbl = d.kind === "receive_count" ? "Blind Count" : d.kind === "stock_out" ? "Stock-Out" : "Stock-In";
        return (
          "<tr>" +
          "<td class='mono text-sm muted'>" + esc(d.created_at) + "</td>" +
          "<td><span class='status-pill status-neutral'>" + esc(typeLbl) + "</span></td>" +
          "<td>" + esc(d.summary) + "</td>" +
          "<td class='right'><div class='inline-actions'>" +
          "<button type='button' class='btn btn-primary btn-sm btn-sync-draft' data-did='" + esc(d.id) + "'>Sync now</button>" +
          "<button type='button' class='btn btn-secondary btn-sm btn-del-draft' data-did='" + esc(d.id) + "'>Discard</button>" +
          "</div></td>" +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-sync-draft").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        await syncSingleDraft(btn.dataset.did);
      });
    });
    wrap.querySelectorAll(".btn-del-draft").forEach(function (btn) {
      btn.addEventListener("click", function () {
        removeDraft(btn.dataset.did);
        showToast("Draft discarded.", "ok");
        renderDraftsView();
      });
    });
  }

  async function syncSingleDraft(draftId) {
    const errBox = document.getElementById("drafts-error");
    if (errBox) errBox.classList.add("hidden");
    let draft;
    try { draft = getDrafts().find(function (d) { return d.id === draftId; }); }
    catch (err) { if (errBox) { errBox.textContent = err.message; errBox.classList.remove("hidden"); } return; }
    if (!draft) return;
    try {
      await api(draft.endpoint, { method: "POST", body: draft.payload, headers: { "Idempotency-Key": draft.id } });
      removeDraft(draft.id);
      showToast("Draft synced: " + draft.summary, "ok");
      renderDraftsView();
    } catch (err) {
      if (errBox) {
        errBox.textContent = "Could not sync (" + draft.summary + "): " + err.message;
        errBox.classList.remove("hidden");
      }
    }
  }

  const btnSyncAll = document.getElementById("btn-sync-all-drafts");
  if (btnSyncAll) {
    btnSyncAll.addEventListener("click", async function () {
      const errBox = document.getElementById("drafts-error");
      if (errBox) errBox.classList.add("hidden");
      let list;
      try { list = getDrafts().slice().reverse(); } catch (err) {
        if (errBox) { errBox.textContent = err.message; errBox.classList.remove("hidden"); }
        return;
      }
      if (!list.length) {
        showToast("No pending drafts to sync.", "ok");
        return;
      }
      let synced = 0;
      for (let i = 0; i < list.length; i++) {
        const d = list[i];
        try {
          await api(d.endpoint, { method: "POST", body: d.payload, headers: { "Idempotency-Key": d.id } });
          removeDraft(d.id);
          synced++;
        } catch (err) {
          if (errBox) {
            errBox.textContent = "Stopped at \"" + d.summary + "\": " + err.message;
            errBox.classList.remove("hidden");
          }
          break;
        }
      }
      renderDraftsView();
      if (synced > 0) {
        showToast("Synced " + synced + " draft" + (synced === 1 ? "" : "s") + " to live ledger.", "ok");
      }
    });
  }

  // --- Team View ---
  async function renderTeamView() {
    const res = await api("/api/users");
    const users = res.users || [];
    const wrap = document.getElementById("team-table-wrap");
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Assigned location</th><th>Status</th><th class="right">Actions</th></tr></thead><tbody>' +
      users.map(function (u) {
        const st = u.active ? '<span class="status-pill status-ok">Active</span>' : '<span class="status-pill status-neutral">Disabled</span>';
        const btnLabel = u.active ? "Disable" : "Enable";
        return (
          "<tr>" +
          "<td><strong>" + esc(u.full_name) + "</strong></td>" +
          "<td class='mono'>" + esc(u.username) + "</td>" +
          "<td>" + esc(u.role.replace("_", " ")) + "</td>" +
          "<td>" + esc(u.location_name || "All") + "</td>" +
          "<td>" + st + "</td>" +
          "<td class='right'><div class='team-actions'>" +
          "<button type='button' class='btn btn-secondary btn-sm btn-reset-pw' data-uid='" + esc(u.id) + "' data-uname='" + esc(u.full_name) + "'>Reset password</button>" +
          "<button type='button' class='btn btn-secondary btn-sm btn-toggle-user' data-uid='" + esc(u.id) + "' data-next='" + (u.active ? "0" : "1") + "'>" + btnLabel + "</button>" +
          "</div></td>" +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-reset-pw").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const uid = btn.dataset.uid;
        const uname = btn.dataset.uname || "this account";
        openModal(
          "Reset password — " + uname,
          '<form id="rp-form" class="form-stack">' +
          '<p class="muted text-sm">Set a temporary password (min 8 characters). Any sign-in lockouts for this user will also be cleared immediately.</p>' +
          '<div class="field"><label for="rp-new">New password</label>' +
          '<div class="password-wrap"><input id="rp-new" type="password" minlength="8" required autocomplete="new-password">' +
          '<button type="button" class="password-toggle" data-toggle-target="rp-new" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
          '<div class="field"><label for="rp-confirm">Confirm new password</label>' +
          '<div class="password-wrap"><input id="rp-confirm" type="password" minlength="8" required autocomplete="new-password">' +
          '<button type="button" class="password-toggle" data-toggle-target="rp-confirm" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
          '<div id="rp-err" class="form-error hidden" role="alert"></div>' +
          '<button id="btn-rp-submit" type="submit" class="btn btn-primary btn-full">Save new password</button></form>'
        );
        document.getElementById("rp-form").addEventListener("submit", async function (e) {
          e.preventDefault();
          const eb = document.getElementById("rp-err");
          eb.classList.add("hidden");
          const nextPw = document.getElementById("rp-new").value;
          const confirmPw = document.getElementById("rp-confirm").value;
          if (nextPw !== confirmPw) {
            eb.textContent = "Passwords do not match.";
            eb.classList.remove("hidden");
            return;
          }
          const sub = document.getElementById("btn-rp-submit");
          if (sub) { sub.disabled = true; sub.textContent = "Saving..."; }
          try {
            await api("/api/users/" + encodeURIComponent(uid) + "/reset-password", {
              method: "POST",
              body: { new_password: nextPw, confirm_password: confirmPw }
            });
            closeModal();
            showToast("Password reset for " + uname + ".", "ok");
          } catch (err) {
            eb.textContent = err.message;
            eb.classList.remove("hidden");
            if (sub) { sub.disabled = false; sub.textContent = "Save new password"; }
          }
        });
      });
    });

    wrap.querySelectorAll(".btn-toggle-user").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const teamErr = document.getElementById("team-error");
        if (teamErr) teamErr.classList.add("hidden");
        try {
          await api("/api/users/" + encodeURIComponent(btn.dataset.uid) + "/status", {
            method: "POST",
            body: { active: btn.dataset.next === "1" }
          });
          showToast("Staff account access updated.", "ok");
          await renderTeamView();
        } catch (err) {
          if (teamErr) {
            teamErr.textContent = err.message;
            teamErr.classList.remove("hidden");
          }
        }
      });
    });
  }

  // --- Activity / Audit View ---
  async function renderActivityView() {
    const [logsRes, verifyRes] = await Promise.all([api("/api/audit"), api("/api/audit/verify")]);
    const logs = logsRes.logs || [];
    const lbl = document.getElementById("audit-integrity-label");
    lbl.textContent = verifyRes.valid
      ? "Log verified (" + verifyRes.checked + " entries)"
      : "Tamper warning at entry #" + verifyRes.broken_id;
    const wrap = document.getElementById("activity-table-wrap");
    if (!logs.length) {
      wrap.innerHTML = '<div class="empty-state">No activity recorded yet.</div>';
      return;
    }
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Details</th></tr></thead><tbody>' +
      logs.map(function (l) {
        return (
          "<tr><td class='mono text-sm muted'>" + esc(l.created_at) + "</td>" +
          "<td>" + esc(l.actor_name) + "</td>" +
          "<td class='mono text-sm'>" + esc(l.action) + "</td>" +
          "<td>" + esc(l.details) + "</td></tr>"
        );
      }).join("") +
      "</tbody></table></div>";
  }

  async function refreshCurrentView() {
    if (state.view === "drafts") return renderDraftsView();
    try {
      if (state.view === "overview") return await loadOverview();
      if (state.view === "stock") {
        await loadItems(document.getElementById("stock-search").value);
        return renderStockTable();
      }
      if (state.view === "transfers") return await renderTransfersView();
      if (state.view === "movements") return await renderMovementsView();
      if (state.view === "locations") return await renderLocationsView();
      if (state.view === "discrepancies") return await renderVariancesView();
      if (state.view === "team" && role === "owner") return await renderTeamView();
      if (state.view === "activity" && role === "owner") return await renderActivityView();
    } catch (err) {
      if (err.offline) {
        updateNetworkUI();
      } else if (err.status === 401) {
        window.location.href = "/login";
      }
    }
  }

  // --- Item Modal (Batch & Expiry Date included) ---
  function openItemModal(existing) {
    const isEdit = Boolean(existing);
    openModal(
      isEdit ? "Edit item" : "Add item",
      '<form id="item-form" class="form-stack">' +
      '<div class="field-row">' +
      '<div class="field"><label for="i-sku">SKU</label><input id="i-sku" type="text" required ' + (isEdit ? "disabled " : "") + 'value="' + esc(existing ? existing.sku : "") + '"></div>' +
      '<div class="field"><label for="i-unit">Unit</label><input id="i-unit" type="text" required value="' + esc(existing ? existing.unit : "Unit") + '"></div>' +
      "</div>" +
      '<div class="field"><label for="i-name">Item name</label><input id="i-name" type="text" required value="' + esc(existing ? existing.name : "") + '"></div>' +
      '<div class="field-row">' +
      '<div class="field"><label for="i-cat">Category</label><input id="i-cat" type="text" value="' + esc(existing ? existing.category : "") + '"></div>' +
      '<div class="field"><label for="i-cost">Unit cost (GHS)</label><input id="i-cost" type="number" inputmode="decimal" step="0.01" min="0" required value="' + esc(existing ? existing.unit_cost_ghs : "0") + '"></div>' +
      "</div>" +
      '<div class="field-row">' +
      '<div class="field"><label for="i-reorder">Reorder point</label><input id="i-reorder" type="number" inputmode="decimal" step="any" min="0" value="' + esc(existing ? existing.reorder_point : "5") + '"></div>' +
      (!isEdit ? '<div class="field"><label for="i-qty">Opening stock (Main Store)</label><input id="i-qty" type="number" inputmode="decimal" step="any" min="0" value="0"></div>' : '<div class="field"><label for="i-batch">Batch no.</label><input id="i-batch" type="text" value="' + esc(existing.batch_no) + '"></div>') +
      "</div>" +
      (!isEdit
        ? '<div class="field-row"><div class="field"><label for="i-batch">Batch no. (optional)</label><input id="i-batch" type="text"></div><div class="field"><label for="i-exp">Expiry date (optional)</label><input id="i-exp" type="date"></div></div>'
        : '<div class="field"><label for="i-exp">Expiry date</label><input id="i-exp" type="date" value="' + esc(existing.expiry_date) + '"></div>') +
      '<div id="i-err" class="form-error hidden"></div>' +
      '<button type="submit" class="btn btn-primary btn-full">' + (isEdit ? "Save changes" : "Save item") + "</button></form>"
    );

    document.getElementById("item-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      try {
        if (isEdit) {
          await api("/api/items/" + encodeURIComponent(existing.id), {
            method: "POST",
            body: {
              name: document.getElementById("i-name").value,
              unit: document.getElementById("i-unit").value,
              category: document.getElementById("i-cat").value,
              unit_cost_ghs: document.getElementById("i-cost").value,
              reorder_point: document.getElementById("i-reorder").value,
              batch_no: document.getElementById("i-batch").value,
              expiry_date: document.getElementById("i-exp").value
            }
          });
          showToast("Item updated.", "ok");
        } else {
          await api("/api/items", {
            method: "POST",
            body: {
              sku: document.getElementById("i-sku").value,
              name: document.getElementById("i-name").value,
              unit: document.getElementById("i-unit").value,
              category: document.getElementById("i-cat").value,
              unit_cost_ghs: document.getElementById("i-cost").value,
              reorder_point: document.getElementById("i-reorder").value,
              initial_stock: document.getElementById("i-qty").value,
              batch_no: document.getElementById("i-batch").value,
              expiry_date: document.getElementById("i-exp").value
            }
          });
          showToast("Item added to catalog.", "ok");
        }
        closeModal();
        await refreshCurrentView();
      } catch (err) {
        const eb = document.getElementById("i-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
      }
    });
  }

  const searchInput = document.getElementById("stock-search");
  if (searchInput) {
    searchInput.addEventListener("input", async function () {
      try {
        await loadItems(searchInput.value);
        renderStockTable();
      } catch (_e) {
        // Keep current list if offline
      }
    });
  }

  const btnItem = document.getElementById("btn-open-item");
  if (btnItem) {
    btnItem.addEventListener("click", function () { openItemModal(null); });
  }

  const btnExportCsv = document.getElementById("btn-export-csv");
  if (btnExportCsv) {
    btnExportCsv.addEventListener("click", function () {
      window.location.href = "/api/items/export";
    });
  }

  const btnImport = document.getElementById("btn-open-import");
  if (btnImport) {
    btnImport.addEventListener("click", function () {
      openModal(
        "Import stock CSV",
        '<form id="csv-form" class="form-stack">' +
        '<div class="notice-box">Required columns: <code>sku, name, unit_cost_ghs</code>. Optional: <code>category, unit, reorder_point, available_qty, batch_no, expiry_date</code>.</div>' +
        '<div class="field"><label for="csv-text">Paste CSV data or select a file</label><input id="csv-file" type="file" accept=".csv"><textarea id="csv-text" rows="6" placeholder="sku,name,unit_cost_ghs,available_qty,batch_no,expiry_date"></textarea></div>' +
        '<div id="csv-err" class="form-error hidden"></div>' +
        '<button type="submit" class="btn btn-primary btn-full">Import items</button></form>'
      );
      document.getElementById("csv-file").addEventListener("change", function (ev) {
        const f = ev.target.files[0];
        if (!f) return;
        const reader = new FileReader();
        reader.onload = function () { document.getElementById("csv-text").value = reader.result; };
        reader.readAsText(f);
      });
      document.getElementById("csv-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        try {
          const res = await api("/api/items/import", {
            method: "POST",
            body: { csv: document.getElementById("csv-text").value }
          });
          closeModal();
          showToast("Imported " + res.created + " new, updated " + res.updated + " items.", "ok");
          await refreshCurrentView();
        } catch (err) {
          const eb = document.getElementById("csv-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  // --- Stock-In Modal (with Batch, Expiry & Offline Draft option) ---
  async function openStockInModal() {
    try {
      await Promise.all([loadItems(""), loadLocations()]);
    } catch (_err) {
      // Allow opening with cached items/locations if offline
    }
    if (!state.items.length || !state.locations.length) {
      openModal("Record stock-in", '<div class="empty-state">Add at least one item first while online.</div>');
      return;
    }
    openModal(
      "Record stock-in",
      '<form id="si-form" class="form-stack">' +
      '<div class="field"><label for="si-item">Item</label><select id="si-item">' +
      state.items.map(function (i) { return '<option value="' + esc(i.id) + '">' + esc(i.sku) + " — " + esc(i.name) + "</option>"; }).join("") +
      "</select></div>" +
      '<div class="field"><label for="si-loc">Location</label><select id="si-loc">' +
      state.locations.map(function (l) { return '<option value="' + esc(l.id) + '">' + esc(l.name) + "</option>"; }).join("") +
      "</select></div>" +
      '<div class="field-row">' +
      '<div class="field"><label for="si-qty">Quantity received</label><input id="si-qty" type="number" inputmode="decimal" step="any" min="0.01" required></div>' +
      '<div class="field"><label for="si-cost">Purchase unit cost (GHS)</label><input id="si-cost" type="number" inputmode="decimal" step="0.01" min="0" value="' + esc(state.items[0] ? state.items[0].unit_cost_ghs : 0) + '"></div>' +
      "</div>" +
      '<div class="field-row">' +
      '<div class="field"><label for="si-batch">Batch no. (optional)</label><input id="si-batch" type="text"></div>' +
      '<div class="field"><label for="si-exp">Expiry date (optional)</label><input id="si-exp" type="date"></div>' +
      "</div>" +
      '<div class="field"><label for="si-note">Supplier or reference note</label><input id="si-note" type="text"></div>' +
      '<div id="si-err" class="form-error hidden"></div>' +
      '<div class="btn-stack">' +
      '<button type="submit" class="btn btn-primary btn-full btn-touch">Add stock</button>' +
      '<button type="button" id="btn-draft-si" class="btn btn-secondary btn-full">Save as offline draft</button>' +
      "</div></form>"
    );

    const siItemSel = document.getElementById("si-item");
    const siCostInput = document.getElementById("si-cost");
    if (siItemSel && siCostInput) {
      siItemSel.addEventListener("change", function () {
        const picked = state.items.find(function (x) { return String(x.id) === String(siItemSel.value); });
        if (picked) siCostInput.value = String(picked.unit_cost_ghs || 0);
      });
    }

    function buildStockInPayload() {
      const payload = {
        item_id: document.getElementById("si-item").value,
        location_id: document.getElementById("si-loc").value,
        quantity: document.getElementById("si-qty").value,
        batch_no: document.getElementById("si-batch").value,
        expiry_date: document.getElementById("si-exp").value,
        note: document.getElementById("si-note").value
      };
      const costVal = document.getElementById("si-cost").value;
      if (costVal !== "") payload.unit_cost_ghs = costVal;
      return payload;
    }

    document.getElementById("si-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      try {
        await api("/api/stock-in", { method: "POST", body: buildStockInPayload() });
        closeModal();
        showToast("Stock-in recorded.", "ok");
        await refreshCurrentView();
      } catch (err) {
        const eb = document.getElementById("si-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
      }
    });

    document.getElementById("btn-draft-si").addEventListener("click", function () {
      const payload = buildStockInPayload();
      if (!payload.quantity || Number(payload.quantity) <= 0) {
        const eb = document.getElementById("si-err");
        eb.textContent = "Enter a valid quantity before saving a draft.";
        eb.classList.remove("hidden");
        return;
      }
      const itemObj = state.items.find(function (i) { return String(i.id) === String(payload.item_id); });
      const locObj = state.locations.find(function (l) { return String(l.id) === String(payload.location_id); });
      try { addDraft({
        kind: "stock_in",
        endpoint: "/api/stock-in",
        summary: "+" + payload.quantity + " " + (itemObj ? itemObj.sku : "Item") + " at " + (locObj ? locObj.name : "Location"),
        payload: payload
      }); } catch (err) {
        const eb = document.getElementById("si-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
        return;
      }
      closeModal();
      showToast("Stock-In saved to Offline Draft Queue.", "ok");
    });
  }

  const btnStockIn = document.getElementById("btn-open-stock-in");
  if (btnStockIn) {
    btnStockIn.addEventListener("click", openStockInModal);
  }

  // --- Stock-Out & Wastage Modal (Available to ALL roles including Branch Manager) ---
  async function openStockOutModal() {
    try {
      await Promise.all([loadItems(""), loadLocations()]);
    } catch (_err) {
      // Allow opening with cached items/locations if offline
    }
    if (!state.items.length || !state.locations.length) {
      openModal("Record stock-out / wastage", '<div class="empty-state">No items available yet.</div>');
      return;
    }
    const locOptions = role === "branch_manager" && currentUser && currentUser.location_id
      ? state.locations.filter(function (l) { return Number(l.id) === Number(currentUser.location_id); })
      : state.locations;

    openModal(
      "Record stock-out or wastage",
      '<form id="so-form" class="form-stack">' +
      '<div class="field-row">' +
      '<div class="field"><label for="so-type">Movement type</label><select id="so-type"><option value="stock_out">Daily Sales / Stock-Out</option><option value="wastage">Wastage / Spoilage / Damage</option></select></div>' +
      '<div class="field"><label for="so-loc">Location</label><select id="so-loc">' +
      locOptions.map(function (l) { return '<option value="' + esc(l.id) + '">' + esc(l.name) + "</option>"; }).join("") +
      "</select></div></div>" +
      '<div class="field"><label for="so-item">Item</label><select id="so-item">' +
      state.items.map(function (i) { return '<option value="' + esc(i.id) + '">' + esc(i.sku) + " — " + esc(i.name) + " (avail: " + esc(fmtQty(i.total_available)) + " " + esc(i.unit) + ")</option>"; }).join("") +
      "</select></div>" +
      '<div class="field"><label for="so-qty">Quantity deducted</label><input id="so-qty" type="number" inputmode="decimal" step="any" min="0.01" required placeholder="0"></div>' +
      '<div class="field"><label for="so-note" id="so-note-lbl">Reference note (optional)</label><input id="so-note" type="text" placeholder="e.g. Tuesday counter sales or damaged cartons"></div>' +
      '<div id="so-err" class="form-error hidden"></div>' +
      '<div class="btn-stack">' +
      '<button type="submit" class="btn btn-primary btn-full btn-touch">Deduct stock</button>' +
      '<button type="button" id="btn-draft-so" class="btn btn-secondary btn-full">Save as offline draft</button>' +
      "</div></form>"
    );

    const typeSel = document.getElementById("so-type");
    const noteLbl = document.getElementById("so-note-lbl");
    const noteInp = document.getElementById("so-note");
    typeSel.addEventListener("change", function () {
      const isWastage = typeSel.value === "wastage";
      noteLbl.textContent = isWastage ? "Wastage reason (required)" : "Reference note (optional)";
      noteInp.required = isWastage;
    });

    function buildStockOutPayload() {
      return {
        movement_type: document.getElementById("so-type").value,
        location_id: document.getElementById("so-loc").value,
        item_id: document.getElementById("so-item").value,
        quantity: document.getElementById("so-qty").value,
        note: document.getElementById("so-note").value
      };
    }

    document.getElementById("so-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      try {
        const payload = buildStockOutPayload();
        const res = await api("/api/stock-out", { method: "POST", body: payload });
        closeModal();
        showToast(
          (payload.movement_type === "wastage" ? "Wastage" : "Stock-out") + " logged. Remaining: " + fmtQty(res.available_qty),
          "ok"
        );
        await refreshCurrentView();
      } catch (err) {
        const eb = document.getElementById("so-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
      }
    });

    document.getElementById("btn-draft-so").addEventListener("click", function () {
      const payload = buildStockOutPayload();
      if (!payload.quantity || Number(payload.quantity) <= 0) {
        const eb = document.getElementById("so-err");
        eb.textContent = "Enter a valid quantity before saving a draft.";
        eb.classList.remove("hidden");
        return;
      }
      if (payload.movement_type === "wastage" && !payload.note.trim()) {
        const eb = document.getElementById("so-err");
        eb.textContent = "A written reason is required for wastage entries.";
        eb.classList.remove("hidden");
        return;
      }
      const itemObj = state.items.find(function (i) { return String(i.id) === String(payload.item_id); });
      const locObj = state.locations.find(function (l) { return String(l.id) === String(payload.location_id); });
      try { addDraft({
        kind: "stock_out",
        endpoint: "/api/stock-out",
        summary: "-" + payload.quantity + " " + (itemObj ? itemObj.sku : "Item") + " (" + payload.movement_type + ") at " + (locObj ? locObj.name : "Location"),
        payload: payload
      }); } catch (err) {
        const eb = document.getElementById("so-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
        return;
      }
      closeModal();
      showToast("Stock-Out saved to Offline Draft Queue.", "ok");
    });
  }

  ["btn-open-stock-out", "btn-movements-stock-out", "mnav-stock-out"].forEach(function (id) {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", openStockOutModal);
  });

  // --- Add Location Modal ---
  function openLocationModal() {
    openModal(
      "Add location",
      '<form id="loc-form" class="form-stack">' +
      '<div class="field"><label for="l-name">Location name</label><input id="l-name" type="text" required placeholder="e.g. East Legon Branch"></div>' +
      '<div class="field"><label for="l-addr">Address</label><input id="l-addr" type="text"></div>' +
      '<div class="field-row">' +
      '<div class="field"><label for="l-mgr">Branch manager</label><input id="l-mgr" type="text"></div>' +
      '<div class="field"><label for="l-phone">Phone</label><input id="l-phone" type="text"></div>' +
      "</div>" +
      '<div id="l-err" class="form-error hidden"></div>' +
      '<button type="submit" class="btn btn-primary btn-full">Save location</button></form>'
    );
    document.getElementById("loc-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      try {
        await api("/api/locations", {
          method: "POST",
          body: {
            name: document.getElementById("l-name").value,
            address: document.getElementById("l-addr").value,
            manager_name: document.getElementById("l-mgr").value,
            phone: document.getElementById("l-phone").value
          }
        });
        closeModal();
        showToast("Location added.", "ok");
        await refreshCurrentView();
      } catch (err) {
        const eb = document.getElementById("l-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
      }
    });
  }

  const btnLocation = document.getElementById("btn-open-location");
  if (btnLocation) {
    btnLocation.addEventListener("click", openLocationModal);
  }

  // --- New Transfer Modal (Multi-line supported) ---
  async function openTransferModal() {
    await Promise.all([loadLocations(), loadItems("")]);
    if (state.locations.length < 2 || !state.items.length) {
      openModal("New transfer", '<div class="empty-state">Add at least two locations and one stocked item before creating a transfer.</div>');
      return;
    }

    function itemOptionsHtml() {
      return state.items.map(function (i) {
        return '<option value="' + esc(i.id) + '">' + esc(i.sku) + " — " + esc(i.name) + " (avail: " + esc(fmtQty(i.total_available)) + ")</option>";
      }).join("");
    }

    function buildLineRowHtml(removable) {
      return (
        '<div class="transfer-line-row">' +
        '<select class="tr-line-item">' + itemOptionsHtml() + "</select>" +
        '<input class="tr-line-qty mono" type="number" inputmode="decimal" step="any" min="0.01" required placeholder="Qty">' +
        (removable ? '<button type="button" class="btn-icon btn-rm-line" aria-label="Remove item">&times;</button>' : '<span></span>') +
        "</div>"
      );
    }

    openModal(
      "New transfer",
      '<form id="tr-form" class="form-stack">' +
      '<div class="field-row">' +
      '<div class="field"><label for="tr-orig">From</label><select id="tr-orig">' +
      state.locations.map(function (l) { return '<option value="' + esc(l.id) + '">' + esc(l.name) + "</option>"; }).join("") +
      "</select></div>" +
      '<div class="field"><label for="tr-dest">To</label><select id="tr-dest">' +
      state.locations.slice().reverse().map(function (l) { return '<option value="' + esc(l.id) + '">' + esc(l.name) + "</option>"; }).join("") +
      "</select></div></div>" +
      '<div class="field-row">' +
      '<div class="field"><label for="tr-driver">Driver name</label><input id="tr-driver" type="text"></div>' +
      '<div class="field"><label for="tr-plate">Vehicle plate</label><input id="tr-plate" type="text"></div>' +
      "</div>" +
      '<div class="field"><div class="line-header"><label>Items to dispatch</label><button type="button" id="btn-add-tr-line" class="btn-link">+ Add another item</button></div>' +
      '<div id="tr-lines-wrap" class="form-stack">' + buildLineRowHtml(false) + "</div></div>" +
      '<div id="tr-err" class="form-error hidden"></div>' +
      '<button type="submit" class="btn btn-primary btn-full btn-touch">Dispatch waybill</button></form>'
    );

    const linesWrap = document.getElementById("tr-lines-wrap");
    document.getElementById("btn-add-tr-line").addEventListener("click", function () {
      const temp = document.createElement("div");
      temp.innerHTML = buildLineRowHtml(true);
      const row = temp.firstElementChild;
      row.querySelector(".btn-rm-line").addEventListener("click", function () {
        row.remove();
      });
      linesWrap.appendChild(row);
    });

    document.getElementById("tr-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const lines = [];
      linesWrap.querySelectorAll(".transfer-line-row").forEach(function (row) {
        lines.push({
          item_id: row.querySelector(".tr-line-item").value,
          qty: row.querySelector(".tr-line-qty").value
        });
      });
      try {
        const res = await api("/api/transfers", {
          method: "POST",
          body: {
            origin_id: document.getElementById("tr-orig").value,
            dest_id: document.getElementById("tr-dest").value,
            driver_name: document.getElementById("tr-driver").value,
            vehicle_plate: document.getElementById("tr-plate").value,
            lines: lines
          }
        });
        closeModal();
        showToast("Waybill " + res.waybill_no + " dispatched (Code: " + res.handoff_code + ")", "ok");
        state.selectedTransferId = res.id;
        await setView("transfers");
        await openTransferDrawer(res.id);
      } catch (err) {
        const eb = document.getElementById("tr-err");
        eb.textContent = err.message;
        eb.classList.remove("hidden");
      }
    });
  }

  const btnTransfer = document.getElementById("btn-open-transfer");
  if (btnTransfer) {
    btnTransfer.addEventListener("click", openTransferModal);
  }

  // --- Add Team Member Modal ---
  const btnUser = document.getElementById("btn-open-user");
  if (btnUser) {
    btnUser.addEventListener("click", async function () {
      await loadLocations();
      openModal(
        "Add team member",
        '<form id="usr-form" class="form-stack">' +
        '<div class="field-row">' +
        '<div class="field"><label for="u-name">Full name</label><input id="u-name" type="text" required></div>' +
        '<div class="field"><label for="u-user">Username</label><input id="u-user" type="text" required></div>' +
        "</div>" +
        '<div class="field-row">' +
        '<div class="field"><label for="u-role">Role</label><select id="u-role"><option value="branch_manager">Branch Manager</option><option value="dispatcher">Dispatcher</option><option value="owner">Owner</option></select></div>' +
        '<div class="field"><label for="u-loc">Assigned location</label><select id="u-loc"><option value="">All locations</option>' +
        state.locations.map(function (l) { return '<option value="' + esc(l.id) + '">' + esc(l.name) + "</option>"; }).join("") +
        "</select></div></div>" +
        '<div class="field-row">' +
        '<div class="field"><label for="u-email">Email (optional)</label><input id="u-email" type="email" placeholder="user@gmail.com"></div>' +
        '<div class="field"><label for="u-phone">Phone (optional)</label><input id="u-phone" type="tel" placeholder="+233201234567"></div>' +
        "</div>" +
        '<div class="field"><label for="u-pin">Password (min 8 chars)</label>' +
        '<div class="password-wrap"><input id="u-pin" type="password" minlength="8" required autocomplete="new-password">' +
        '<button type="button" class="password-toggle" data-toggle-target="u-pin" aria-label="Show password" aria-pressed="false">Show</button></div></div>' +
        '<div id="u-err" class="form-error hidden"></div>' +
        '<button type="submit" class="btn btn-primary btn-full">Create account</button></form>'
      );
      document.getElementById("usr-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        const locVal = document.getElementById("u-loc").value;
        try {
          await api("/api/users", {
            method: "POST",
            body: {
              full_name: document.getElementById("u-name").value,
              username: (document.getElementById("u-user").value || "").trim(),
              email: document.getElementById("u-email").value,
              phone: document.getElementById("u-phone").value,
              role: document.getElementById("u-role").value,
              location_id: locVal ? Number(locVal) : null,
              pin: document.getElementById("u-pin").value
            }
          });
          closeModal();
          showToast("Team member account created.", "ok");
          await renderTeamView();
        } catch (err) {
          const eb = document.getElementById("u-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  // --- Bootstrap Workspace ---
  async function bootstrapApp() {
    try {
      const meData = await api("/api/me");
      const user = meData.user || {};
      currentUser = user;
      role = user.role || "";
      rootEl.dataset.role = role;
      rootEl.dataset.csrf = meData.csrf_token || "";

      const bizEl = document.getElementById("biz-name");
      if (bizEl) bizEl.textContent = meData.business_name || user.business_name || "STOW";
      const nameEl = document.getElementById("user-name");
      if (nameEl) nameEl.textContent = user.full_name || user.username || "";
      const roleEl = document.getElementById("user-role");
      if (roleEl) {
        const locSuffix = user.location_name ? " · " + user.location_name : "";
        roleEl.textContent = role.replace("_", " ") + locSuffix;
      }

      document.querySelectorAll(".owner-only").forEach(function (el) {
        el.classList.toggle("hidden", role !== "owner");
      });
      document.querySelectorAll(".staff-only").forEach(function (el) {
        el.classList.toggle("hidden", role !== "owner" && role !== "dispatcher");
      });

      // Default branch managers to the Pending Receiving / Transfers view
      if (role === "branch_manager" && state.view === "overview") {
        state.view = "transfers";
      }

      await setView(state.view);
      startWorkspaceTour(user);
    } catch (err) {
      if (err.status === 401) {
        const nextQuery = initialWaybillParam ? "?waybill=" + encodeURIComponent(initialWaybillParam) : "";
        window.location.href = "/login" + nextQuery;
      } else if (err.offline) {
        updateNetworkUI();
        await setView("drafts");
      }
    }
  }

  bootstrapApp();
})();
