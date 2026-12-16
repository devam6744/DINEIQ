document.addEventListener("DOMContentLoaded", () => {
  const appEl = document.getElementById("dineiq-menu-app");
  if (!appEl) return;

  const sessionId = appEl.dataset.sessionId;
  const isDineIn = appEl.dataset.isDineIn === "true";
  const lang = appEl.dataset.lang || "en";
  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const sectionsData = JSON.parse(
    document.getElementById("menu-sections-json")?.textContent || "[]"
  );
  const initialStatus = JSON.parse(
    document.getElementById("initial-status-json")?.textContent || "{}"
  );

  const itemMap = new Map();
  sectionsData.forEach((sec) => {
    sec.items.forEach((it) => itemMap.set(it.id, it));
  });

  // Cart state keyed by menu_item_id: { quantity, note }
  const cart = new Map();
  let currentClientRequestId = null;
  let sessionStatus = initialStatus;
  let pollFailures = 0;
  let pollTimer = null;

  const stickyBar = document.getElementById("sticky-cart-bar");
  const stickySummary = document.getElementById("sticky-cart-summary");
  const openCartBtn = document.getElementById("open-cart-btn");
  const cartBackdrop = document.getElementById("cart-sheet-backdrop");
  const closeCartBtn = document.getElementById("close-cart-btn");
  const cartLinesEl = document.getElementById("cart-lines");
  const cartErrorEl = document.getElementById("cart-error");
  const placeOrderBtn = document.getElementById("place-order-btn");
  const parcelCheckbox = document.getElementById("parcel-checkbox");
  const ordersContainer = document.getElementById("orders-container");
  const runningTotalEl = document.getElementById("running-subtotal");
  const verifyBannerEl = document.getElementById("table-verify-banner");
  const pollErrorEl = document.getElementById("poll-connection-alert");
  const aiForm = document.getElementById("ai-search-form");
  const aiInput = document.getElementById("ai-search-input");
  const aiPanel = document.getElementById("ai-results-panel");
  const aiSummary = document.getElementById("ai-results-summary");
  const aiList = document.getElementById("ai-results-list");
  const aiClearBtn = document.getElementById("ai-clear-btn");

  function resetClientRequestId() {
    currentClientRequestId = null;
  }

  function ensureClientRequestId() {
    if (!currentClientRequestId) {
      currentClientRequestId =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? crypto.randomUUID()
          : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
              const r = (Math.random() * 16) | 0;
              return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
            });
    }
    return currentClientRequestId;
  }

  function formatINR(num) {
    return "₹" + Number(num).toFixed(2);
  }

  function renderCardControls() {
    document.querySelectorAll("[data-item-card]").forEach((card) => {
      const id = Number(card.dataset.itemId);
      const item = itemMap.get(id);
      if (!item || !item.is_available) return;

      const qtySlot = card.querySelector("[data-qty-slot]");
      const entry = cart.get(id);
      const qty = entry ? entry.quantity : 0;

      qtySlot.textContent = "";
      if (qty === 0) {
        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "add-btn";
        addBtn.textContent = "+ Add";
        addBtn.addEventListener("click", () => updateCartQty(id, 1));
        qtySlot.appendChild(addBtn);
      } else {
        const box = document.createElement("div");
        box.className = "stepper-box";

        const minus = document.createElement("button");
        minus.type = "button";
        minus.className = "stepper-btn";
        minus.setAttribute("aria-label", `Decrease ${item.name}`);
        minus.textContent = "−";
        minus.addEventListener("click", () => updateCartQty(id, qty - 1));

        const count = document.createElement("span");
        count.className = "stepper-qty";
        count.textContent = String(qty);

        const plus = document.createElement("button");
        plus.type = "button";
        plus.className = "stepper-btn";
        plus.setAttribute("aria-label", `Increase ${item.name}`);
        plus.textContent = "+";
        plus.addEventListener("click", () => updateCartQty(id, qty + 1));

        box.append(minus, count, plus);
        qtySlot.appendChild(box);
      }
    });
  }

  function renderStickyCart() {
    let totalCount = 0;
    let totalPrice = 0;
    cart.forEach((entry, id) => {
      const item = itemMap.get(id);
      if (!item) return;
      totalCount += entry.quantity;
      totalPrice += Number(item.price) * entry.quantity;
    });

    if (totalCount === 0 || sessionStatus.status !== "active") {
      stickyBar.hidden = true;
    } else {
      stickyBar.hidden = false;
      stickySummary.textContent = `${totalCount} item${totalCount > 1 ? "s" : ""} · ${formatINR(totalPrice)}`;
      placeOrderBtn.textContent = `Place Order · ${formatINR(totalPrice)}`;
    }
  }

  function renderCartSheet() {
    cartLinesEl.textContent = "";
    if (cart.size === 0) {
      const p = document.createElement("p");
      p.className = "card-subtitle";
      p.textContent = "Your cart is empty. Add dishes from the menu.";
      cartLinesEl.appendChild(p);
      placeOrderBtn.disabled = true;
      return;
    }
    placeOrderBtn.disabled = sessionStatus.status !== "active";

    cart.forEach((entry, id) => {
      const item = itemMap.get(id);
      if (!item) return;

      const row = document.createElement("div");
      row.className = "cart-line-row";

      const left = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = item.name;
      left.appendChild(title);

      if (entry.note) {
        const noteEl = document.createElement("div");
        noteEl.className = "field-helper";
        noteEl.textContent = `Note: ${entry.note}`;
        left.appendChild(noteEl);
      }

      const priceEl = document.createElement("div");
      priceEl.className = "field-helper tabular-nums";
      priceEl.textContent = `${formatINR(Number(item.price) * entry.quantity)}`;
      left.appendChild(priceEl);

      const box = document.createElement("div");
      box.className = "stepper-box";
      const minus = document.createElement("button");
      minus.type = "button";
      minus.className = "stepper-btn";
      minus.textContent = "−";
      minus.addEventListener("click", () => updateCartQty(id, entry.quantity - 1));

      const count = document.createElement("span");
      count.className = "stepper-qty";
      count.textContent = String(entry.quantity);

      const plus = document.createElement("button");
      plus.type = "button";
      plus.className = "stepper-btn";
      plus.textContent = "+";
      plus.addEventListener("click", () => updateCartQty(id, entry.quantity + 1));

      box.append(minus, count, plus);
      row.append(left, box);
      cartLinesEl.appendChild(row);
    });
  }

  function updateCartQty(itemId, nextQty) {
    resetClientRequestId();
    const clamped = Math.max(0, Math.min(20, nextQty));
    const existing = cart.get(itemId);
    if (clamped === 0) {
      cart.delete(itemId);
    } else {
      cart.set(itemId, { quantity: clamped, note: existing ? existing.note : "" });
    }
    cartErrorEl.hidden = true;
    renderCardControls();
    renderStickyCart();
    if (!cartBackdrop.hidden) renderCartSheet();
  }

  // Cooking note toggles on menu cards
  document.querySelectorAll("[data-item-card]").forEach((card) => {
    const id = Number(card.dataset.itemId);
    const toggleBtn = card.querySelector("[data-note-toggle]");
    const wrap = card.querySelector("[data-note-wrap]");
    const input = card.querySelector("[data-note-input]");
    if (!toggleBtn || !wrap || !input) return;

    toggleBtn.addEventListener("click", () => {
      wrap.hidden = !wrap.hidden;
      if (!wrap.hidden) input.focus();
    });
    input.addEventListener("input", () => {
      resetClientRequestId();
      const entry = cart.get(id);
      if (entry) {
        entry.note = input.value.slice(0, 200);
      } else if (input.value.trim()) {
        cart.set(id, { quantity: 1, note: input.value.slice(0, 200) });
        renderCardControls();
        renderStickyCart();
      }
    });
  });

  // Category filter pills
  let activeCategoryId = "all";
  let vegOnly = false;
  function applyMenuFilters() {
    document.querySelectorAll("[data-category-section]").forEach((sec) => {
      const catId = sec.dataset.categoryId;
      const catMatch = activeCategoryId === "all" || catId === activeCategoryId;
      let visibleCount = 0;
      sec.querySelectorAll("[data-item-card]").forEach((card) => {
        const foodMatch = !vegOnly || card.dataset.foodType === "veg";
        const show = catMatch && foodMatch;
        card.hidden = !show;
        if (show) visibleCount += 1;
      });
      sec.hidden = !catMatch || visibleCount === 0;
    });
  }

  document.querySelectorAll("[data-filter-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCategoryId = btn.dataset.filterCat;
      document.querySelectorAll("[data-filter-cat]").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
      });
      applyMenuFilters();
    });
  });

  const vegFilterBtn = document.getElementById("veg-only-btn");
  if (vegFilterBtn) {
    vegFilterBtn.addEventListener("click", () => {
      vegOnly = !vegOnly;
      vegFilterBtn.classList.toggle("is-active", vegOnly);
      vegFilterBtn.setAttribute("aria-pressed", String(vegOnly));
      applyMenuFilters();
    });
  }

  // Cart bottom sheet open/close
  function openCart() {
    cartErrorEl.hidden = true;
    renderCartSheet();
    cartBackdrop.hidden = false;
    closeCartBtn.focus();
  }
  function closeCart() {
    cartBackdrop.hidden = true;
    if (!stickyBar.hidden) openCartBtn.focus();
  }
  openCartBtn.addEventListener("click", openCart);
  closeCartBtn.addEventListener("click", closeCart);
  cartBackdrop.addEventListener("click", (e) => {
    if (e.target === cartBackdrop) closeCart();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !cartBackdrop.hidden) closeCart();
  });

  // Place Order with client_request_id idempotency (BR-11..15, T-03, T-04)
  placeOrderBtn.addEventListener("click", async () => {
    if (cart.size === 0) return;
    cartErrorEl.hidden = true;
    placeOrderBtn.disabled = true;
    placeOrderBtn.textContent = "Placing order...";

    const items = [];
    cart.forEach((entry, id) => {
      items.push({
        menu_item_id: id,
        quantity: entry.quantity,
        note: entry.note || "",
      });
    });

    const orderType = !isDineIn
      ? "takeaway"
      : parcelCheckbox && parcelCheckbox.checked
      ? "takeaway"
      : "dine_in";

    try {
      const resp = await fetch("/api/orders/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken,
        },
        body: JSON.stringify({
          client_request_id: ensureClientRequestId(),
          order_type: orderType,
          lang,
          items,
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        const msg = data?.error?.message || "Could not place order. Please try again.";
        cartErrorEl.textContent = msg;
        cartErrorEl.hidden = false;
        renderStickyCart();
        placeOrderBtn.disabled = false;
        return;
      }

      cart.clear();
      resetClientRequestId();
      if (parcelCheckbox) parcelCheckbox.checked = false;
      document.querySelectorAll("[data-note-input]").forEach((inp) => {
        inp.value = "";
      });
      renderCardControls();
      renderStickyCart();
      closeCart();
      await fetchSessionStatus();
    } catch (_err) {
      cartErrorEl.textContent = "Network error while placing order. Tap Place Order to retry safely.";
      cartErrorEl.hidden = false;
      renderStickyCart();
      placeOrderBtn.disabled = false;
    }
  });

  // Render live orders timeline safely with textContent
  function renderOrdersStatus(statusObj) {
    sessionStatus = statusObj;
    if (verifyBannerEl) {
      verifyBannerEl.hidden = !statusObj.is_dine_in || statusObj.table_verified;
    }
    if (runningTotalEl) {
      runningTotalEl.textContent = formatINR(statusObj.running_subtotal || "0.00");
    }

    ordersContainer.textContent = "";
    const orders = statusObj.orders || [];
    if (orders.length === 0) {
      const empty = document.createElement("p");
      empty.className = "card-subtitle";
      empty.textContent = "No orders placed yet. Add items above to send your first order.";
      ordersContainer.appendChild(empty);
      renderStickyCart();
      return;
    }

    orders.forEach((order) => {
      const card = document.createElement("article");
      card.className = "order-card";

      const head = document.createElement("div");
      head.className = "order-card-head";

      const title = document.createElement("strong");
      const parcelTag = statusObj.is_dine_in && order.order_type === "takeaway" ? " · PARCEL" : "";
      title.textContent = `Order #${order.id}${parcelTag}`;

      const badge = document.createElement("span");
      badge.className =
        order.status === "cancelled"
          ? "pill-tag pill-tag--takeaway"
          : "pill-tag";
      badge.textContent = order.status_label;

      head.append(title, badge);
      card.appendChild(head);

      const ul = document.createElement("ul");
      ul.className = "order-items-mini";
      order.items.forEach((oi) => {
        const li = document.createElement("li");
        let text = `${oi.quantity}× ${oi.name} · ${formatINR(oi.line_total)}`;
        if (oi.note) text += ` (Note: ${oi.note})`;
        if (oi.is_cancelled) text += " [Cancelled]";
        li.textContent = text;
        ul.appendChild(li);
      });
      card.appendChild(ul);

      if (order.cancel_reason && order.status === "cancelled") {
        const reasonEl = document.createElement("p");
        reasonEl.className = "field-helper";
        reasonEl.textContent = `Reason: ${order.cancel_reason}`;
        card.appendChild(reasonEl);
      }

      if (order.can_cancel) {
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn-danger-outline";
        cancelBtn.textContent = "Cancel Waiting Order";
        cancelBtn.addEventListener("click", async () => {
          cancelBtn.disabled = true;
          cancelBtn.textContent = "Cancelling...";
          try {
            const res = await fetch(`/api/orders/${order.id}/cancel/`, {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken,
              },
              body: JSON.stringify({}),
            });
            await res.json();
            await fetchSessionStatus();
          } catch (_e) {
            cancelBtn.disabled = false;
            cancelBtn.textContent = "Cancel Waiting Order";
          }
        });
        card.appendChild(cancelBtn);
      }

      ordersContainer.appendChild(card);
    });
    renderStickyCart();
  }

  async function fetchSessionStatus() {
    if (!sessionId) return;
    try {
      const resp = await fetch(`/api/sessions/${sessionId}/status/?lang=${encodeURIComponent(lang)}`);
      if (!resp.ok) throw new Error("Poll failed");
      const data = await resp.json();
      if (data.ok) {
        pollFailures = 0;
        if (pollErrorEl) pollErrorEl.hidden = true;
        renderOrdersStatus(data.data);
      }
    } catch (_e) {
      pollFailures += 1;
      if (pollFailures >= 3 && pollErrorEl) {
        pollErrorEl.hidden = false;
      }
    }
  }

  function scheduleNextPoll() {
    if (pollTimer) window.clearTimeout(pollTimer);
    if (document.hidden) return;
    pollTimer = window.setTimeout(async () => {
      await fetchSessionStatus();
      scheduleNextPoll();
    }, 9000);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      fetchSessionStatus().then(scheduleNextPoll);
    } else if (pollTimer) {
      window.clearTimeout(pollTimer);
    }
  });

  // Keyword AI Dish Finder (BR-45, textContent only)
  if (aiForm) {
    aiForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const query = aiInput.value.trim();
      aiList.textContent = "";
      aiSummary.textContent = "Searching menu...";
      aiPanel.hidden = false;

      try {
        const res = await fetch("/api/assistant/", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify({ query, lang }),
        });
        const payload = await res.json();
        if (!res.ok || !payload.ok) {
          aiSummary.textContent = payload?.error?.message || "Search failed. Please try again.";
          return;
        }
        aiSummary.textContent = payload.data.summary;
        (payload.data.items || []).forEach((it) => {
          const row = document.createElement("div");
          row.className = "cart-line-row";

          const info = document.createElement("div");
          const nm = document.createElement("strong");
          nm.textContent = `${it.name} · ${formatINR(it.price)}`;
          info.appendChild(nm);
          if (it.description) {
            const desc = document.createElement("div");
            desc.className = "field-helper";
            desc.textContent = it.description;
            info.appendChild(desc);
          }

          const add = document.createElement("button");
          add.type = "button";
          add.className = "add-btn";
          add.textContent = "+ Add";
          add.addEventListener("click", () => {
            const cur = cart.get(it.id);
            updateCartQty(it.id, (cur ? cur.quantity : 0) + 1);
          });

          row.append(info, add);
          aiList.appendChild(row);
        });
      } catch (_err) {
        aiSummary.textContent = "Network error during search. Try again.";
      }
    });
  }

  if (aiClearBtn) {
    aiClearBtn.addEventListener("click", () => {
      aiInput.value = "";
      aiPanel.hidden = true;
      aiList.textContent = "";
    });
  }

  renderCardControls();
  renderOrdersStatus(sessionStatus);
  scheduleNextPoll();
});
