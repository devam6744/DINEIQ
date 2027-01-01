document.addEventListener("DOMContentLoaded", () => {
  const root = document.getElementById("kitchen-kds-app");
  if (!root) return;

  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  let feedData = JSON.parse(
    document.getElementById("kitchen-initial-json")?.textContent || "{}"
  );

  const POLL_INTERVAL_MS = 2500;
  const POLL_TIMEOUT_MS = 4500;
  let activeFilter = "all";
  let alertsEnabled = localStorage.getItem("dineiq_kds_alerts") === "1";
  let audioCtx = null;
  let unseenAlertCount = 0;
  let pollFailures = 0;
  let pollTimer = null;
  let pollInFlight = false;
  let authExpired = false;
  const seenKeys = new Set();

  // Seed seen keys from initial load so first load never triggers an alert flood (Section 10)
  (feedData.orders || []).forEach((o) => {
    seenKeys.add(`order:${o.id}:${o.status}:${o.is_takeaway_paid ? "paid" : "unpaid"}`);
  });

  const gridEl = document.getElementById("kds-orders-grid");
  const emptyEl = document.getElementById("kds-empty-state");
  const livePillEl = document.getElementById("kds-live-pill");
  const liveTextEl = document.getElementById("kds-live-text");
  const pollErrorEl = document.getElementById("kds-poll-error");
  const actionErrorEl = document.getElementById("kds-action-error");
  const alertsBtn = document.getElementById("kds-alerts-btn");
  const refreshBtn = document.getElementById("kds-refresh-btn");
  const syncAgeEl = document.getElementById("kds-sync-age");
  const stockBtn = document.getElementById("kds-stock-btn");
  const stockModal = document.getElementById("kds-stock-modal");
  const stockCloseBtn = document.getElementById("kds-stock-close");
  const stockSearchEl = document.getElementById("kds-stock-search");
  const stockListEl = document.getElementById("kds-stock-list");

  const reasonModal = document.getElementById("kds-reason-modal");
  const reasonTitle = document.getElementById("kds-reason-title");
  const reasonForm = document.getElementById("kds-reason-form");
  const reasonInput = document.getElementById("kds-reason-input");
  const reasonError = document.getElementById("kds-reason-error");
  const reasonCancelBtn = document.getElementById("kds-reason-cancel");
  let pendingReasonAction = null;

  function updateAlertsButton() {
    alertsBtn.classList.toggle("is-on", alertsEnabled);
    alertsBtn.setAttribute("aria-pressed", String(alertsEnabled));
    alertsBtn.textContent = alertsEnabled ? "Alerts On" : "Enable Alerts";
  }

  function playChime() {
    if (!alertsEnabled) return;
    try {
      const AudioContextCls = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextCls) return;
      if (!audioCtx) audioCtx = new AudioContextCls();
      if (audioCtx.state === "suspended") audioCtx.resume();
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(784, audioCtx.currentTime);
      osc.frequency.setValueAtTime(988, audioCtx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.14, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.35);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.35);
    } catch (_e) {
      // Audio playback may be blocked prior to user tap
    }
  }

  alertsBtn.addEventListener("click", () => {
    alertsEnabled = !alertsEnabled;
    localStorage.setItem("dineiq_kds_alerts", alertsEnabled ? "1" : "0");
    unseenAlertCount = 0;
    document.title = "Kitchen Display — DineIQ";
    updateAlertsButton();
    if (alertsEnabled) playChime();
  });

  function updateTabCounts(counts) {
    const map = {
      all: `All Active (${counts.all || 0})`,
      awaiting_kitchen: `New (${counts.awaiting_kitchen || 0})`,
      accepted: `Accepted (${counts.accepted || 0})`,
      preparing: `Preparing (${counts.preparing || 0})`,
      ready: `Ready (${counts.ready || 0})`,
    };
    document.querySelectorAll("[data-kds-filter]").forEach((btn) => {
      const key = btn.dataset.kdsFilter;
      if (map[key]) btn.textContent = map[key];
      btn.classList.toggle("is-active", key === activeFilter);
    });
  }

  document.querySelectorAll("[data-kds-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.kdsFilter;
      renderOrders();
    });
  });

  async function fetchWithTimeout(url, options = {}, timeoutMs = POLL_TIMEOUT_MS) {
    const controller = new AbortController();
    const tid = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      window.clearTimeout(tid);
    }
  }

  async function postKitchenApi(url, bodyObj = {}) {
    actionErrorEl.hidden = true;
    try {
      const res = await fetchWithTimeout(
        url,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify(bodyObj),
        },
        8000
      );
      let data = null;
      try {
        data = await res.json();
      } catch (_e) {
        data = null;
      }
      if (res.status === 401 || res.status === 403) {
        actionErrorEl.textContent =
          data?.error?.message || "Kitchen session expired or refreshed. Please reload or sign in at /staff/login/.";
        actionErrorEl.hidden = false;
        renderOrders();
        return false;
      }
      if (!res.ok || !data || !data.ok) {
        actionErrorEl.textContent = data?.error?.message || "Action failed. Refreshing queue.";
        actionErrorEl.hidden = false;
      }
      await fetchKitchenFeed();
      renderOrders();
      return Boolean(res.ok && data && data.ok);
    } catch (_err) {
      actionErrorEl.textContent = "Network error while sending kitchen update. Please retry.";
      actionErrorEl.hidden = false;
      renderOrders();
      return false;
    }
  }

  function openReasonModal(titleText, onSubmitFn) {
    reasonTitle.textContent = titleText;
    reasonInput.value = "";
    reasonError.hidden = true;
    pendingReasonAction = onSubmitFn;
    reasonModal.hidden = false;
    reasonInput.focus();
  }

  function closeReasonModal() {
    reasonModal.hidden = true;
    pendingReasonAction = null;
  }

  reasonCancelBtn.addEventListener("click", closeReasonModal);
  reasonModal.addEventListener("click", (e) => {
    if (e.target === reasonModal) closeReasonModal();
  });

  document.querySelectorAll("[data-reason-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      reasonInput.value = btn.dataset.reasonPreset;
      reasonError.hidden = true;
      reasonInput.focus();
    });
  });

  reasonForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const reason = reasonInput.value.trim();
    if (!reason) {
      reasonError.textContent = "Please enter a reason.";
      reasonError.hidden = false;
      return;
    }
    const fn = pendingReasonAction;
    closeReasonModal();
    if (fn) await fn(reason);
  });

  let lastOrdersSnapshotKey = "";

  function renderOrders() {
    const counts = feedData.counts || {};
    updateTabCounts(counts);

    const allOrders = feedData.orders || [];
    const filtered =
      activeFilter === "all"
        ? allOrders
        : allOrders.filter((o) => o.status === activeFilter);

    const snapshotKey = `${activeFilter}::${JSON.stringify(filtered)}`;
    if (snapshotKey === lastOrdersSnapshotKey) {
      return;
    }
    lastOrdersSnapshotKey = snapshotKey;

    if (filtered.length === 0) {
      gridEl.textContent = "";
      emptyEl.hidden = false;
      return;
    }
    emptyEl.hidden = true;

    const existingCards = new Map();
    gridEl.querySelectorAll("[data-kds-order-id]").forEach((el) => {
      existingCards.set(Number(el.dataset.kdsOrderId), el);
    });
    const activeIds = new Set(filtered.map((o) => o.id));
    existingCards.forEach((el, oid) => {
      if (!activeIds.has(oid)) el.remove();
    });

    filtered.forEach((order, idx) => {
      const orderSig = JSON.stringify(order);
      const prevEl = existingCards.get(order.id);
      if (prevEl && prevEl.dataset.kdsSig === orderSig) {
        if (gridEl.children[idx] !== prevEl) {
          gridEl.insertBefore(prevEl, gridEl.children[idx] || null);
        }
        return;
      }

      const card = document.createElement("article");
      card.className = `kds-card${order.is_urgent ? " is-urgent" : ""}`;
      card.dataset.kdsOrderId = String(order.id);
      card.dataset.kdsSig = orderSig;

      // Header row: Badge + Age timer
      const head = document.createElement("div");
      head.className = "kds-card-head";

      const badge = document.createElement("span");
      badge.className = `kds-badge kds-badge--${order.badge_kind}`;
      badge.textContent = order.badge_label;

      const ageBadge = document.createElement("span");
      ageBadge.className = `kds-age-badge${order.is_urgent ? " is-urgent" : ""}`;
      ageBadge.textContent = order.is_urgent
        ? `URGENT · ${order.age_minutes}m`
        : `${order.age_minutes}m ago`;

      head.append(badge, ageBadge);
      card.appendChild(head);

      const title = document.createElement("h2");
      title.className = "kds-ticket-title";
      title.textContent = `${order.header_title} · #${order.id}`;
      card.appendChild(title);

      const statusLine = document.createElement("div");
      statusLine.className = "field-helper";
      statusLine.textContent = `Status: ${order.status_label}`;
      card.appendChild(statusLine);

      // Highlight cooking notes at top of card
      const notes = [];
      order.items.forEach((it) => {
        if (!it.is_cancelled && it.note) {
          notes.push(`${it.name}: ${it.note}`);
        }
      });
      if (notes.length > 0) {
        const noteBox = document.createElement("div");
        noteBox.className = "kds-note-highlight";
        noteBox.textContent = `NOTE: ${notes.join(" | ")}`;
        card.appendChild(noteBox);
      }

      // Takeaway unpaid lock banner (BR-23)
      if (order.is_takeaway_session && !order.is_takeaway_paid && order.status === "accepted") {
        const lockBox = document.createElement("div");
        lockBox.className = "alert alert-error";
        lockBox.textContent = "UNPAID — Waiting customer payment before preparing";
        card.appendChild(lockBox);
      }

      // Items list
      const ul = document.createElement("ul");
      ul.className = "kds-items-list";
      order.items.forEach((it) => {
        const li = document.createElement("li");
        li.className = `kds-item-row${it.is_cancelled ? " is-cancelled" : ""}`;

        const nm = document.createElement("span");
        nm.className = "kds-item-name";
        nm.textContent = `${it.quantity}× ${it.name}`;
        li.appendChild(nm);

        if (it.is_cancelled) {
          const cancelTag = document.createElement("span");
          cancelTag.className = "kds-item-cancel-tag";
          cancelTag.textContent = it.cancel_reason ? `Cancelled: ${it.cancel_reason}` : "Cancelled";
          li.appendChild(cancelTag);
        } else if (order.status !== "ready" && !(order.is_takeaway_session && order.is_takeaway_paid)) {
          const cancelItemBtn = document.createElement("button");
          cancelItemBtn.type = "button";
          cancelItemBtn.className = "kds-item-cancel-btn";
          cancelItemBtn.textContent = "Cancel Item";
          cancelItemBtn.addEventListener("click", () => {
            openReasonModal(`Cancel "${it.name}"`, (reason) =>
              postKitchenApi(`/api/kitchen/items/${it.id}/cancel/`, { reason })
            );
          });
          li.appendChild(cancelItemBtn);
        }
        ul.appendChild(li);
      });
      card.appendChild(ul);

      // Action buttons
      const actions = document.createElement("div");
      actions.className = "kds-card-actions";

      if (order.status === "awaiting_kitchen") {
        const acceptBtn = document.createElement("button");
        acceptBtn.type = "button";
        acceptBtn.className = "btn btn-primary";
        acceptBtn.textContent = "Accept Order";
        acceptBtn.addEventListener("click", () => {
          acceptBtn.disabled = true;
          postKitchenApi(`/api/kitchen/orders/${order.id}/accept/`);
        });

        const rejectBtn = document.createElement("button");
        rejectBtn.type = "button";
        rejectBtn.className = "kds-reject-btn";
        rejectBtn.textContent = "Reject";
        rejectBtn.addEventListener("click", () => {
          openReasonModal(`Reject Order #${order.id}`, (reason) =>
            postKitchenApi(`/api/kitchen/orders/${order.id}/reject/`, { reason })
          );
        });
        actions.append(acceptBtn, rejectBtn);
      } else if (order.status === "accepted" || order.status === "preparing") {
        const readyBtn = document.createElement("button");
        readyBtn.type = "button";
        readyBtn.className = "btn btn-primary";
        readyBtn.textContent = order.can_start_preparing ? "Mark Ready" : "Locked Until Paid";
        readyBtn.disabled = !order.can_start_preparing;
        if (order.can_start_preparing) {
          readyBtn.addEventListener("click", () => {
            readyBtn.disabled = true;
            postKitchenApi(`/api/kitchen/orders/${order.id}/ready/`);
          });
        }
        actions.appendChild(readyBtn);
      } else if (order.status === "ready") {
        const waitTag = document.createElement("span");
        waitTag.className = "pill-tag";
        waitTag.textContent = "Ready — Waiting Waiter Serve / Pickup";
        actions.appendChild(waitTag);
      }

      card.appendChild(actions);
      if (prevEl) {
        gridEl.replaceChild(card, prevEl);
      } else {
        gridEl.insertBefore(card, gridEl.children[idx] || null);
      }
    });
  }

  function renderStockDrawer() {
    const query = (stockSearchEl.value || "").trim().toLowerCase();
    const items = (feedData.menu_items || []).filter(
      (it) =>
        !query ||
        it.name.toLowerCase().includes(query) ||
        it.category_name.toLowerCase().includes(query)
    );
    stockListEl.textContent = "";
    items.forEach((it) => {
      const row = document.createElement("div");
      row.className = "kds-stock-row";

      const left = document.createElement("div");
      const nm = document.createElement("strong");
      nm.textContent = it.name;
      const cat = document.createElement("div");
      cat.className = "field-helper";
      cat.textContent = it.category_name;
      left.append(nm, cat);

      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = `kds-stock-toggle ${it.is_available ? "is-in" : "is-out"}`;
      toggleBtn.textContent = it.is_available ? "In Stock" : "Out of Stock";
      toggleBtn.addEventListener("click", async () => {
        toggleBtn.disabled = true;
        await postKitchenApi(`/api/kitchen/menu/${it.id}/availability/`);
        renderStockDrawer();
      });

      row.append(left, toggleBtn);
      stockListEl.appendChild(row);
    });
  }

  stockBtn.addEventListener("click", () => {
    renderStockDrawer();
    stockModal.hidden = false;
    stockSearchEl.focus();
  });
  stockCloseBtn.addEventListener("click", () => {
    stockModal.hidden = true;
  });
  stockModal.addEventListener("click", (e) => {
    if (e.target === stockModal) stockModal.hidden = true;
  });
  stockSearchEl.addEventListener("input", renderStockDrawer);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!reasonModal.hidden) closeReasonModal();
      if (!stockModal.hidden) stockModal.hidden = true;
    }
  });

  async function fetchKitchenFeed() {
    if (authExpired || pollInFlight) return;
    pollInFlight = true;
    try {
      const res = await fetchWithTimeout("/api/kitchen/orders/");
      if (res.status === 401 || res.status === 403) {
        authExpired = true;
        livePillEl.classList.add("is-error");
        liveTextEl.textContent = "Session expired";
        pollErrorEl.textContent = "Kitchen sign-in expired. Please sign in again at /staff/login/.";
        pollErrorEl.hidden = false;
        return;
      }
      if (!res.ok) throw new Error("Feed error");
      const payload = await res.json();
      if (!payload.ok) throw new Error("Feed payload error");

      pollFailures = 0;
      livePillEl.classList.remove("is-error");
      liveTextEl.textContent = "Live Connected";
      pollErrorEl.hidden = true;
      if (syncAgeEl) {
        syncAgeEl.textContent = `· Synced ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
      }

      let newAlert = false;
      (payload.data.orders || []).forEach((o) => {
        const key = `order:${o.id}:${o.status}:${o.is_takeaway_paid ? "paid" : "unpaid"}`;
        if (!seenKeys.has(key)) {
          seenKeys.add(key);
          if (o.status === "awaiting_kitchen" || (o.is_takeaway_session && o.is_takeaway_paid && o.status === "accepted")) {
            newAlert = true;
          }
        }
      });

      const prevMenuJson = JSON.stringify(feedData.menu_items || []);
      feedData = payload.data;
      renderOrders();
      if (!stockModal.hidden && JSON.stringify(feedData.menu_items || []) !== prevMenuJson) {
        renderStockDrawer();
      }

      if (newAlert) {
        unseenAlertCount += 1;
        document.title = `(${unseenAlertCount}) New Kitchen Order — DineIQ`;
        playChime();
      }
    } catch (_err) {
      pollFailures += 1;
      if (pollFailures >= 2) {
        livePillEl.classList.add("is-error");
        liveTextEl.textContent = "Connection lost";
        pollErrorEl.hidden = false;
      }
    } finally {
      pollInFlight = false;
    }
  }

  function scheduleNextPoll() {
    if (pollTimer) window.clearTimeout(pollTimer);
    if (authExpired) return;
    pollTimer = window.setTimeout(async () => {
      await fetchKitchenFeed();
      scheduleNextPoll();
    }, POLL_INTERVAL_MS);
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "Syncing...";
      await fetchKitchenFeed();
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Refresh";
      scheduleNextPoll();
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      fetchKitchenFeed().then(scheduleNextPoll);
    }
  });

  window.addEventListener("online", () => {
    fetchKitchenFeed().then(scheduleNextPoll);
  });

  updateAlertsButton();
  renderOrders();
  scheduleNextPoll();
});
