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
  const pointsPillEl = document.getElementById("customer-points-pill");
  const reorderBannerEl = document.getElementById("reorder-banner");
  const billPanelEl = document.getElementById("bill-panel");
  const mockPayModal = document.getElementById("mock-pay-modal");
  const mockPaySub = document.getElementById("mock-pay-subtitle");
  const mockPayErr = document.getElementById("mock-pay-error");
  const mockSucceedBtn = document.getElementById("mock-pay-succeed-btn");
  const mockFailBtn = document.getElementById("mock-pay-fail-btn");
  const mockCloseBtn = document.getElementById("mock-pay-close-btn");
  let redeemChecked = false;
  let razorpayScriptPromise = null;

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
    if (pointsPillEl && typeof statusObj.customer_loyalty_points === "number") {
      pointsPillEl.textContent = `${statusObj.customer_loyalty_points} pts`;
    }
    if (statusObj.bill && Number(statusObj.bill.points_redeemed || 0) > 0) {
      redeemChecked = true;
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
    renderBillPanel(statusObj);
    renderStickyCart();
  }

  function loadRazorpayCheckoutJs() {
    if (window.Razorpay) return Promise.resolve();
    if (razorpayScriptPromise) return razorpayScriptPromise;
    razorpayScriptPromise = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "https://checkout.razorpay.com/v1/checkout.js";
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("Razorpay script load failed"));
      document.head.appendChild(s);
    });
    return razorpayScriptPromise;
  }

  async function postBillingJson(url, bodyObj, errEl) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify(bodyObj || {}),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      if (errEl) {
        errEl.textContent = data?.error?.message || "Billing request failed.";
        errEl.hidden = false;
      }
      return null;
    }
    return data.data;
  }

  function buildKvRow(labelText, valText, modClass = "") {
    const row = document.createElement("div");
    row.className = `bill-kv-row${modClass ? ` ${modClass}` : ""}`;
    const k = document.createElement("span");
    k.textContent = labelText;
    const v = document.createElement("span");
    v.className = "tabular-nums";
    v.textContent = valText;
    row.append(k, v);
    return row;
  }

  function openMockPayModal(gwData, errEl) {
    if (!mockPayModal) return;
    mockPaySub.textContent = `Invoice ${gwData.invoice_number} · Amount ${formatINR(gwData.bill.total_amount)}`;
    mockPayErr.hidden = true;
    mockSucceedBtn.disabled = false;
    mockFailBtn.disabled = false;
    mockPayModal.hidden = false;

    const runMock = async (succeed) => {
      mockSucceedBtn.disabled = true;
      mockFailBtn.disabled = true;
      mockPayErr.hidden = true;
      const out = await postBillingJson("/api/payments/mock-complete/", { succeed }, mockPayErr);
      if (out) {
        mockPayModal.hidden = true;
        await fetchSessionStatus();
      } else {
        mockSucceedBtn.disabled = false;
        mockFailBtn.disabled = false;
        if (errEl && !succeed) {
          errEl.textContent = mockPayErr.textContent;
        }
      }
    };
    mockSucceedBtn.onclick = () => runMock(true);
    mockFailBtn.onclick = () => runMock(false);
    mockCloseBtn.onclick = () => { mockPayModal.hidden = true; };
  }

  async function triggerOnlinePayment(errEl, payBtn) {
    errEl.hidden = true;
    payBtn.disabled = true;
    const gwData = await postBillingJson("/api/bill/pay/", {}, errEl);
    if (!gwData) {
      payBtn.disabled = false;
      return;
    }

    if (gwData.provider === "mock") {
      payBtn.disabled = false;
      openMockPayModal(gwData, errEl);
      return;
    }

    try {
      await loadRazorpayCheckoutJs();
      const options = {
        key: gwData.key_id,
        amount: gwData.amount_paise,
        currency: gwData.currency || "INR",
        name: "DineIQ Kitchen",
        description: `Invoice ${gwData.invoice_number}`,
        order_id: gwData.gateway_order_id,
        prefill: {
          name: gwData.customer_name || "",
          contact: gwData.customer_phone || "",
        },
        handler: async (response) => {
          const verified = await postBillingJson(
            "/api/payments/verify/",
            {
              razorpay_order_id: response.razorpay_order_id,
              razorpay_payment_id: response.razorpay_payment_id,
              razorpay_signature: response.razorpay_signature,
            },
            errEl
          );
          if (verified) {
            await fetchSessionStatus();
          } else {
            payBtn.disabled = false;
          }
        },
        modal: {
          ondismiss: () => {
            payBtn.disabled = false;
          },
        },
        theme: { color: "#1F6F4A" },
      };
      const rzp = new window.Razorpay(options);
      rzp.on("payment.failed", (resp) => {
        errEl.textContent = resp?.error?.description || "Payment failed. Please retry or pay cash.";
        errEl.hidden = false;
        payBtn.disabled = false;
      });
      rzp.open();
    } catch (_e) {
      errEl.textContent = "Could not open Razorpay checkout right now. Retry or pay cash at the table.";
      errEl.hidden = false;
      payBtn.disabled = false;
    }
  }

  function renderBillPanel(statusObj) {
    if (!billPanelEl) return;
    billPanelEl.textContent = "";

    const bill = statusObj.bill;
    const pts = Number(statusObj.customer_loyalty_points || 0);
    const subNum = Number(bill ? bill.subtotal : statusObj.running_subtotal || 0);
    const eligibleRedeem = Boolean(statusObj.is_owner) && pts >= 100 && subNum >= 50;

    if (bill && bill.payment_status === "paid") {
      const card = document.createElement("article");
      card.className = "bill-card bill-card--paid";
      const head = document.createElement("div");
      head.className = "bill-card-head";
      const h = document.createElement("h3");
      h.className = "waiter-card-title";
      h.textContent = `Paid · ${bill.invoice_number}`;
      const badge = document.createElement("span");
      badge.className = "waiter-badge waiter-badge--leaf";
      badge.textContent = (bill.payment_method || "paid").toUpperCase();
      head.append(h, badge);
      card.appendChild(head);

      card.appendChild(buildKvRow("Total Paid", formatINR(bill.total_amount), "is-total"));
      const earnNote = document.createElement("div");
      earnNote.className = "bill-earn-pill";
      earnNote.textContent = `Loyalty points earned: +${bill.points_earned} pts`;
      card.appendChild(earnNote);

      const actions = document.createElement("div");
      actions.className = "waiter-card-actions";
      const pdfLink = document.createElement("a");
      pdfLink.href = `/bills/${bill.id}/pdf/`;
      pdfLink.className = "btn btn-primary";
      pdfLink.textContent = "Download / Print Invoice";
      const histLink = document.createElement("a");
      histLink.href = "/orders/history/";
      histLink.className = "btn btn-secondary";
      histLink.textContent = "Visit History";
      actions.append(pdfLink, histLink);
      card.appendChild(actions);

      billPanelEl.appendChild(card);
      return;
    }

    if (statusObj.status === "bill_requested" && bill) {
      const card = document.createElement("article");
      card.className = "bill-card";

      const head = document.createElement("div");
      head.className = "bill-card-head";
      const h = document.createElement("h3");
      h.className = "waiter-card-title";
      h.textContent = `Invoice ${bill.invoice_number}`;
      const badge = document.createElement("span");
      badge.className = "waiter-badge waiter-badge--turmeric";
      badge.textContent = "PENDING PAYMENT";
      head.append(h, badge);
      card.appendChild(head);

      const errEl = document.createElement("div");
      errEl.className = "alert alert-error";
      errEl.hidden = true;
      card.appendChild(errEl);

      if (eligibleRedeem) {
        const redeemBox = document.createElement("label");
        redeemBox.className = "bill-loyalty-box";
        const copy = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = "Redeem 100 Points";
        const sub = document.createElement("div");
        sub.className = "field-helper";
        sub.textContent = "Save ₹50.00 on this bill";
        copy.append(title, sub);
        const toggle = document.createElement("input");
        toggle.type = "checkbox";
        toggle.checked = Number(bill.points_redeemed || 0) > 0;
        toggle.addEventListener("change", async () => {
          redeemChecked = toggle.checked;
          toggle.disabled = true;
          const updated = await postBillingJson("/api/bill/request/", { redeem_points: redeemChecked }, errEl);
          if (updated) await fetchSessionStatus();
          else toggle.disabled = false;
        });
        redeemBox.append(copy, toggle);
        card.appendChild(redeemBox);
      }

      const breakdown = document.createElement("div");
      breakdown.className = "bill-breakdown";
      breakdown.appendChild(buildKvRow("Subtotal", formatINR(bill.subtotal)));
      if (Number(bill.discount_amount) > 0) {
        breakdown.appendChild(buildKvRow("Points Discount", `-${formatINR(bill.discount_amount)}`, "is-discount"));
      }
      breakdown.appendChild(buildKvRow("Taxable Amount", formatINR(bill.taxable_amount)));
      breakdown.appendChild(buildKvRow("CGST (2.5%)", formatINR(bill.cgst_amount)));
      breakdown.appendChild(buildKvRow("SGST (2.5%)", formatINR(bill.sgst_amount)));
      breakdown.appendChild(buildKvRow("Total Payable", formatINR(bill.total_amount), "is-total"));
      card.appendChild(breakdown);

      const earn = document.createElement("div");
      earn.className = "bill-earn-pill";
      earn.textContent = `You will earn +${bill.points_earned_preview} points on payment`;
      card.appendChild(earn);

      if (statusObj.is_owner) {
        const payOnlineBtn = document.createElement("button");
        payOnlineBtn.type = "button";
        payOnlineBtn.className = "btn btn-primary";
        payOnlineBtn.textContent = `Pay Online · ${formatINR(bill.total_amount)}`;
        payOnlineBtn.addEventListener("click", () => triggerOnlinePayment(errEl, payOnlineBtn));
        card.appendChild(payOnlineBtn);

        const cashBox = document.createElement("div");
        cashBox.className = "bill-cash-cue";
        cashBox.textContent = `Pay Cash: ask your waiter to settle ${formatINR(bill.total_amount)} at the table.`;
        card.appendChild(cashBox);

        const cancelReqBtn = document.createElement("button");
        cancelReqBtn.type = "button";
        cancelReqBtn.className = "text-link-btn";
        cancelReqBtn.textContent = "Cancel Bill Request (order more)";
        cancelReqBtn.addEventListener("click", async () => {
          cancelReqBtn.disabled = true;
          const ok = await postBillingJson("/api/bill/cancel/", {}, errEl);
          if (ok) await fetchSessionStatus();
          else cancelReqBtn.disabled = false;
        });
        card.appendChild(cancelReqBtn);
      } else {
        const memNote = document.createElement("p");
        memNote.className = "field-helper";
        memNote.textContent = "Bill requested by table owner. Ask them to complete payment.";
        card.appendChild(memNote);
      }

      billPanelEl.appendChild(card);
      return;
    }

    if (statusObj.can_request_bill) {
      const card = document.createElement("article");
      card.className = "bill-card";
      const errEl = document.createElement("div");
      errEl.className = "alert alert-error";
      errEl.hidden = true;

      const h = document.createElement("h3");
      h.className = "waiter-card-title";
      h.textContent = "Ready for the Bill?";
      card.append(h, errEl);

      if (eligibleRedeem) {
        const redeemBox = document.createElement("label");
        redeemBox.className = "bill-loyalty-box";
        const copy = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = `Redeem 100 of ${pts} Points`;
        const sub = document.createElement("div");
        sub.className = "field-helper";
        sub.textContent = "Save ₹50.00 before GST";
        copy.append(title, sub);
        const toggle = document.createElement("input");
        toggle.type = "checkbox";
        toggle.checked = redeemChecked;
        toggle.addEventListener("change", () => { redeemChecked = toggle.checked; });
        redeemBox.append(copy, toggle);
        card.appendChild(redeemBox);
      }

      const reqBtn = document.createElement("button");
      reqBtn.type = "button";
      reqBtn.className = "btn btn-primary";
      reqBtn.textContent = "Request Bill";
      reqBtn.addEventListener("click", async () => {
        reqBtn.disabled = true;
        const ok = await postBillingJson("/api/bill/request/", { redeem_points: redeemChecked }, errEl);
        if (ok) await fetchSessionStatus();
        else reqBtn.disabled = false;
      });
      card.appendChild(reqBtn);
      billPanelEl.appendChild(card);
    }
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

  function applyPendingReorderCart() {
    const raw = localStorage.getItem("dineiq_reorder_cart");
    if (!raw) return;
    localStorage.removeItem("dineiq_reorder_cart");
    if (sessionStatus.status !== "active") return;
    try {
      const parsed = JSON.parse(raw);
      const items = parsed.items || [];
      const skipped = parsed.skipped || [];
      let addedCount = 0;
      items.forEach((it) => {
        if (!itemMap.has(it.menu_item_id)) return;
        const qty = Math.max(1, Math.min(20, Number(it.quantity || 1)));
        const note = String(it.note || "").slice(0, 200);
        cart.set(it.menu_item_id, { quantity: qty, note });
        addedCount += qty;
        const noteInput = document.getElementById(`note-${it.menu_item_id}`);
        if (noteInput && note) {
          noteInput.value = note;
        }
      });
      if (reorderBannerEl && (addedCount > 0 || skipped.length > 0)) {
        const msgParts = [];
        if (addedCount > 0) msgParts.push(`Added ${addedCount} reorder item(s) to cart.`);
        if (skipped.length > 0) msgParts.push(`Skipped unavailable: ${skipped.join(", ")}.`);
        reorderBannerEl.textContent = msgParts.join(" ");
        reorderBannerEl.hidden = false;
      }
      resetClientRequestId();
    } catch (_err) {
      // Ignore malformed reorder storage
    }
  }

  applyPendingReorderCart();
  renderCardControls();
  renderOrdersStatus(sessionStatus);
  scheduleNextPoll();
});
