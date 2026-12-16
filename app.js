(function () {
  "use strict";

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

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {
        // Ignore service worker registration errors in unsupported contexts
      });
    });
  }

  const pageKind = document.body.dataset.page || "";

  if (pageKind === "welcome") {
    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const rotatorEl = document.getElementById("hero-rotator");
    const motionTitle = document.getElementById("hero-motion-title");
    const motionDetail = document.getElementById("hero-motion-detail");
    const heroSlides = [
      {
        title: "Every unit moved, verified by count.",
        detail: "Know what leaves your main store and what actually arrives at every branch."
      },
      {
        title: "Stock held the moment it leaves.",
        detail: "Units sent to a branch stay separated until someone physically counts them."
      },
      {
        title: "Blind counts stop guessing.",
        detail: "Branch staff enter their physical count and 6-digit waybill code before seeing totals."
      },
      {
        title: "Clear balances across every location.",
        detail: "Run shops, pharmacies, mini-marts, restaurants, and depots from one simple ledger."
      },
      {
        title: "Keeps running even without internet.",
        detail: "Record dispatches, print waybills, and verify counts smoothly on your local machine."
      }
    ];
    if (rotatorEl && motionTitle && motionDetail && !reducedMotion) {
      let slideIdx = 0;
      window.setInterval(function () {
        rotatorEl.classList.add("is-exiting");
        window.setTimeout(function () {
          slideIdx = (slideIdx + 1) % heroSlides.length;
          motionTitle.textContent = heroSlides[slideIdx].title;
          motionDetail.textContent = heroSlides[slideIdx].detail;
          rotatorEl.classList.remove("is-exiting");
          rotatorEl.classList.add("is-entering");
          void rotatorEl.offsetWidth;
          rotatorEl.classList.remove("is-entering");
        }, 420);
      }, 3800);
    }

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
      throw new Error("Internet connection is required for this operation.");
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
      throw err;
    }
    return data;
  }

  if (pageKind === "print") {
    const printBtn = document.getElementById("btn-print-waybill");
    if (printBtn) {
      printBtn.addEventListener("click", function () {
        window.print();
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
          const rows = (t.items || t.lines || []).map(function (it) {
            return (
              "<tr>" +
              "<td class='mono'>" + esc(it.sku) + "</td>" +
              "<td>" + esc(it.item_name) + " (" + esc(it.unit || "unit") + ")</td>" +
              "<td class='right mono tabular'>" + esc(t.blinded ? "Blind count" : it.sent_qty) + "</td>" +
              "<td class='right mono tabular'>" + esc(it.counted_qty == null ? "______" : it.counted_qty) + "</td>" +
              "</tr>"
            );
          }).join("");
          sheet.innerHTML =
            '<div class="waybill-head">' +
            '<div><div class="brand-mark">STOW WAYBILL</div><h1 class="mono">' + esc(t.waybill_no) + "</h1></div>" +
            '<div class="handoff-box"><div class="muted text-sm">Handoff code</div><div class="handoff-val mono">' + esc(t.handoff_code || "N/A") + "</div></div>" +
            "</div>" +
            '<div class="waybill-meta">' +
            '<div><span class="muted">From</span><strong>' + esc(t.origin_name) + "</strong></div>" +
            '<div><span class="muted">To</span><strong>' + esc(t.dest_name) + "</strong></div>" +
            '<div><span class="muted">Status</span><strong>' + esc(t.status) + "</strong></div>" +
            '<div><span class="muted">Dispatched</span><span>' + esc(t.dispatched_at) + "</span></div>" +
            '<div><span class="muted">Driver</span><span>' + esc(t.driver_name || "-") + "</span></div>" +
            '<div><span class="muted">Vehicle</span><span>' + esc(t.vehicle_plate || "-") + "</span></div>" +
            "</div>" +
            '<table class="data-table"><thead><tr><th>SKU</th><th>Item</th><th class="right">Sent</th><th class="right">Physical count</th></tr></thead><tbody>' +
            rows +
            "</tbody></table>" +
            '<div class="sign-row">' +
            '<div><div class="sign-line"></div><div class="muted text-sm">Dispatched by (' + esc(t.dispatched_by_name) + ")</div></div>" +
            '<div><div class="sign-line"></div><div class="muted text-sm">Driver signature</div></div>' +
            '<div><div class="sign-line"></div><div class="muted text-sm">Received by</div></div>' +
            "</div>";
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

  if (pageKind === "setup") {
    api("/api/setup/status")
      .then(function (st) {
        if (st && st.setup_required === false) {
          window.location.href = "/login";
        }
      })
      .catch(function () {});
    const form = document.getElementById("setup-form");
    const errBox = document.getElementById("setup-error");
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      errBox.classList.add("hidden");
      try {
        await api("/api/setup", {
          method: "POST",
          body: {
            business_name: document.getElementById("setup-biz").value,
            main_store_name: document.getElementById("setup-store").value,
            main_store_address: document.getElementById("setup-addr").value,
            owner_name: document.getElementById("setup-owner").value,
            owner_username: document.getElementById("setup-user").value,
            owner_email: (document.getElementById("setup-email") || {}).value || "",
            owner_phone: (document.getElementById("setup-phone") || {}).value || "",
            owner_pin: document.getElementById("setup-pin").value
          }
        });
        window.location.href = "/login";
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });
    return;
  }

  if (pageKind === "login") {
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
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      errBox.classList.add("hidden");
      try {
        const res = await api("/api/login", {
          method: "POST",
          body: {
            identifier: document.getElementById("login-user").value,
            password: document.getElementById("login-pin").value
          }
        });
        window.location.href = res.user && res.user.role === "branch_manager" ? "/receive" : "/app";
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });
    return;
  }

  if (pageKind !== "app") {
    return;
  }

  const rootEl = document.getElementById("app-root");
  let role = rootEl.dataset.role || "";
  const defaultView = window.location.pathname === "/receive" ? "transfers" : (rootEl.dataset.defaultView || "overview");
  const state = {
    view: defaultView,
    locations: [],
    items: [],
    transfers: [],
    variances: [],
    selectedTransferId: null
  };

  const titles = {
    overview: "Overview",
    stock: "Stock",
    transfers: "Transfers",
    locations: "Locations",
    discrepancies: "Discrepancies",
    team: "Team",
    activity: "Activity",
    settings: "Settings"
  };

  const modalBackdrop = document.getElementById("modal-backdrop");
  const modalTitle = document.getElementById("modal-title");
  const modalBody = document.getElementById("modal-body");

  function openModal(title, html) {
    modalTitle.textContent = title;
    modalBody.innerHTML = html;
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
      resolved: "Resolved"
    };
    const cls = "status-" + esc(status);
    return '<span class="status-pill ' + cls + '"><span class="status-dot"></span>' + esc(labelMap[status] || status) + "</span>";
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
    await refreshCurrentView();
  }

  document.querySelectorAll(".nav-item").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setView(btn.dataset.nav);
    });
  });

  document.querySelectorAll("[data-goto]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setView(btn.dataset.goto);
    });
  });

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

  function pctClass(pct) {
    const clamped = Math.max(0, Math.min(100, Math.round(Number(pct || 0) / 5) * 5));
    return "pct-" + clamped;
  }

  async function loadOverview() {
    const data = await api("/api/overview");
    document.getElementById("kpi-available").textContent = ghs(data.available_value_ghs);
    document.getElementById("kpi-transit").textContent = data.in_transit_value_ghs == null ? "Hidden" : ghs(data.in_transit_value_ghs);
    document.getElementById("kpi-pending").textContent = String(data.pending_transfers || 0);
    document.getElementById("kpi-variances").textContent = String(data.open_variances || 0);

    const availVal = Number(data.available_value_ghs || 0);
    const transitVal = Number(data.in_transit_value_ghs || 0);
    const totalCap = availVal + transitVal;
    const availPct = totalCap > 0 ? Math.round((availVal / totalCap) * 100) : 100;
    const transitPct = totalCap > 0 ? 100 - availPct : 0;
    const capEl = document.getElementById("overview-capital-bar");
    if (capEl) {
      capEl.innerHTML =
        '<div class="capital-head"><h2>Stock capital distribution</h2><span class="mono tabular"><strong>' +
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
            "<tr><td class='mono'>" + esc(t.waybill_no) + "</td>" +
            "<td>" + esc(t.origin_name) + " → " + esc(t.dest_name) + "</td>" +
            "<td class='right mono tabular'>" + esc(valStr) + "</td>" +
            "<td class='right'>" + statusBadge(t.status) + "</td></tr>"
          );
        }).join("") +
        "</tbody></table></div>";
    }

    const lowItems = state.items.filter(function (i) { return i.low_stock; }).slice(0, 8);
    const lowEl = document.getElementById("overview-lowstock");
    if (!lowItems.length) {
      lowEl.innerHTML = '<div class="empty-state">No low stock items.</div>';
    } else {
      lowEl.innerHTML =
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>SKU</th><th>Item</th><th class="right">Available</th><th class="right">Reorder point</th></tr></thead><tbody>' +
        lowItems.map(function (it) {
          return (
            "<tr><td class='mono'>" + esc(it.sku) + "</td>" +
            "<td>" + esc(it.name) + "</td>" +
            "<td class='right mono tabular'>" + esc(it.total_available) + " " + esc(it.unit) + "</td>" +
            "<td class='right mono tabular'>" + esc(it.reorder_point) + "</td></tr>"
          );
        }).join("") +
        "</tbody></table></div>";
    }
  }

  function renderStockTable() {
    const wrap = document.getElementById("stock-table-wrap");
    if (!state.items.length) {
      wrap.innerHTML = '<div class="empty-state">No items in stock yet.</div>';
      return;
    }
    const canEdit = role === "owner" || role === "dispatcher";
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr>' +
      '<th>SKU</th><th>Item</th><th>Category</th><th class="right">Unit cost</th><th class="right">Available</th><th class="right">In transit</th><th class="right">Total value</th><th>Status</th>' +
      (canEdit ? '<th class="right">Actions</th>' : '') +
      '</tr></thead><tbody>' +
      state.items.map(function (it) {
        const badge = it.low_stock
          ? '<span class="status-pill status-low"><span class="status-dot"></span>Low stock</span>'
          : '<span class="status-pill status-ok"><span class="status-dot"></span>In stock</span>';
        return (
          "<tr>" +
          "<td class='mono'>" + esc(it.sku) + "</td>" +
          "<td><strong>" + esc(it.name) + "</strong>" + (it.batch_no ? "<div class='muted text-sm'>Batch: " + esc(it.batch_no) + "</div>" : "") + "</td>" +
          "<td>" + esc(it.category || "-") + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(it.unit_cost_ghs)) + "</td>" +
          "<td class='right mono tabular'>" + esc(it.total_available) + " " + esc(it.unit) + "</td>" +
          "<td class='right mono tabular'>" + esc(it.total_in_transit == null ? "-" : it.total_in_transit) + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(it.total_value_ghs)) + "</td>" +
          "<td>" + badge + "</td>" +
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

  async function renderTransfersView() {
    await loadTransfers();
    const wrap = document.getElementById("transfers-table-wrap");
    const splitEl = document.querySelector("#view-transfers .split-layout");
    const drawer = document.getElementById("transfer-drawer");

    if (!state.transfers.length) {
      splitEl.classList.add("drawer-closed");
      drawer.classList.add("hidden");
      wrap.innerHTML = '<div class="empty-state">No transfers yet.</div>';
      return;
    }

    if (!state.selectedTransferId) {
      splitEl.classList.add("drawer-closed");
      drawer.classList.add("hidden");
    }

    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Waybill</th><th>Route</th><th>Dispatched</th><th class="right">Value</th><th class="right">Status</th></tr></thead><tbody>' +
      state.transfers.map(function (t) {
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
          ? '<div class="step-chip done">3. Overridden</div>'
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
        '<div class="notice-box">Count each item physically before submitting. Handoff code from the printed waybill is required.</div>' +
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th>' +
        (showExpected ? '<th class="right">Sent</th>' : '') +
        '<th class="right">Counted</th></tr></thead><tbody>' +
        t.items.map(function (it) {
          return (
            "<tr>" +
            "<td><div class='mono'>" + esc(it.sku) + "</div><div class='muted text-sm'>" + esc(it.item_name) + " (" + esc(it.unit) + ")</div></td>" +
            (showExpected ? "<td class='right mono tabular'>" + esc(it.sent_qty) + "</td>" : "") +
            "<td class='right'><input type='number' step='any' min='0' required class='count-input mono right' data-item-id='" + esc(it.item_id) + "' placeholder='0'></td>" +
            "</tr>"
          );
        }).join("") +
        "</tbody></table></div>" +
        '<div class="field"><label for="receive-handoff">Waybill handoff code</label><input id="receive-handoff" type="text" required placeholder="Enter handoff code"></div>' +
        '<div id="receive-error" class="form-error hidden" role="alert"></div>' +
        '<button type="submit" class="btn btn-primary btn-full">Submit physical count</button>' +
        "</form>";
    } else {
      html +=
        '<div class="table-wrap"><table class="data-table"><thead><tr><th>Item</th>' +
        (showExpected ? '<th class="right">Sent</th>' : '') +
        '<th class="right">Counted</th>' +
        (t.status !== "dispatched" ? '<th class="right">Diff</th>' : '') +
        "</tr></thead><tbody>" +
        t.items.map(function (it) {
          const counted = it.counted_qty == null ? "-" : it.counted_qty;
          const diff = it.variance_qty == null ? "-" : it.variance_qty;
          return (
            "<tr>" +
            "<td><div class='mono'>" + esc(it.sku) + "</div><div class='muted text-sm'>" + esc(it.item_name) + "</div></td>" +
            (showExpected ? "<td class='right mono tabular'>" + esc(it.sent_qty) + "</td>" : "") +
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
        '<div class="form-error">Discrepancy recorded: ' + esc(ghs(t.total_loss_ghs)) + "</div>" +
        '<div class="field"><label for="override-reason">Owner override reason</label><input id="override-reason" type="text" required placeholder="Reason for accepting variance"></div>' +
        '<div id="drawer-override-error" class="form-error hidden" role="alert"></div>' +
        '<button type="submit" class="btn btn-danger btn-full">Approve owner override</button>' +
        "</form>";
    } else if (t.status === "overridden") {
      html += '<div class="notice-box">Resolved by Owner (' + esc(t.overridden_by_name || "") + "): " + esc(t.override_reason || "") + "</div>";
    }

    if (!t.blinded) {
      html += '<a class="btn btn-secondary btn-full" href="/waybill/' + esc(t.id) + '/print" target="_blank" rel="noopener">Print waybill</a>';
    }
    body.innerHTML = html;

    const rForm = document.getElementById("receive-form");
    if (rForm) {
      rForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        const errBox = document.getElementById("receive-error");
        errBox.classList.add("hidden");
        const counts = {};
        rForm.querySelectorAll(".count-input").forEach(function (inp) {
          counts[inp.dataset.itemId] = inp.value;
        });
        try {
          await api("/api/transfers/" + encodeURIComponent(t.id) + "/receive", {
            method: "POST",
            body: {
              handoff_code: document.getElementById("receive-handoff").value,
              counts: counts
            }
          });
          await renderTransfersView();
          await openTransferDrawer(t.id);
        } catch (err) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      });
    }

    const oForm = document.getElementById("drawer-override-form");
    if (oForm) {
      oForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        const errBox = document.getElementById("drawer-override-error");
        errBox.classList.add("hidden");
        try {
          await api("/api/variances/" + encodeURIComponent(t.variance_id) + "/resolve", {
            method: "POST",
            body: { reason: document.getElementById("override-reason").value }
          });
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

  async function renderVariancesView() {
    const res = await api("/api/variances");
    state.variances = res.variances || [];
    const wrap = document.getElementById("variances-table-wrap");
    if (!state.variances.length) {
      wrap.innerHTML = '<div class="empty-state">No discrepancies recorded.</div>';
      return;
    }
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Waybill</th><th>Route</th><th class="right">Variance</th><th>Status</th><th>Note</th>' +
      (role === "owner" ? '<th class="right">Action</th>' : '') +
      "</tr></thead><tbody>" +
      state.variances.map(function (v) {
        return (
          "<tr>" +
          "<td class='mono'>" + esc(v.waybill_no) + "</td>" +
          "<td>" + esc(v.origin_name) + " → " + esc(v.dest_name) + "</td>" +
          "<td class='right mono tabular'>" + esc(ghs(v.total_loss_ghs)) + "</td>" +
          "<td>" + statusBadge(v.status) + "</td>" +
          "<td class='text-sm muted'>" + esc(v.override_reason || "-") + "</td>" +
          (role === "owner" ? "<td class='right'>" + (v.status === "open" ? "<button type='button' class='btn btn-secondary btn-sm btn-resolve-var' data-vid='" + esc(v.id) + "'>Override</button>" : "-") + "</td>" : "") +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-resolve-var").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openModal(
          "Owner discrepancy override",
          '<form id="modal-override-form" class="form-stack">' +
          '<div class="field"><label for="m-ov-reason">Written reason</label><input id="m-ov-reason" type="text" required placeholder="Explain cause of difference"></div>' +
          '<div id="m-ov-err" class="form-error hidden"></div>' +
          '<button type="submit" class="btn btn-danger btn-full">Approve override</button></form>'
        );
        document.getElementById("modal-override-form").addEventListener("submit", async function (e) {
          e.preventDefault();
          try {
            await api("/api/variances/" + encodeURIComponent(btn.dataset.vid) + "/resolve", {
              method: "POST",
              body: { reason: document.getElementById("m-ov-reason").value }
            });
            closeModal();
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

  async function renderTeamView() {
    const res = await api("/api/users");
    const users = res.users || [];
    const wrap = document.getElementById("team-table-wrap");
    wrap.innerHTML =
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Assigned location</th><th>Status</th><th class="right">Access</th></tr></thead><tbody>' +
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
          "<td class='right'><button type='button' class='btn btn-secondary btn-sm btn-toggle-user' data-uid='" + esc(u.id) + "' data-next='" + (u.active ? "0" : "1") + "'>" + btnLabel + "</button></td>" +
          "</tr>"
        );
      }).join("") +
      "</tbody></table></div>";

    wrap.querySelectorAll(".btn-toggle-user").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const teamErr = document.getElementById("team-error");
        if (teamErr) teamErr.classList.add("hidden");
        try {
          await api("/api/users/" + encodeURIComponent(btn.dataset.uid) + "/status", {
            method: "POST",
            body: { active: btn.dataset.next === "1" }
          });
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
    if (state.view === "overview") return loadOverview();
    if (state.view === "stock") {
      await loadItems(document.getElementById("stock-search").value);
      return renderStockTable();
    }
    if (state.view === "transfers") return renderTransfersView();
    if (state.view === "locations") return renderLocationsView();
    if (state.view === "discrepancies") return renderVariancesView();
    if (state.view === "team" && role === "owner") return renderTeamView();
    if (state.view === "activity" && role === "owner") return renderActivityView();
  }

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
      '<div class="field"><label for="i-cost">Unit cost</label><input id="i-cost" type="number" step="0.01" min="0" required value="' + esc(existing ? existing.unit_cost_ghs : "0") + '"></div>' +
      "</div>" +
      '<div class="field-row">' +
      '<div class="field"><label for="i-reorder">Reorder point</label><input id="i-reorder" type="number" step="any" min="0" value="' + esc(existing ? existing.reorder_point : "5") + '"></div>' +
      (!isEdit ? '<div class="field"><label for="i-qty">Opening stock (Main Store)</label><input id="i-qty" type="number" step="any" min="0" value="0"></div>' : '<div class="field"><label for="i-batch">Batch no.</label><input id="i-batch" type="text" value="' + esc(existing.batch_no) + '"></div>') +
      "</div>" +
      (!isEdit ? '<div class="field-row"><div class="field"><label for="i-batch">Batch no. (optional)</label><input id="i-batch" type="text"></div><div class="field"><label for="i-exp">Expiry date (optional)</label><input id="i-exp" type="text" placeholder="YYYY-MM-DD"></div></div>' : '<div class="field"><label for="i-exp">Expiry date</label><input id="i-exp" type="text" value="' + esc(existing.expiry_date) + '"></div>') +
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
      await loadItems(searchInput.value);
      renderStockTable();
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
        '<div class="field"><label for="csv-text">Paste CSV data or select a file</label><input id="csv-file" type="file" accept=".csv"><textarea id="csv-text" rows="6" placeholder="sku,name,unit_cost_ghs,available_qty"></textarea></div>' +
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
          await api("/api/items/import", {
            method: "POST",
            body: { csv: document.getElementById("csv-text").value }
          });
          closeModal();
          await refreshCurrentView();
        } catch (err) {
          const eb = document.getElementById("csv-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  const btnStockIn = document.getElementById("btn-open-stock-in");
  if (btnStockIn) {
    btnStockIn.addEventListener("click", async function () {
      await Promise.all([loadItems(""), loadLocations()]);
      if (!state.items.length) {
        openModal("Record stock-in", '<div class="empty-state">Add at least one item first.</div>');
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
        '<div class="field"><label for="si-qty">Quantity received</label><input id="si-qty" type="number" step="any" min="0.01" required></div>' +
        '<div class="field"><label for="si-cost">Purchase unit cost (GHS)</label><input id="si-cost" type="number" step="0.01" min="0" value="' + esc(state.items[0] ? state.items[0].unit_cost_ghs : 0) + '"></div>' +
        "</div>" +
        '<div class="field"><label for="si-note">Supplier or reference note</label><input id="si-note" type="text"></div>' +
        '<div id="si-err" class="form-error hidden"></div>' +
        '<button type="submit" class="btn btn-primary btn-full">Add stock</button></form>'
      );
      const siItemSel = document.getElementById("si-item");
      const siCostInput = document.getElementById("si-cost");
      if (siItemSel && siCostInput) {
        siItemSel.addEventListener("change", function () {
          const picked = state.items.find(function (x) { return String(x.id) === String(siItemSel.value); });
          if (picked) siCostInput.value = String(picked.unit_cost_ghs || 0);
        });
      }
      document.getElementById("si-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        try {
          const bodyPayload = {
            item_id: document.getElementById("si-item").value,
            location_id: document.getElementById("si-loc").value,
            quantity: document.getElementById("si-qty").value,
            note: document.getElementById("si-note").value
          };
          const costVal = document.getElementById("si-cost").value;
          if (costVal !== "") {
            bodyPayload.unit_cost_ghs = costVal;
          }
          await api("/api/stock-in", {
            method: "POST",
            body: bodyPayload
          });
          closeModal();
          await refreshCurrentView();
        } catch (err) {
          const eb = document.getElementById("si-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  const btnLocation = document.getElementById("btn-open-location");
  if (btnLocation) {
    btnLocation.addEventListener("click", function () {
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
          await refreshCurrentView();
        } catch (err) {
          const eb = document.getElementById("l-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  const btnTransfer = document.getElementById("btn-open-transfer");
  if (btnTransfer) {
    btnTransfer.addEventListener("click", async function () {
      await Promise.all([loadLocations(), loadItems("")]);
      if (state.locations.length < 2 || !state.items.length) {
        openModal("New transfer", '<div class="empty-state">Add at least two locations and one stocked item before creating a transfer.</div>');
        return;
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
        '<div class="field-row">' +
        '<div class="field"><label for="tr-item">Item</label><select id="tr-item">' +
        state.items.map(function (i) { return '<option value="' + esc(i.id) + '">' + esc(i.sku) + " — " + esc(i.name) + " (avail: " + esc(i.total_available) + ")</option>"; }).join("") +
        "</select></div>" +
        '<div class="field"><label for="tr-qty">Quantity to send</label><input id="tr-qty" type="number" step="any" min="0.01" required></div>' +
        "</div>" +
        '<div id="tr-err" class="form-error hidden"></div>' +
        '<button type="submit" class="btn btn-primary btn-full">Dispatch waybill</button></form>'
      );
      document.getElementById("tr-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        try {
          const res = await api("/api/transfers", {
            method: "POST",
            body: {
              origin_id: document.getElementById("tr-orig").value,
              dest_id: document.getElementById("tr-dest").value,
              driver_name: document.getElementById("tr-driver").value,
              vehicle_plate: document.getElementById("tr-plate").value,
              lines: [{ item_id: document.getElementById("tr-item").value, qty: document.getElementById("tr-qty").value }]
            }
          });
          closeModal();
          state.selectedTransferId = res.id;
          await setView("transfers");
          await openTransferDrawer(res.id);
        } catch (err) {
          const eb = document.getElementById("tr-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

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
        '<div class="field"><label for="u-pin">Password (min 8 chars)</label><input id="u-pin" type="password" minlength="8" required></div>' +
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
              username: document.getElementById("u-user").value,
              email: document.getElementById("u-email").value,
              phone: document.getElementById("u-phone").value,
              role: document.getElementById("u-role").value,
              location_id: locVal ? Number(locVal) : null,
              pin: document.getElementById("u-pin").value
            }
          });
          closeModal();
          await renderTeamView();
        } catch (err) {
          const eb = document.getElementById("u-err");
          eb.textContent = err.message;
          eb.classList.remove("hidden");
        }
      });
    });
  }

  async function bootstrapApp() {
    try {
      const meData = await api("/api/me");
      const user = meData.user || {};
      role = user.role || "";
      rootEl.dataset.role = role;
      rootEl.dataset.csrf = meData.csrf_token || "";

      const bizEl = document.getElementById("biz-name");
      if (bizEl) bizEl.textContent = user.business_name || "STOW";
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

      await setView(state.view);
    } catch (err) {
      if (err.status === 401) {
        window.location.href = "/login";
      }
    }
  }

  bootstrapApp();
})();
