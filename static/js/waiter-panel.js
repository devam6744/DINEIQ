document.addEventListener("DOMContentLoaded", () => {
  const root = document.getElementById("waiter-app");
  if (!root) return;

  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  let feedData = JSON.parse(
    document.getElementById("waiter-initial-json")?.textContent || "{}"
  );

  const POLL_INTERVAL_MS = 2500;
  const POLL_TIMEOUT_MS = 4500;
  let activeFilter = "all";
  let alertsEnabled = localStorage.getItem("dineiq_waiter_alerts") === "1";
  let audioCtx = null;
  let unseenAlertCount = 0;
  let pollFailures = 0;
  let pollTimer = null;
  let pollInFlight = false;
  let authExpired = false;
  const seenKeys = new Set();

  function collectEventKeys(data) {
    const keys = [];
    (data.verifications || []).forEach((v) => keys.push(`verify:${v.session_id}`));
    (data.ready_orders || []).forEach((o) => keys.push(`ready:${o.id}`));
    (data.complaints || []).forEach((c) => keys.push(`comp:${c.id}:${c.status}`));
    (data.cash_bills || []).forEach((b) => keys.push(`cash:${b.id}`));
    return keys;
  }

  // Seed seen keys on initial load to avoid an alert flood (Section 10)
  collectEventKeys(feedData).forEach((k) => seenKeys.add(k));

  const queueListEl = document.getElementById("waiter-queue-list");
  const emptyEl = document.getElementById("waiter-empty-state");
  const livePillEl = document.getElementById("waiter-live-pill");
  const liveTextEl = document.getElementById("waiter-live-text");
  const pollErrorEl = document.getElementById("waiter-poll-error");
  const actionErrorEl = document.getElementById("waiter-action-error");
  const actionSuccessEl = document.getElementById("waiter-action-success");
  const alertsBtn = document.getElementById("waiter-alerts-btn");
  const alertsLabelEl = document.getElementById("waiter-alerts-label");
  const refreshBtn = document.getElementById("waiter-refresh-btn");

  const reasonModal = document.getElementById("waiter-reason-modal");
  const reasonTitleEl = document.getElementById("waiter-reason-title");
  const reasonSubEl = document.getElementById("waiter-reason-subtitle");
  const reasonPresetsEl = document.getElementById("waiter-reason-presets");
  const reasonForm = document.getElementById("waiter-reason-form");
  const reasonInput = document.getElementById("waiter-reason-input");
  const reasonError = document.getElementById("waiter-reason-error");
  const reasonCancelBtn = document.getElementById("waiter-reason-cancel");
  let pendingReasonAction = null;
  let reasonIsRequired = true;

  function updateAlertsButton() {
    alertsBtn.classList.toggle("is-on", alertsEnabled);
    alertsBtn.setAttribute("aria-pressed", String(alertsEnabled));
    alertsLabelEl.textContent = alertsEnabled ? "Alerts On" : "Enable Alerts";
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
      osc.type = "triangle";
      osc.frequency.setValueAtTime(660, audioCtx.currentTime);
      osc.frequency.setValueAtTime(880, audioCtx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.14, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.34);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.34);
    } catch (_e) {
      // Sound may require direct interaction first
    }
  }

  alertsBtn.addEventListener("click", () => {
    alertsEnabled = !alertsEnabled;
    localStorage.setItem("dineiq_waiter_alerts", alertsEnabled ? "1" : "0");
    unseenAlertCount = 0;
    document.title = "Waiter Floor Queue — DineIQ";
    updateAlertsButton();
    if (alertsEnabled) playChime();
  });

  function updateFilterTabs(counts) {
    const labels = {
      all: `All (${counts.all || 0})`,
      verify: `Verify (${counts.verify || 0})`,
      serve: `Serve (${counts.serve || 0})`,
      complaints: `Service & Issues (${counts.complaints || 0})`,
      cash: `Cash (${counts.cash || 0})`,
      tables: `Tables (${counts.tables || 0})`,
    };
    document.querySelectorAll("[data-waiter-filter]").forEach((btn) => {
      const key = btn.dataset.waiterFilter;
      if (labels[key]) btn.textContent = labels[key];
      btn.classList.toggle("is-active", key === activeFilter);
    });
  }

  document.querySelectorAll("[data-waiter-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.waiterFilter;
      renderQueue();
    });
  });

  function openReasonModal({ title, subtitle, required = true, showPresets = true, onSubmit }) {
    reasonTitleEl.textContent = title;
    reasonSubEl.textContent = subtitle || "";
    reasonPresetsEl.hidden = !showPresets;
    reasonInput.value = "";
    reasonInput.required = required;
    reasonIsRequired = required;
    reasonError.hidden = true;
    pendingReasonAction = onSubmit;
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
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !reasonModal.hidden) closeReasonModal();
  });

  document.querySelectorAll("[data-waiter-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      reasonInput.value = btn.dataset.waiterPreset;
      reasonError.hidden = true;
      reasonInput.focus();
    });
  });

  reasonForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = reasonInput.value.trim();
    if (reasonIsRequired && !val) {
      reasonError.textContent = "Please enter a reason or note.";
      reasonError.hidden = false;
      return;
    }
    const fn = pendingReasonAction;
    closeReasonModal();
    if (fn) await fn(val);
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

  async function postWaiterApi(url, bodyObj = {}, successMsg = "") {
    actionErrorEl.hidden = true;
    actionSuccessEl.hidden = true;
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
          data?.error?.message || "Waiter session expired or refreshed. Please reload or sign in at /staff/login/.";
        actionErrorEl.hidden = false;
        renderQueue();
        return false;
      }
      if (!res.ok || !data || !data.ok) {
        actionErrorEl.textContent = data?.error?.message || "Action failed. Refreshing queue.";
        actionErrorEl.hidden = false;
      } else if (successMsg) {
        actionSuccessEl.textContent = successMsg;
        actionSuccessEl.hidden = false;
      }
      await fetchWaiterFeed();
      renderQueue();
      return Boolean(res.ok && data && data.ok);
    } catch (_err) {
      actionErrorEl.textContent = "Network error while updating queue. Please retry.";
      actionErrorEl.hidden = false;
      renderQueue();
      return false;
    }
  }

  function makeCardHead(badgeText, badgeMod, timeText, isUrgent) {
    const head = document.createElement("div");
    head.className = "waiter-card-head";

    const badge = document.createElement("span");
    badge.className = `waiter-badge ${badgeMod}`;
    badge.textContent = badgeText;

    const time = document.createElement("span");
    time.className = `waiter-time${isUrgent ? " is-urgent" : ""}`;
    time.textContent = timeText;

    head.append(badge, time);
    return head;
  }

  function buildVerifyCard(v) {
    const card = document.createElement("article");
    card.className = `waiter-card waiter-card--verify${v.is_urgent ? " is-urgent" : ""}`;

    const badgeLabel = v.is_urgent ? "VERIFY · URGENT" : "VERIFY TABLE";
    card.appendChild(
      makeCardHead(badgeLabel, "waiter-badge--chilli", `${v.age_minutes}m waiting`, v.is_urgent)
    );

    const title = document.createElement("h2");
    title.className = "waiter-card-title";
    title.textContent = `Table ${v.table_number} · ${v.customer_name}`;
    card.appendChild(title);

    const codeBox = document.createElement("div");
    codeBox.className = "waiter-code-box";
    const codeLabel = document.createElement("span");
    codeLabel.className = "field-helper";
    codeLabel.textContent = "Join Code";
    const codeDigits = document.createElement("span");
    codeDigits.className = "waiter-code-digits";
    codeDigits.textContent = v.join_code || "----";
    codeBox.append(codeLabel, codeDigits);
    card.appendChild(codeBox);

    if (v.preview_items && v.preview_items.length > 0) {
      const prev = document.createElement("div");
      prev.className = "waiter-preview-box";
      prev.textContent = `Waiting order: ${v.preview_items.join(", ")}`;
      card.appendChild(prev);
    } else {
      const prev = document.createElement("p");
      prev.className = "field-helper";
      prev.textContent = "Guest scanned QR and opened table session.";
      card.appendChild(prev);
    }

    const actions = document.createElement("div");
    actions.className = "waiter-card-actions";

    const verifyBtn = document.createElement("button");
    verifyBtn.type = "button";
    verifyBtn.className = "btn btn-primary";
    verifyBtn.textContent = "Verify Table";
    verifyBtn.addEventListener("click", () => {
      verifyBtn.disabled = true;
      postWaiterApi(
        `/api/waiter/sessions/${v.session_id}/verify/`,
        {},
        `Table ${v.table_number} verified and sent to kitchen.`
      );
    });

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "kds-reject-btn";
    rejectBtn.textContent = "Reject";
    rejectBtn.addEventListener("click", () => {
      openReasonModal({
        title: `Reject Table ${v.table_number}`,
        subtitle: "Closes this session and cancels unserved orders.",
        required: true,
        showPresets: true,
        onSubmit: (reason) =>
          postWaiterApi(
            `/api/waiter/sessions/${v.session_id}/reject/`,
            { reason },
            `Table ${v.table_number} session rejected.`
          ),
      });
    });

    actions.append(verifyBtn, rejectBtn);
    card.appendChild(actions);
    return card;
  }

  function buildServeCard(o) {
    const card = document.createElement("article");
    card.className = "waiter-card waiter-card--serve";
    card.appendChild(
      makeCardHead(o.badge_label, "waiter-badge--leaf", `${o.ready_minutes}m ready`, o.ready_minutes >= 5)
    );

    const title = document.createElement("h2");
    title.className = "waiter-card-title";
    title.textContent = o.location_label;
    card.appendChild(title);

    const list = document.createElement("div");
    list.className = "waiter-preview-box";
    list.textContent = (o.items || []).map((i) => `${i.quantity}× ${i.name}`).join(", ");
    card.appendChild(list);

    const actions = document.createElement("div");
    actions.className = "waiter-card-actions";
    const serveBtn = document.createElement("button");
    serveBtn.type = "button";
    serveBtn.className = "btn btn-primary";
    serveBtn.textContent = o.action_label || "Mark Served";
    serveBtn.addEventListener("click", () => {
      serveBtn.disabled = true;
      postWaiterApi(
        `/api/waiter/orders/${o.id}/served/`,
        {},
        `Order #${o.id} marked ${o.is_takeaway_session ? "picked up" : "served"}.`
      );
    });
    actions.appendChild(serveBtn);
    card.appendChild(actions);
    return card;
  }

  function buildComplaintCard(c) {
    const card = document.createElement("article");
    card.className = `waiter-card waiter-card--service${c.is_urgent ? " is-urgent" : ""}`;

    const badgeText = c.is_service_request
      ? `CALL WAITER · ${c.status.toUpperCase()}`
      : `COMPLAINT · ${c.status.toUpperCase()}`;
    card.appendChild(
      makeCardHead(badgeText, "waiter-badge--turmeric", `${c.age_minutes}m ago`, c.is_urgent)
    );

    const title = document.createElement("h2");
    title.className = "waiter-card-title";
    title.textContent = `${c.location_label} · ${c.category_name}`;
    card.appendChild(title);

    if (c.description) {
      const desc = document.createElement("div");
      desc.className = "waiter-preview-box";
      desc.textContent = c.description;
      card.appendChild(desc);
    }

    const actions = document.createElement("div");
    actions.className = "waiter-card-actions";

    if (c.status === "open") {
      const ackBtn = document.createElement("button");
      ackBtn.type = "button";
      ackBtn.className = "btn btn-secondary";
      ackBtn.textContent = "Acknowledge";
      ackBtn.addEventListener("click", () => {
        ackBtn.disabled = true;
        postWaiterApi(
          `/api/waiter/complaints/${c.id}/acknowledge/`,
          {},
          `${c.category_name} acknowledged.`
        );
      });
      actions.appendChild(ackBtn);
    }

    if (c.status === "acknowledged") {
      const resolveBtn = document.createElement("button");
      resolveBtn.type = "button";
      resolveBtn.className = "btn btn-primary";
      resolveBtn.textContent = "Resolve";
      resolveBtn.addEventListener("click", () => {
        if (c.is_service_request) {
          resolveBtn.disabled = true;
          postWaiterApi(
            `/api/waiter/complaints/${c.id}/resolve/`,
            { resolution_note: "Attended at table" },
            `${c.category_name} resolved.`
          );
          return;
        }
        openReasonModal({
          title: `Resolve ${c.category_name}`,
          subtitle: "Resolution note is required for complaints.",
          required: true,
          showPresets: false,
          onSubmit: (note) =>
            postWaiterApi(
              `/api/waiter/complaints/${c.id}/resolve/`,
              { resolution_note: note },
              "Complaint resolved."
            ),
        });
      });
      actions.appendChild(resolveBtn);
    }

    card.appendChild(actions);
    return card;
  }

  function buildCashCard(b) {
    const card = document.createElement("article");
    card.className = "waiter-card waiter-card--cash";
    card.appendChild(makeCardHead(`CASH PENDING · ${b.invoice_number}`, "waiter-badge--steel", "Unpaid", false));

    const title = document.createElement("h2");
    title.className = "waiter-card-title";
    title.textContent = `${b.location_label} · ₹${b.total_amount}`;
    card.appendChild(title);

    const actions = document.createElement("div");
    actions.className = "waiter-card-actions";
    const paidBtn = document.createElement("button");
    paidBtn.type = "button";
    paidBtn.className = "btn btn-primary";
    paidBtn.textContent = "Mark Paid (Cash)";
    paidBtn.addEventListener("click", () => {
      paidBtn.disabled = true;
      postWaiterApi(
        `/api/waiter/bills/${b.id}/mark-paid/`,
        {},
        `Invoice ${b.invoice_number} settled as Cash Paid.`
      );
    });
    actions.appendChild(paidBtn);
    card.appendChild(actions);
    return card;
  }

  function buildTableSummaryCard(t) {
    const card = document.createElement("article");
    card.className = `waiter-card ${t.occupied ? "waiter-card--table-active" : ""}`;

    const head = makeCardHead(
      t.occupied ? t.status_label.toUpperCase() : "FREE",
      t.occupied ? (t.verified ? "waiter-badge--leaf" : "waiter-badge--chilli") : "waiter-badge--steel",
      t.occupied ? `${t.active_orders} order${t.active_orders === 1 ? "" : "s"}` : "Ready",
      false
    );
    card.appendChild(head);

    const title = document.createElement("h2");
    title.className = "waiter-card-title";
    title.textContent = t.occupied
      ? `Table ${t.table_number} · ${t.customer_name}`
      : `Table ${t.table_number}`;
    card.appendChild(title);

    if (t.occupied && t.join_code) {
      const helper = document.createElement("p");
      helper.className = "field-helper";
      helper.textContent = `Join Code: ${t.join_code}`;
      card.appendChild(helper);
    }

    const actions = document.createElement("div");
    actions.className = "waiter-card-actions";

    const assistLink = document.createElement("a");
    assistLink.href = `/waiter/assist/?table=${encodeURIComponent(t.table_id)}`;
    assistLink.className = "btn btn-secondary";
    assistLink.textContent = "+ Assist Order";
    actions.appendChild(assistLink);

    if (t.can_request_assisted_bill && t.session_id) {
      const reqBillBtn = document.createElement("button");
      reqBillBtn.type = "button";
      reqBillBtn.className = "btn btn-primary";
      reqBillBtn.textContent = "Request Bill";
      reqBillBtn.addEventListener("click", () => {
        reqBillBtn.disabled = true;
        postWaiterApi(
          `/api/waiter/sessions/${t.session_id}/bill/`,
          {},
          `Assisted bill requested for Table ${t.table_number}.`
        );
      });
      actions.appendChild(reqBillBtn);
    }

    if (t.occupied && t.session_id) {
      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "kds-reject-btn";
      closeBtn.textContent = "Close Table";
      closeBtn.addEventListener("click", () => {
        openReasonModal({
          title: `Force Close Table ${t.table_number}`,
          subtitle: "Cancels unserved orders and frees the table.",
          required: true,
          showPresets: true,
          onSubmit: (reason) =>
            postWaiterApi(
              `/api/waiter/sessions/${t.session_id}/close/`,
              { reason },
              `Table ${t.table_number} closed and freed.`
            ),
        });
      });
      actions.appendChild(closeBtn);
    }

    card.appendChild(actions);
    return card;
  }

  function renderQueue() {
    updateFilterTabs(feedData.counts || {});
    queueListEl.textContent = "";

    const cards = [];
    const verifications = feedData.verifications || [];
    const readyOrders = feedData.ready_orders || [];
    const complaints = feedData.complaints || [];
    const cashBills = feedData.cash_bills || [];
    const tables = feedData.tables || [];

    if (activeFilter === "all" || activeFilter === "verify") {
      verifications.forEach((v) => cards.push(buildVerifyCard(v)));
    }
    if (activeFilter === "all" || activeFilter === "serve") {
      readyOrders.forEach((o) => cards.push(buildServeCard(o)));
    }
    if (activeFilter === "all" || activeFilter === "complaints") {
      complaints.forEach((c) => cards.push(buildComplaintCard(c)));
    }
    if (activeFilter === "all" || activeFilter === "cash") {
      cashBills.forEach((b) => cards.push(buildCashCard(b)));
    }
    if (activeFilter === "tables") {
      tables.forEach((t) => cards.push(buildTableSummaryCard(t)));
    } else if (activeFilter === "all") {
      tables.filter((t) => t.occupied).slice(0, 3).forEach((t) => cards.push(buildTableSummaryCard(t)));
    }

    if (cards.length === 0) {
      emptyEl.hidden = false;
      return;
    }
    emptyEl.hidden = true;
    cards.forEach((c) => queueListEl.appendChild(c));
  }

  async function fetchWaiterFeed() {
    if (authExpired || pollInFlight) return;
    pollInFlight = true;
    try {
      const res = await fetchWithTimeout("/api/waiter/feed/");
      if (res.status === 401 || res.status === 403) {
        authExpired = true;
        livePillEl.classList.add("is-error");
        liveTextEl.textContent = "Expired";
        pollErrorEl.textContent = "Waiter sign-in expired. Please sign in again at /staff/login/.";
        pollErrorEl.hidden = false;
        return;
      }
      if (!res.ok) throw new Error("Feed error");
      const payload = await res.json();
      if (!payload.ok) throw new Error("Payload error");

      pollFailures = 0;
      livePillEl.classList.remove("is-error");
      liveTextEl.textContent = "Live";
      pollErrorEl.hidden = true;

      let hasNewAlert = false;
      collectEventKeys(payload.data).forEach((k) => {
        if (!seenKeys.has(k)) {
          seenKeys.add(k);
          hasNewAlert = true;
        }
      });

      feedData = payload.data;
      renderQueue();

      if (hasNewAlert) {
        unseenAlertCount += 1;
        document.title = `(${unseenAlertCount}) New Waiter Alert — DineIQ`;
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
      await fetchWaiterFeed();
      scheduleNextPoll();
    }, POLL_INTERVAL_MS);
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "...";
      await fetchWaiterFeed();
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Sync";
      scheduleNextPoll();
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      fetchWaiterFeed().then(scheduleNextPoll);
    }
  });

  window.addEventListener("online", () => {
    fetchWaiterFeed().then(scheduleNextPoll);
  });

  updateAlertsButton();
  renderQueue();
  scheduleNextPoll();
});
