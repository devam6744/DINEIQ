document.addEventListener("DOMContentLoaded", () => {
  const appEl = document.getElementById("dineiq-menu-app");
  if (!appEl) return;

  const sessionId = appEl.dataset.sessionId;
  const isDineIn = appEl.dataset.isDineIn === "true";
  const lang = appEl.dataset.lang || "en";
  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const UI_I18N_HI = {
    cart: "कार्ट",
    orders_bill: "ऑर्डर और बिल",
    history: "पुराने ऑर्डर",
    dining_at_table: "टेबल पर डाइन-इन",
    takeaway_counter: "टेकअवे काउंटर ऑर्डर",
    hero_sub: "किसी भी डिश पर क्लिक करके रिव्यू, AI से पोषण जानकारी, मसाला और ऐड-ऑन देखें।",
    join_code: "जॉइन कोड",
    join_code_sub: "टेबल पर शेयर करें और वेटर को दिखाएं",
    waiting_waiter: "वेटर द्वारा आपकी टेबल की पुष्टि का इंतज़ार है।",
    conn_lost: "कनेक्शन टूट गया, पुनः प्रयास जारी...",
    all_dishes: "सभी व्यंजन",
    search_placeholder: "डिश, सामग्री या टैग से खोजें...",
    veg_only: "शुद्ध शाकाहारी",
    customize_reviews: "कस्टमाइज़ और रिव्यू",
    quick_note: "नोट लिखें",
    paid_addons: "अतिरिक्त ऐड-ऑन",
    spice_level: "मसाले का स्तर",
    prep_prefs: "बनाने की पसंद",
    special_note: "किचन के लिए विशेष नोट (वैकल्पिक)",
    guest_reviews: "ग्राहकों की रेटिंग और रिव्यू",
    ask_ai: "AI से पूछें",
    ai_title: "DineIQ AI असिस्टेंट",
    ai_sub: "व्यंजन, पोषण, कैलोरी, एलर्जी या पेयरिंग के बारे में पूछें",
    ai_placeholder: "जैसे: पनीर टिक्का में कैलोरी, हाई प्रोटीन शाकाहारी, 200 के अंदर...",
    ai_answer: "AI उत्तर",
    clear: "साफ़ करें",
    add_btn: "+ जोड़ें",
    place_order: "ऑर्डर करें",
    placing_order: "ऑर्डर भेजा जा रहा है...",
    empty_cart: "आपका कार्ट खाली है। कस्टमाइज़ करने के लिए किसी भी डिश पर क्लिक करें।",
    add_to_order: "ऑर्डर में जोड़ें",
    update_tray: "कार्ट अपडेट करें",
    cancel_order: "ऑर्डर रद्द करें",
    cancelling: "रद्द हो रहा है...",
  };

  function tr(key, fallback) {
    if (lang === "hi" && UI_I18N_HI[key]) return UI_I18N_HI[key];
    return fallback;
  }

  if (lang === "hi") {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.dataset.i18n;
      if (UI_I18N_HI[k]) el.textContent = UI_I18N_HI[k];
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const k = el.dataset.i18nPlaceholder;
      if (UI_I18N_HI[k]) el.placeholder = UI_I18N_HI[k];
    });
  }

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
  const CART_STORAGE_KEY = sessionId ? `dineiq_cart_${sessionId}` : "";
  const POLL_INTERVAL_MS = 2500;
  const POLL_TIMEOUT_MS = 4500;
  const cart = new Map();
  let currentClientRequestId = null;
  let sessionStatus = initialStatus;
  let pollFailures = 0;
  let pollTimer = null;
  let pollInFlight = false;
  let sessionEnded = false;

  // Mobile sticky bar & sheet elements
  const stickyBar = document.getElementById("sticky-cart-bar");
  const stickySummary = document.getElementById("sticky-cart-summary");
  const openCartBtn = document.getElementById("open-cart-btn");
  const cartBackdrop = document.getElementById("cart-sheet-backdrop");
  const closeCartBtn = document.getElementById("close-cart-btn");
  const cartLinesEl = document.getElementById("cart-lines");
  const cartRecsWrap = document.getElementById("cart-recs-wrap");
  const cartRecsList = document.getElementById("cart-recs-list");
  const cartErrorEl = document.getElementById("cart-error");
  const placeOrderBtn = document.getElementById("place-order-btn");
  const parcelCheckbox = document.getElementById("parcel-checkbox");

  // Desktop persistent dock elements
  const desktopCartLinesEl = document.getElementById("desktop-cart-lines");
  const desktopCartRecsWrap = document.getElementById("desktop-cart-recs-wrap");
  const desktopCartRecsList = document.getElementById("desktop-cart-recs-list");
  const desktopCartErrorEl = document.getElementById("desktop-cart-error");
  const desktopPlaceOrderBtn = document.getElementById("desktop-place-order-btn");
  const desktopParcelCheckbox = document.getElementById("desktop-parcel-checkbox");
  const desktopCartTotalPill = document.getElementById("desktop-cart-total-pill");
  const desktopCartEstWrap = document.getElementById("desktop-cart-estimate");
  const desktopEstSub = document.getElementById("desktop-est-sub");
  const desktopEstGst = document.getElementById("desktop-est-gst");
  const desktopEstTotal = document.getElementById("desktop-est-total");
  const dockCartCountEl = document.getElementById("dock-cart-count");
  const dockOrdersCountEl = document.getElementById("dock-orders-count");
  const railCartBadgeEl = document.getElementById("rail-cart-badge");
  const railOrdersBadgeEl = document.getElementById("rail-orders-badge");
  const dockCartPane = document.getElementById("dock-cart-pane");
  const dockOrdersPane = document.getElementById("dock-orders-pane");

  // Orders, status, AI, modals
  const ordersContainer = document.getElementById("orders-container");
  const runningTotalEl = document.getElementById("running-subtotal");
  const verifyBannerEl = document.getElementById("table-verify-banner");
  const pollErrorEl = document.getElementById("poll-connection-alert");
  const menuSyncPillEl = document.getElementById("menu-sync-pill");
  const menuSyncTextEl = document.getElementById("menu-sync-text");
  const menuRefreshBtn = document.getElementById("menu-refresh-btn");
  const aiForm = document.getElementById("ai-search-form");
  const aiInput = document.getElementById("ai-search-input");
  const aiPanel = document.getElementById("ai-results-panel");
  const aiSummary = document.getElementById("ai-results-summary");
  const aiList = document.getElementById("ai-results-list");
  const aiClearBtn = document.getElementById("ai-clear-btn");
  const pointsPillEl = document.getElementById("customer-points-pill");
  const profilePointsValEl = document.getElementById("profile-points-val");
  const profileLoyaltyBarEl = document.getElementById("profile-loyalty-bar");
  const profileLoyaltyHintEl = document.getElementById("profile-loyalty-hint");
  const reorderBannerEl = document.getElementById("reorder-banner");
  const billPanelEl = document.getElementById("bill-panel");
  const supportPanelEl = document.getElementById("support-panel");
  const supportModal = document.getElementById("support-modal");
  const supportModalTitle = document.getElementById("support-modal-title");
  const supportModalSub = document.getElementById("support-modal-sub");
  const supportCatWrap = document.getElementById("support-category-wrap");
  const supportCatSelect = document.getElementById("support-category-select");
  const supportDescLabel = document.getElementById("support-desc-label");
  const supportDescInput = document.getElementById("support-desc-input");
  const supportModalErr = document.getElementById("support-modal-error");
  const supportModalForm = document.getElementById("support-modal-form");
  const supportModalCancel = document.getElementById("support-modal-cancel");
  const supportModalSubmit = document.getElementById("support-modal-submit");
  const mockPayModal = document.getElementById("mock-pay-modal");
  const mockPaySub = document.getElementById("mock-pay-subtitle");
  const mockPayErr = document.getElementById("mock-pay-error");
  const mockSucceedBtn = document.getElementById("mock-pay-succeed-btn");
  const mockFailBtn = document.getElementById("mock-pay-fail-btn");
  const mockCloseBtn = document.getElementById("mock-pay-close-btn");
  const toastEl = document.getElementById("dineiq-toast");

  // Dish detail & add-on modal
  const detailBackdrop = document.getElementById("dish-detail-backdrop");
  const detailCloseBtn = document.getElementById("dish-detail-close");
  const detailImg = document.getElementById("dish-detail-img");
  const detailBadges = document.getElementById("dish-detail-badges");
  const detailPrice = document.getElementById("dish-detail-price");
  const detailTitle = document.getElementById("dish-detail-title");
  const detailDesc = document.getElementById("dish-detail-desc");
  const detailCustomWrap = document.getElementById("dish-detail-custom-wrap");
  const detailFooter = document.getElementById("dish-detail-footer");
  const detailNoteInput = document.getElementById("dish-detail-note");
  const detailDecBtn = document.getElementById("dish-detail-dec");
  const detailIncBtn = document.getElementById("dish-detail-inc");
  const detailQtyEl = document.getElementById("dish-detail-qty");
  const detailAddBtn = document.getElementById("dish-detail-add-btn");

  // Right slide-over drawer elements
  const dockEl = document.getElementById("menu-right-dock");
  const dockBackdrop = document.getElementById("dock-drawer-backdrop");
  const closeDockBtn = document.getElementById("close-dock-btn");
  const topbarCartBtn = document.getElementById("topbar-cart-btn");
  const topbarCartCountEl = document.getElementById("topbar-cart-count");
  const topbarOrdersBtn = document.getElementById("topbar-orders-btn");
  const topbarOrdersCountEl = document.getElementById("topbar-orders-count");

  // AI Mascot modal elements
  const aiFabBtn = document.getElementById("ai-fab-btn");
  const aiModalBackdrop = document.getElementById("ai-modal-backdrop");
  const aiModalClose = document.getElementById("ai-modal-close");
  const aiSubmitBtn = document.getElementById("ai-submit-btn");
  const aiModeBadge = document.getElementById("ai-mode-badge");

  // Dish detail add-ons & reviews elements
  const paidAddonsWrap = document.getElementById("dish-paid-addons-wrap");
  const paidAddonsList = document.getElementById("dish-paid-addons-list");
  const reviewsWrap = document.getElementById("dish-detail-reviews-wrap");
  const reviewsRatingPill = document.getElementById("dish-detail-rating-pill");
  const reviewsList = document.getElementById("dish-detail-reviews-list");

  const selectedPaidAddonIds = new Set();

  function openDockDrawer(tabName = "cart") {
    setActiveDockTab(tabName);
    if (dockBackdrop) dockBackdrop.hidden = false;
    if (dockEl) {
      dockEl.classList.add("is-open");
      dockEl.setAttribute("aria-hidden", "false");
    }
  }

  function closeDockDrawer() {
    if (dockEl) {
      dockEl.classList.remove("is-open");
      dockEl.setAttribute("aria-hidden", "true");
    }
    if (dockBackdrop) dockBackdrop.hidden = true;
  }

  if (topbarCartBtn) topbarCartBtn.addEventListener("click", () => openDockDrawer("cart"));
  if (topbarOrdersBtn) topbarOrdersBtn.addEventListener("click", () => openDockDrawer("orders"));
  if (closeDockBtn) closeDockBtn.addEventListener("click", closeDockDrawer);
  if (dockBackdrop) dockBackdrop.addEventListener("click", closeDockDrawer);

  function openAiModal() {
    if (!aiModalBackdrop) return;
    aiModalBackdrop.hidden = false;
    aiInput?.focus();
  }
  function closeAiModal() {
    if (aiModalBackdrop) aiModalBackdrop.hidden = true;
  }
  if (aiFabBtn) aiFabBtn.addEventListener("click", openAiModal);
  if (aiModalClose) aiModalClose.addEventListener("click", closeAiModal);
  if (aiModalBackdrop) {
    aiModalBackdrop.addEventListener("click", (e) => {
      if (e.target === aiModalBackdrop) closeAiModal();
    });
  }

  // Profile slide-over drawer
  const profileBackdrop = document.getElementById("profile-drawer-backdrop");
  const openProfileBtn = document.getElementById("open-profile-btn");
  const closeProfileBtn = document.getElementById("close-profile-btn");

  let redeemChecked = false;
  let razorpayScriptPromise = null;
  let activeSupportMode = "complaint";
  let openRateItemId = null;
  let toastTimer = null;
  let activeDetailItemId = null;
  let activeDetailQty = 1;
  let activeSpice = "Regular";
  const selectedAddons = new Set();
  const ratingDrafts = new Map();

  function showToast(message) {
    if (!toastEl || !message) return;
    toastEl.textContent = message;
    toastEl.hidden = false;
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toastEl.hidden = true;
    }, 2600);
  }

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

  function setActiveDockTab(tabName) {
    document.querySelectorAll("[data-dock-tab]").forEach((btn) => {
      const active = btn.dataset.dockTab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    if (dockCartPane) dockCartPane.hidden = tabName !== "cart";
    if (dockOrdersPane) dockOrdersPane.hidden = tabName !== "orders";
  }

  document.querySelectorAll("[data-dock-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setActiveDockTab(btn.dataset.dockTab));
  });

  document.querySelectorAll("[data-dock-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.dockJump;
      setActiveDockTab(target);
      const pane = target === "cart" ? dockCartPane : dockOrdersPane;
      if (pane) pane.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });

  function renderCardControls() {
    document.querySelectorAll("[data-item-card]").forEach((card) => {
      const id = Number(card.dataset.itemId);
      const item = itemMap.get(id);
      if (!item || !item.is_available) return;

      const qtySlot = card.querySelector("[data-qty-slot]");
      if (!qtySlot) return;
      const entry = cart.get(id);
      const qty = entry ? entry.quantity : 0;

      qtySlot.textContent = "";
      if (qty === 0) {
        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "add-btn";
        addBtn.textContent = tr("add_btn", "+ Add");
        addBtn.addEventListener("click", () => {
          updateCartQty(id, 1);
          showToast(`${item.name} ${lang === "hi" ? "कार्ट में जोड़ा गया" : "added to cart"}`);
        });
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

  function getEntryAddonTotal(item, entry) {
    const ids = entry?.addonIds || [];
    if (!ids.length || !item?.addons) return 0;
    let sum = 0;
    ids.forEach((aid) => {
      const found = item.addons.find((a) => a.id === aid);
      if (found) sum += Number(found.price);
    });
    return sum;
  }

  function getEntryUnitPrice(item, entry) {
    return Number(item.price) + getEntryAddonTotal(item, entry);
  }

  function computeCartTotals() {
    let totalCount = 0;
    let totalPrice = 0;
    cart.forEach((entry, id) => {
      const item = itemMap.get(id);
      if (!item) return;
      totalCount += entry.quantity;
      totalPrice += getEntryUnitPrice(item, entry) * entry.quantity;
    });
    return { totalCount, totalPrice };
  }

  function renderStickyCart() {
    const { totalCount, totalPrice } = computeCartTotals();

    if (dockCartCountEl) dockCartCountEl.textContent = String(totalCount);
    if (topbarCartCountEl) topbarCartCountEl.textContent = String(totalCount);
    if (railCartBadgeEl) railCartBadgeEl.textContent = String(totalCount);
    if (desktopCartTotalPill) desktopCartTotalPill.textContent = formatINR(totalPrice);

    if (totalCount === 0 || sessionStatus.status !== "active") {
      stickyBar.hidden = true;
    } else {
      stickyBar.hidden = false;
      stickySummary.textContent = `${totalCount} item${totalCount > 1 ? "s" : ""} · ${formatINR(totalPrice)}`;
      placeOrderBtn.textContent = `${tr("place_order", "Place Order")} · ${formatINR(totalPrice)}`;
    }

    if (desktopCartEstWrap && desktopEstSub && desktopEstGst && desktopEstTotal) {
      if (totalCount === 0) {
        desktopCartEstWrap.hidden = true;
      } else {
        const gst = totalPrice * 0.05;
        desktopEstSub.textContent = formatINR(totalPrice);
        desktopEstGst.textContent = formatINR(gst);
        desktopEstTotal.textContent = formatINR(totalPrice + gst);
        desktopCartEstWrap.hidden = false;
      }
    }

    if (desktopPlaceOrderBtn) {
      desktopPlaceOrderBtn.disabled = totalCount === 0 || sessionStatus.status !== "active";
      desktopPlaceOrderBtn.textContent =
        totalCount > 0 ? `${tr("place_order", "Place Order")} · ${formatINR(totalPrice)}` : tr("place_order", "Place Order");
    }
  }

  function renderCartLinesInto(targetEl, placeBtnEl) {
    if (!targetEl) return;
    targetEl.textContent = "";
    if (cart.size === 0) {
      const p = document.createElement("p");
      p.className = "card-subtitle";
      p.style.margin = "4px 0";
      p.textContent = tr("empty_cart", "Your order tray is empty. Click any dish to customize and add it.");
      targetEl.appendChild(p);
      if (placeBtnEl) placeBtnEl.disabled = true;
      return;
    }
    if (placeBtnEl) placeBtnEl.disabled = sessionStatus.status !== "active";

    cart.forEach((entry, id) => {
      const item = itemMap.get(id);
      if (!item) return;

      const row = document.createElement("div");
      row.className = "cart-line-row";

      const left = document.createElement("div");
      left.style.minWidth = "0";
      const title = document.createElement("strong");
      title.textContent = item.name;
      left.appendChild(title);

      if (entry.addonIds && entry.addonIds.length > 0 && item.addons) {
        const addonNames = entry.addonIds
          .map((aid) => item.addons.find((a) => a.id === aid))
          .filter(Boolean)
          .map((a) => `${a.name} (+₹${a.price})`);
        if (addonNames.length > 0) {
          const addonEl = document.createElement("div");
          addonEl.className = "field-helper";
          addonEl.style.color = "#C84B31";
          addonEl.textContent = addonNames.join(", ");
          left.appendChild(addonEl);
        }
      }

      if (entry.note) {
        const noteEl = document.createElement("div");
        noteEl.className = "field-helper";
        noteEl.textContent = entry.note;
        left.appendChild(noteEl);
      }

      const metaRow = document.createElement("div");
      metaRow.style.display = "flex";
      metaRow.style.alignItems = "center";
      metaRow.style.gap = "10px";

      const priceEl = document.createElement("span");
      priceEl.className = "field-helper tabular-nums";
      priceEl.textContent = formatINR(getEntryUnitPrice(item, entry) * entry.quantity);

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "note-toggle-btn";
      editBtn.style.minHeight = "28px";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openDishDetail(id));

      metaRow.append(priceEl, editBtn);
      left.appendChild(metaRow);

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
      targetEl.appendChild(row);
    });
  }

  function renderCartSheet() {
    renderCartLinesInto(cartLinesEl, placeOrderBtn);
    renderCartLinesInto(desktopCartLinesEl, desktopPlaceOrderBtn);
    fetchCartRecommendations();
  }

  function renderRecListInto(wrapEl, listEl, recs) {
    if (!wrapEl || !listEl) return;
    listEl.textContent = "";
    if (recs.length === 0) {
      wrapEl.hidden = true;
      return;
    }
    recs.forEach((rec) => {
      const row = document.createElement("div");
      row.className = "cart-rec-row";

      const info = document.createElement("div");
      const nm = document.createElement("strong");
      nm.textContent = `${rec.name} · ${formatINR(rec.price)}`;
      const why = document.createElement("div");
      why.className = "field-helper";
      why.textContent = rec.reason || "Recommended pairing";
      info.append(nm, why);

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "add-btn";
      addBtn.textContent = "+ Add";
      addBtn.addEventListener("click", () => {
        updateCartQty(rec.id, (cart.get(rec.id)?.quantity || 0) + 1);
        showToast(`${rec.name} added`);
      });

      row.append(info, addBtn);
      listEl.appendChild(row);
    });
    wrapEl.hidden = false;
  }

  async function fetchCartRecommendations() {
    if (cart.size === 0) {
      if (cartRecsWrap) cartRecsWrap.hidden = true;
      if (desktopCartRecsWrap) desktopCartRecsWrap.hidden = true;
      return;
    }
    const ids = Array.from(cart.keys()).join(",");
    try {
      const res = await fetch(`/api/recommendations/?cart_ids=${encodeURIComponent(ids)}&lang=${encodeURIComponent(lang)}`);
      if (!res.ok) return;
      const payload = await res.json();
      const recs = payload?.data?.recommendations || [];
      renderRecListInto(cartRecsWrap, cartRecsList, recs);
      renderRecListInto(desktopCartRecsWrap, desktopCartRecsList, recs);
    } catch (_e) {
      // Optional recommendations
    }
  }

  function saveCartToStorage() {
    if (!CART_STORAGE_KEY) return;
    try {
      if (cart.size === 0) {
        localStorage.removeItem(CART_STORAGE_KEY);
      } else {
        localStorage.setItem(CART_STORAGE_KEY, JSON.stringify(Array.from(cart.entries())));
      }
    } catch (_e) {
      // Ignore storage quota errors
    }
  }

  function restoreCartFromStorage() {
    if (!CART_STORAGE_KEY || sessionStatus.status !== "active") return;
    try {
      const raw = localStorage.getItem(CART_STORAGE_KEY);
      if (!raw) return;
      const entries = JSON.parse(raw);
      if (!Array.isArray(entries)) return;
      entries.forEach(([rawId, entry]) => {
        const id = Number(rawId);
        const item = itemMap.get(id);
        if (!item || !item.is_available || !entry) return;
        const qty = Math.max(1, Math.min(20, Number(entry.quantity || 1)));
        const note = String(entry.note || "").slice(0, 200);
        cart.set(id, { quantity: qty, note });
        const noteInput = document.getElementById(`note-${id}`);
        if (noteInput && note) {
          noteInput.value = note;
        }
      });
    } catch (_e) {
      // Ignore malformed storage
    }
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = POLL_TIMEOUT_MS) {
    const controller = new AbortController();
    const tid = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      window.clearTimeout(tid);
    }
  }

  async function safeParseJson(res) {
    try {
      return await res.json();
    } catch (_e) {
      return null;
    }
  }

  function updateCartQty(itemId, nextQty, customNote = undefined, customAddonIds = undefined) {
    resetClientRequestId();
    const clamped = Math.max(0, Math.min(20, nextQty));
    const existing = cart.get(itemId);
    if (clamped === 0) {
      cart.delete(itemId);
    } else {
      const finalNote = customNote !== undefined ? customNote : existing ? existing.note : "";
      const finalAddons = customAddonIds !== undefined ? customAddonIds : existing?.addonIds || [];
      cart.set(itemId, { quantity: clamped, note: finalNote, addonIds: finalAddons });
      const noteInput = document.getElementById(`note-${itemId}`);
      if (noteInput && customNote !== undefined) {
        noteInput.value = finalNote;
      }
    }
    saveCartToStorage();
    if (cartErrorEl) cartErrorEl.hidden = true;
    if (desktopCartErrorEl) desktopCartErrorEl.hidden = true;
    renderCardControls();
    renderStickyCart();
    renderCartSheet();
  }

  // Sync parcel checkboxes between desktop dock and mobile sheet
  if (parcelCheckbox && desktopParcelCheckbox) {
    parcelCheckbox.addEventListener("change", () => {
      desktopParcelCheckbox.checked = parcelCheckbox.checked;
    });
    desktopParcelCheckbox.addEventListener("change", () => {
      parcelCheckbox.checked = desktopParcelCheckbox.checked;
    });
  }

  // E-Commerce Dish Detail & Add-On Modal
  function updateDetailBtnLabel() {
    if (!detailAddBtn || activeDetailItemId === null) return;
    const item = itemMap.get(activeDetailItemId);
    if (!item) return;
    let addonSum = 0;
    selectedPaidAddonIds.forEach((aid) => {
      const found = (item.addons || []).find((a) => a.id === aid);
      if (found) addonSum += Number(found.price);
    });
    const total = (Number(item.price) + addonSum) * activeDetailQty;
    const verb = cart.has(activeDetailItemId) ? tr("update_tray", "Update Tray") : tr("add_to_order", "Add to Order");
    detailAddBtn.textContent = `${verb} · ${formatINR(total)}`;
  }

  function openDishDetail(itemId) {
    const item = itemMap.get(Number(itemId));
    if (!item || !detailBackdrop) return;
    activeDetailItemId = item.id;
    const existing = cart.get(item.id);
    activeDetailQty = existing ? existing.quantity : 1;

    detailImg.src = item.image_url || "/static/img/dish-placeholder.svg";
    detailImg.alt = item.name;
    detailImg.onerror = () => {
      detailImg.src = "/static/img/dish-placeholder.svg";
    };

    detailBadges.textContent = "";
    const catPill = document.createElement("span");
    catPill.className = "tag-pill";
    catPill.textContent = item.category_name || "Dish";
    detailBadges.appendChild(catPill);

    (item.tags || []).forEach((t) => {
      const p = document.createElement("span");
      p.className = `tag-pill${t === "Bestseller" || t === "Chef Special" ? " tag-pill--highlight" : ""}`;
      p.textContent = t;
      detailBadges.appendChild(p);
    });

    detailTitle.textContent = item.name;
    detailDesc.textContent = item.description || "Freshly prepared to order by our kitchen team.";
    detailPrice.textContent = formatINR(item.price);

    // Paid add-ons
    selectedPaidAddonIds.clear();
    if (existing && Array.isArray(existing.addonIds)) {
      existing.addonIds.forEach((aid) => selectedPaidAddonIds.add(aid));
    }
    if (paidAddonsWrap && paidAddonsList) {
      paidAddonsList.textContent = "";
      const addons = item.addons || [];
      if (addons.length === 0) {
        paidAddonsWrap.hidden = true;
      } else {
        paidAddonsWrap.hidden = false;
        addons.forEach((addon) => {
          const label = document.createElement("label");
          label.className = "paid-addon-row";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = selectedPaidAddonIds.has(addon.id);
          cb.addEventListener("change", () => {
            if (cb.checked) selectedPaidAddonIds.add(addon.id);
            else selectedPaidAddonIds.delete(addon.id);
            updateDetailBtnLabel();
          });
          const nm = document.createElement("span");
          nm.textContent = addon.name;
          const pr = document.createElement("strong");
          pr.className = "tabular-nums";
          pr.textContent = `+${formatINR(addon.price)}`;
          label.append(cb, nm, pr);
          paidAddonsList.appendChild(label);
        });
      }
    }

    // Public Customer Ratings & Reviews (before & after order)
    if (reviewsWrap && reviewsRatingPill && reviewsList) {
      reviewsList.textContent = "";
      const reviews = item.reviews || [];
      if (!item.rating_avg && reviews.length === 0) {
        reviewsWrap.hidden = true;
      } else {
        reviewsWrap.hidden = false;
        reviewsRatingPill.textContent = `★ ${item.rating_avg} (${item.rating_count})`;
        reviews.forEach((rev) => {
          const card = document.createElement("div");
          card.className = "dish-review-item";
          const top = document.createElement("div");
          top.className = "dish-review-top";
          const who = document.createElement("strong");
          who.textContent = `${rev.author} · ★ ${rev.rating}/5`;
          const dt = document.createElement("span");
          dt.className = "field-helper";
          dt.textContent = rev.created_at;
          top.append(who, dt);
          card.appendChild(top);
          if (rev.comment) {
            const txt = document.createElement("p");
            txt.className = "dish-review-comment";
            txt.textContent = rev.comment;
            card.appendChild(txt);
          }
          reviewsList.appendChild(card);
        });
      }
    }

    // Reset modifier chips and prefill existing note
    activeSpice = "Regular";
    selectedAddons.clear();
    document.querySelectorAll("#dish-spice-chips [data-spice]").forEach((btn) => {
      btn.classList.toggle("is-selected", btn.dataset.spice === "Regular");
    });
    document.querySelectorAll("#dish-addon-chips [data-addon]").forEach((btn) => {
      btn.classList.remove("is-selected");
    });

    const rawNote = existing ? existing.note : "";
    detailNoteInput.value = rawNote;
    detailQtyEl.textContent = String(activeDetailQty);

    const available = Boolean(item.is_available) && sessionStatus.status === "active";
    detailCustomWrap.hidden = !item.is_available;
    detailFooter.hidden = !item.is_available;
    detailAddBtn.disabled = !available;
    updateDetailBtnLabel();

    detailBackdrop.hidden = false;
    detailCloseBtn.focus();
  }

  function closeDishDetail() {
    if (detailBackdrop) detailBackdrop.hidden = true;
    activeDetailItemId = null;
  }

  document.querySelectorAll("[data-open-detail]").forEach((el) => {
    el.addEventListener("click", () => {
      openDishDetail(Number(el.dataset.openDetail));
    });
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openDishDetail(Number(el.dataset.openDetail));
      }
    });
  });

  if (detailCloseBtn) detailCloseBtn.addEventListener("click", closeDishDetail);
  if (detailBackdrop) {
    detailBackdrop.addEventListener("click", (e) => {
      if (e.target === detailBackdrop) closeDishDetail();
    });
  }

  document.querySelectorAll("#dish-spice-chips [data-spice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeSpice = btn.dataset.spice;
      document.querySelectorAll("#dish-spice-chips [data-spice]").forEach((b) => {
        b.classList.toggle("is-selected", b === btn);
      });
    });
  });

  document.querySelectorAll("#dish-addon-chips [data-addon]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = btn.dataset.addon;
      if (selectedAddons.has(val)) {
        selectedAddons.delete(val);
        btn.classList.remove("is-selected");
      } else {
        selectedAddons.add(val);
        btn.classList.add("is-selected");
      }
    });
  });

  if (detailDecBtn) {
    detailDecBtn.addEventListener("click", () => {
      activeDetailQty = Math.max(1, activeDetailQty - 1);
      detailQtyEl.textContent = String(activeDetailQty);
      updateDetailBtnLabel();
    });
  }
  if (detailIncBtn) {
    detailIncBtn.addEventListener("click", () => {
      activeDetailQty = Math.min(20, activeDetailQty + 1);
      detailQtyEl.textContent = String(activeDetailQty);
      updateDetailBtnLabel();
    });
  }
  if (detailAddBtn) {
    detailAddBtn.addEventListener("click", () => {
      if (activeDetailItemId === null) return;
      const item = itemMap.get(activeDetailItemId);
      const parts = [];
      if (activeSpice && activeSpice !== "Regular") parts.push(activeSpice);
      selectedAddons.forEach((a) => parts.push(a));
      const freeNote = detailNoteInput.value.trim();
      if (freeNote) parts.push(freeNote);
      const composedNote = parts.join(" · ").slice(0, 200);
      updateCartQty(
        activeDetailItemId,
        activeDetailQty,
        composedNote,
        Array.from(selectedPaidAddonIds)
      );
      closeDishDetail();
      if (item) showToast(`${item.name} (${activeDetailQty}×) ${lang === "hi" ? "ऑर्डर में जोड़ा गया" : "added to order"}`);
    });
  }

  if (openCartBtn) {
    openCartBtn.addEventListener("click", () => {
      openDockDrawer("cart");
    });
  }
  const profileOpenOrdersBtn = document.getElementById("profile-open-orders-btn");
  if (profileOpenOrdersBtn) {
    profileOpenOrdersBtn.addEventListener("click", () => {
      if (profileBackdrop) profileBackdrop.hidden = true;
      openDockDrawer("orders");
    });
  }
  const profileUpdateForm = document.getElementById("profile-update-form");
  const profileNameInput = document.getElementById("profile-name-input");
  const profileSaveBtn = document.getElementById("profile-save-btn");
  const profileUpdateMsg = document.getElementById("profile-update-msg");
  if (profileUpdateForm && profileNameInput) {
    profileUpdateForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nextName = profileNameInput.value.trim();
      if (!nextName) return;
      if (profileSaveBtn) profileSaveBtn.disabled = true;
      if (profileUpdateMsg) profileUpdateMsg.hidden = true;
      try {
        const res = await fetch("/api/profile/update/", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
          body: JSON.stringify({ name: nextName }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          if (profileUpdateMsg) {
            profileUpdateMsg.textContent = data?.error?.message || "Could not update profile.";
            profileUpdateMsg.style.color = "#B91C1C";
            profileUpdateMsg.hidden = false;
          }
          return;
        }
        const newName = data.data.name;
        const newInitial = data.data.initial;
        const titleEl = document.getElementById("profile-drawer-title");
        const navNameEl = document.getElementById("topbar-profile-name");
        const navAvatarEl = document.getElementById("topbar-profile-avatar");
        const drawerAvatarEl = document.getElementById("drawer-profile-avatar");
        if (titleEl) titleEl.textContent = newName;
        if (navNameEl) navNameEl.textContent = newName.length > 12 ? newName.slice(0, 11) + "…" : newName;
        if (navAvatarEl) navAvatarEl.textContent = newInitial;
        if (drawerAvatarEl) drawerAvatarEl.textContent = newInitial;
        if (profileUpdateMsg) {
          profileUpdateMsg.textContent = lang === "hi" ? "प्रोफ़ाइल अपडेट हो गई!" : "Profile updated!";
          profileUpdateMsg.style.color = "#15803D";
          profileUpdateMsg.hidden = false;
        }
        showToast(lang === "hi" ? "प्रोफ़ाइल सेव हो गई" : "Profile saved");
      } catch (_err) {
        if (profileUpdateMsg) {
          profileUpdateMsg.textContent = "Network error. Try again.";
          profileUpdateMsg.style.color = "#B91C1C";
          profileUpdateMsg.hidden = false;
        }
      } finally {
        if (profileSaveBtn) profileSaveBtn.disabled = false;
      }
    });
  }

  // Profile Drawer toggle
  if (openProfileBtn && profileBackdrop) {
    openProfileBtn.addEventListener("click", () => {
      profileBackdrop.hidden = false;
      closeProfileBtn?.focus();
    });
    closeProfileBtn?.addEventListener("click", () => {
      profileBackdrop.hidden = true;
      openProfileBtn.focus();
    });
    profileBackdrop.addEventListener("click", (e) => {
      if (e.target === profileBackdrop) profileBackdrop.hidden = true;
    });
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
        saveCartToStorage();
        renderCartSheet();
      } else if (input.value.trim()) {
        cart.set(id, { quantity: 1, note: input.value.slice(0, 200) });
        saveCartToStorage();
        renderCardControls();
        renderStickyCart();
        renderCartSheet();
      }
    });
  });

  // Category, Dietary & Live Search Filters
  let activeCategoryId = "all";
  let vegOnly = false;
  let quickQuery = "";
  const quickSearchInput = document.getElementById("menu-live-search");

  function applyMenuFilters() {
    document.querySelectorAll("[data-category-section]").forEach((sec) => {
      const catId = sec.dataset.categoryId;
      const catMatch = activeCategoryId === "all" || catId === activeCategoryId;
      let visibleCount = 0;
      sec.querySelectorAll("[data-item-card]").forEach((card) => {
        const foodMatch = !vegOnly || card.dataset.foodType === "veg";
        const hay = card.dataset.search || "";
        const searchMatch = !quickQuery || hay.includes(quickQuery);
        const show = catMatch && foodMatch && searchMatch;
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
        b.classList.toggle("is-active", b.dataset.filterCat === activeCategoryId);
      });
      applyMenuFilters();
    });
  });

  function toggleVegOnly() {
    vegOnly = !vegOnly;
    ["veg-only-btn", "mobile-veg-only-btn"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.classList.toggle("is-active", vegOnly);
        el.setAttribute("aria-pressed", String(vegOnly));
      }
    });
    applyMenuFilters();
  }

  document.getElementById("veg-only-btn")?.addEventListener("click", toggleVegOnly);
  document.getElementById("mobile-veg-only-btn")?.addEventListener("click", toggleVegOnly);

  if (quickSearchInput) {
    quickSearchInput.addEventListener("input", () => {
      quickQuery = quickSearchInput.value.trim().toLowerCase();
      applyMenuFilters();
    });
  }

  // Mobile Cart bottom sheet open/close
  function openCart() {
    if (cartErrorEl) cartErrorEl.hidden = true;
    renderCartSheet();
    cartBackdrop.hidden = false;
    closeCartBtn.focus();
  }
  function closeCart() {
    cartBackdrop.hidden = true;
    if (!stickyBar.hidden) openCartBtn.focus();
  }
  closeCartBtn?.addEventListener("click", closeCart);
  cartBackdrop?.addEventListener("click", (e) => {
    if (e.target === cartBackdrop) closeCart();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (cartBackdrop && !cartBackdrop.hidden) closeCart();
      if (detailBackdrop && !detailBackdrop.hidden) closeDishDetail();
      if (profileBackdrop && !profileBackdrop.hidden) profileBackdrop.hidden = true;
      if (aiModalBackdrop && !aiModalBackdrop.hidden) closeAiModal();
      if (dockEl && dockEl.classList.contains("is-open")) closeDockDrawer();
    }
  });

  // Shared Place Order handler (BR-11..15, T-03, T-04)
  async function handlePlaceOrder(errEl, btnEl, closeSheetOnSuccess) {
    if (cart.size === 0) return;
    if (errEl) errEl.hidden = true;
    btnEl.disabled = true;
    btnEl.textContent = tr("placing_order", "Placing order...");

    const items = [];
    cart.forEach((entry, id) => {
      items.push({
        menu_item_id: id,
        quantity: entry.quantity,
        note: entry.note || "",
        addon_ids: entry.addonIds || [],
      });
    });

    const isParcel = Boolean(
      (parcelCheckbox && parcelCheckbox.checked) ||
        (desktopParcelCheckbox && desktopParcelCheckbox.checked)
    );
    const orderType = !isDineIn ? "takeaway" : isParcel ? "takeaway" : "dine_in";

    try {
      const resp = await fetchWithTimeout(
        "/api/orders/",
        {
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
        },
        8000
      );
      const data = await safeParseJson(resp);
      if (!resp.ok || !data || !data.ok) {
        const msg =
          data?.error?.message ||
          (resp.status === 403
            ? "Session refreshed — please reload this page once and tap Place Order again."
            : "Could not place order. Please try again.");
        if (errEl) {
          errEl.textContent = msg;
          errEl.hidden = false;
        }
        renderStickyCart();
        btnEl.disabled = false;
        return;
      }

      cart.clear();
      saveCartToStorage();
      resetClientRequestId();
      if (parcelCheckbox) parcelCheckbox.checked = false;
      if (desktopParcelCheckbox) desktopParcelCheckbox.checked = false;
      document.querySelectorAll("[data-note-input]").forEach((inp) => {
        inp.value = "";
      });
      renderCardControls();
      renderStickyCart();
      renderCartSheet();
      if (closeSheetOnSuccess) closeCart();
      setActiveDockTab("orders");
      showToast("Order placed and sent!");
      await fetchSessionStatus();
    } catch (_err) {
      if (errEl) {
        errEl.textContent = "Network error while placing order. Tap Place Order to retry safely.";
        errEl.hidden = false;
      }
      renderStickyCart();
      btnEl.disabled = false;
    }
  }

  placeOrderBtn?.addEventListener("click", () => handlePlaceOrder(cartErrorEl, placeOrderBtn, true));
  desktopPlaceOrderBtn?.addEventListener("click", () =>
    handlePlaceOrder(desktopCartErrorEl, desktopPlaceOrderBtn, false)
  );

  // Render live orders timeline safely with textContent
  function renderOrdersStatus(statusObj) {
    sessionStatus = statusObj;
    if (verifyBannerEl) {
      verifyBannerEl.hidden = !statusObj.is_dine_in || statusObj.table_verified;
    }
    if (runningTotalEl) {
      runningTotalEl.textContent = formatINR(statusObj.running_subtotal || "0.00");
    }
    if (typeof statusObj.customer_loyalty_points === "number") {
      const pts = statusObj.customer_loyalty_points;
      if (pointsPillEl) pointsPillEl.textContent = `${pts} pts`;
      if (profilePointsValEl) profilePointsValEl.textContent = `${pts} pts`;
      if (profileLoyaltyBarEl) profileLoyaltyBarEl.style.width = `${Math.min(100, pts)}%`;
      if (profileLoyaltyHintEl) {
        profileLoyaltyHintEl.textContent =
          pts >= 100
            ? "100+ points unlocked — redeem for ₹50 off before GST on your bill!"
            : "Earn 1 point per ₹10 paid. Reach 100 points to unlock ₹50 off.";
      }
    }
    if (statusObj.bill && Number(statusObj.bill.points_redeemed || 0) > 0) {
      redeemChecked = true;
    }

    const orders = statusObj.orders || [];
    if (dockOrdersCountEl) dockOrdersCountEl.textContent = String(orders.length);
    if (topbarOrdersCountEl) topbarOrdersCountEl.textContent = String(orders.length);
    if (railOrdersBadgeEl) railOrdersBadgeEl.textContent = String(orders.length);

    const activeInsideRate =
      ordersContainer.contains(document.activeElement) &&
      Boolean(document.activeElement && document.activeElement.closest(".rate-inline-box"));
    if (openRateItemId !== null || activeInsideRate) {
      renderBillPanel(statusObj);
      renderSupportPanel(statusObj);
      renderStickyCart();
      return;
    }

    ordersContainer.textContent = "";
    if (orders.length === 0) {
      const empty = document.createElement("p");
      empty.className = "card-subtitle";
      empty.textContent = "No orders placed yet. Add dishes to send your first order.";
      ordersContainer.appendChild(empty);
      renderBillPanel(statusObj);
      renderSupportPanel(statusObj);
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
          : "pill-tag tag-pill--highlight";
      badge.textContent = order.status_label;

      head.append(title, badge);
      card.appendChild(head);

      const ul = document.createElement("ul");
      ul.className = "order-items-mini";
      order.items.forEach((oi) => {
        const li = document.createElement("li");
        let text = `${oi.quantity}× ${oi.name} · ${formatINR(oi.line_total)}`;
        if (oi.note) text += ` (${oi.note})`;
        if (oi.is_cancelled) text += " [Cancelled]";
        li.textContent = text;

        if (oi.feedback) {
          const rateRow = document.createElement("div");
          rateRow.className = "order-item-rate-row";
          const pill = document.createElement("span");
          pill.className = "rating-pill";
          pill.textContent = oi.feedback.comment
            ? `Rated ${oi.feedback.rating}/5 · ${oi.feedback.comment}`
            : `Rated ${oi.feedback.rating}/5`;
          rateRow.appendChild(pill);
          li.appendChild(rateRow);
        } else if (oi.can_rate) {
          const rateRow = document.createElement("div");
          rateRow.className = "order-item-rate-row";
          if (openRateItemId === oi.id) {
            rateRow.appendChild(buildInlineRateWidget(oi));
          } else {
            const rateBtn = document.createElement("button");
            rateBtn.type = "button";
            rateBtn.className = "note-toggle-btn";
            rateBtn.textContent = "Rate Dish";
            rateBtn.addEventListener("click", () => {
              openRateItemId = oi.id;
              renderOrdersStatus(sessionStatus);
            });
            rateRow.appendChild(rateBtn);
          }
          li.appendChild(rateRow);
        }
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
        const secs = Math.max(0, Number(order.cancel_seconds_left || 0));
        const minsPart = Math.floor(secs / 60);
        const secsPart = String(secs % 60).padStart(2, "0");
        const cancelLabel = `${tr("cancel_order", "Cancel Order")} (${minsPart}:${secsPart})`;
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn-danger-outline";
        cancelBtn.textContent = cancelLabel;
        cancelBtn.addEventListener("click", async () => {
          cancelBtn.disabled = true;
          cancelBtn.textContent = tr("cancelling", "Cancelling...");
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
            cancelBtn.textContent = cancelLabel;
          }
        });
        card.appendChild(cancelBtn);
      }

      ordersContainer.appendChild(card);
    });
    renderBillPanel(statusObj);
    renderSupportPanel(statusObj);
    renderStickyCart();
  }

  function buildStarSvg(filled) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", filled ? "#D97706" : "none");
    svg.setAttribute("stroke", filled ? "#D97706" : "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("aria-hidden", "true");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poly.setAttribute("points", "12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2");
    svg.appendChild(poly);
    return svg;
  }

  function buildInlineRateWidget(oi) {
    const draft = ratingDrafts.get(oi.id) || { rating: 5, comment: "" };
    const box = document.createElement("div");
    box.className = "rate-inline-box";

    const errEl = document.createElement("p");
    errEl.className = "alert alert-error";
    errEl.hidden = true;

    const starsRow = document.createElement("div");
    starsRow.className = "rate-stars-row";
    const renderStars = () => {
      starsRow.textContent = "";
      for (let r = 1; r <= 5; r += 1) {
        const sb = document.createElement("button");
        sb.type = "button";
        sb.className = `rate-star-btn${r <= draft.rating ? " is-selected" : ""}`;
        sb.setAttribute("aria-label", `Rate ${r} stars`);
        sb.appendChild(buildStarSvg(r <= draft.rating));
        sb.addEventListener("click", () => {
          draft.rating = r;
          ratingDrafts.set(oi.id, draft);
          renderStars();
        });
        starsRow.appendChild(sb);
      }
    };
    renderStars();

    const input = document.createElement("input");
    input.type = "text";
    input.maxLength = 500;
    input.className = "note-input";
    input.placeholder = "Optional review comment...";
    input.value = draft.comment || "";
    input.addEventListener("input", () => {
      draft.comment = input.value;
      ratingDrafts.set(oi.id, draft);
    });

    const btnRow = document.createElement("div");
    btnRow.className = "waiter-card-actions";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-secondary";
    cancelBtn.textContent = "Cancel";
    cancelBtn.addEventListener("click", () => {
      openRateItemId = null;
      renderOrdersStatus(sessionStatus);
    });

    const submitBtn = document.createElement("button");
    submitBtn.type = "button";
    submitBtn.className = "btn btn-primary";
    submitBtn.textContent = "Submit Rating";
    submitBtn.addEventListener("click", async () => {
      submitBtn.disabled = true;
      errEl.hidden = true;
      const ok = await postBillingJson(
        "/api/feedback/",
        {
          order_item_id: oi.id,
          rating: draft.rating,
          comment: (draft.comment || "").trim(),
        },
        errEl
      );
      if (ok) {
        openRateItemId = null;
        ratingDrafts.delete(oi.id);
        showToast("Thanks for rating!");
        await fetchSessionStatus();
      } else {
        submitBtn.disabled = false;
      }
    });

    btnRow.append(cancelBtn, submitBtn);
    box.append(errEl, starsRow, input, btnRow);
    return box;
  }

  function openSupportModal(mode, categories) {
    if (!supportModal) return;
    activeSupportMode = mode;
    supportModalErr.hidden = true;
    supportDescInput.value = "";
    supportCatSelect.textContent = "";

    const serviceCat = categories.find((c) => c.is_service_request);
    const issueCats = categories.filter((c) => !c.is_service_request);

    if (mode === "call_waiter") {
      supportModalTitle.textContent = "Call Waiter";
      supportModalSub.textContent = "Let your floor team know what you need (note optional).";
      supportCatWrap.hidden = true;
      if (serviceCat) {
        const opt = document.createElement("option");
        opt.value = String(serviceCat.id);
        opt.textContent = serviceCat.name;
        supportCatSelect.appendChild(opt);
      }
      supportDescLabel.textContent = "Quick Note (optional)";
      supportDescInput.placeholder = "e.g. Extra water, spoons, tissues";
      supportDescInput.required = false;
    } else {
      supportModalTitle.textContent = "Report an Issue";
      supportModalSub.textContent = "Our staff will review and respond directly to your table.";
      supportCatWrap.hidden = false;
      issueCats.forEach((c) => {
        const opt = document.createElement("option");
        opt.value = String(c.id);
        opt.textContent = c.name;
        supportCatSelect.appendChild(opt);
      });
      supportDescLabel.textContent = "Describe the Issue";
      supportDescInput.placeholder = "Tell us what happened...";
      supportDescInput.required = true;
    }
    supportModal.hidden = false;
    supportDescInput.focus();
  }

  if (supportModalCancel) {
    supportModalCancel.addEventListener("click", () => {
      supportModal.hidden = true;
    });
  }
  if (supportModal) {
    supportModal.addEventListener("click", (e) => {
      if (e.target === supportModal) supportModal.hidden = true;
    });
  }
  if (supportModalForm) {
    supportModalForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      supportModalErr.hidden = true;
      const categoryId = Number(supportCatSelect.value);
      const desc = supportDescInput.value.trim();
      if (activeSupportMode === "complaint" && !desc) {
        supportModalErr.textContent = "Please describe your issue.";
        supportModalErr.hidden = false;
        return;
      }
      supportModalSubmit.disabled = true;
      const out = await postBillingJson(
        "/api/complaints/",
        {
          session_id: sessionId,
          category_id: categoryId,
          description: desc,
        },
        supportModalErr
      );
      supportModalSubmit.disabled = false;
      if (out) {
        supportModal.hidden = true;
        showToast("Request sent to floor team");
        await fetchSessionStatus();
      }
    });
  }

  function renderSupportPanel(statusObj) {
    if (!supportPanelEl) return;
    supportPanelEl.textContent = "";
    const canComplain = Boolean(statusObj.can_complain);
    const list = statusObj.complaints || [];
    const categories = statusObj.complaint_categories || [];
    if (!canComplain && list.length === 0) return;

    const card = document.createElement("article");
    card.className = "bill-card";

    const head = document.createElement("div");
    head.className = "bill-card-head";
    const h = document.createElement("h3");
    h.className = "waiter-card-title";
    h.textContent = "Service & Support";
    head.appendChild(h);
    card.appendChild(head);

    if (canComplain) {
      const btnGrid = document.createElement("div");
      btnGrid.className = "support-actions-grid";

      const callBtn = document.createElement("button");
      callBtn.type = "button";
      callBtn.className = "btn btn-secondary";
      callBtn.disabled = Boolean(statusObj.has_open_call_waiter);
      callBtn.textContent = statusObj.has_open_call_waiter ? "Waiter Called" : "Call Waiter";
      callBtn.addEventListener("click", () => openSupportModal("call_waiter", categories));

      const issueBtn = document.createElement("button");
      issueBtn.type = "button";
      issueBtn.className = "btn btn-secondary";
      issueBtn.textContent = "Report Issue";
      issueBtn.addEventListener("click", () => openSupportModal("complaint", categories));

      btnGrid.append(callBtn, issueBtn);
      card.appendChild(btnGrid);
    }

    if (list.length > 0) {
      const itemsWrap = document.createElement("div");
      itemsWrap.className = "support-list";
      list.forEach((c) => {
        const row = document.createElement("div");
        row.className = "support-item-row";

        const rHead = document.createElement("div");
        rHead.className = "support-item-head";
        const catEl = document.createElement("strong");
        catEl.textContent = c.category_name;
        const stBadge = document.createElement("span");
        stBadge.className =
          c.status === "resolved"
            ? "waiter-badge waiter-badge--leaf"
            : c.status === "acknowledged"
            ? "waiter-badge waiter-badge--turmeric"
            : "waiter-badge waiter-badge--steel";
        stBadge.textContent = c.status_label;
        rHead.append(catEl, stBadge);
        row.appendChild(rHead);

        if (c.description) {
          const d = document.createElement("div");
          d.className = "field-helper";
          d.textContent = c.description;
          row.appendChild(d);
        }
        if (c.resolution_note) {
          const rn = document.createElement("div");
          rn.className = "field-helper";
          rn.textContent = `Staff note: ${c.resolution_note}`;
          row.appendChild(rn);
        }
        itemsWrap.appendChild(row);
      });
      card.appendChild(itemsWrap);
    }

    supportPanelEl.appendChild(card);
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
    try {
      const res = await fetchWithTimeout(
        url,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify(bodyObj || {}),
        },
        8000
      );
      const data = await safeParseJson(res);
      if (!res.ok || !data || !data.ok) {
        if (errEl) {
          errEl.textContent =
            data?.error?.message ||
            (res.status === 403
              ? "Session refreshed — please reload this page once and retry."
              : "Billing request failed.");
          errEl.hidden = false;
        }
        return null;
      }
      return data.data;
    } catch (_e) {
      if (errEl) {
        errEl.textContent = "Network timeout. Please check connection and retry.";
        errEl.hidden = false;
      }
      return null;
    }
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
        showToast("Payment settled!");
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
            showToast("Payment confirmed!");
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
        theme: { color: "#C84B31" },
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
      return;
    }

    const activeOrders = (statusObj.orders || []).filter((o) => o.status !== "cancelled");
    if (statusObj.status === "active" && activeOrders.length > 0) {
      const hintCard = document.createElement("article");
      hintCard.className = "bill-card";
      const hint = document.createElement("p");
      hint.className = "field-helper";
      if (!statusObj.is_owner) {
        hint.textContent = "Only the table owner can request and pay the final bill.";
      } else if (statusObj.is_dine_in) {
        hint.textContent = "Bill unlocks automatically once all active dishes are marked served by your waiter.";
      } else {
        hint.textContent = "Pay button unlocks as soon as kitchen accepts your waiting takeaway order.";
      }
      hintCard.appendChild(hint);
      billPanelEl.appendChild(hintCard);
    }
  }

  function showPollNotice(message, isTerminal = false) {
    if (menuSyncPillEl && menuSyncTextEl) {
      menuSyncPillEl.classList.add("is-error");
      menuSyncTextEl.textContent = isTerminal ? "Session Ended" : "Reconnecting...";
    }
    if (pollErrorEl) {
      const textNode = pollErrorEl.querySelector("span") || pollErrorEl;
      textNode.textContent = message;
      pollErrorEl.hidden = false;
    }
  }

  async function fetchSessionStatus() {
    if (!sessionId || sessionEnded || pollInFlight) return;
    pollInFlight = true;
    try {
      const resp = await fetchWithTimeout(
        `/api/sessions/${sessionId}/status/?lang=${encodeURIComponent(lang)}`
      );
      if (resp.status === 401) {
        sessionEnded = true;
        showPollNotice("Your login session expired. Please sign in again to continue.", true);
        return;
      }
      if (resp.status === 404) {
        sessionEnded = true;
        saveCartToStorage();
        showPollNotice("This dining session is no longer active.", true);
        return;
      }
      if (!resp.ok) throw new Error("Poll failed");
      const data = await safeParseJson(resp);
      if (!data || !data.ok) throw new Error("Payload error");

      pollFailures = 0;
      if (menuSyncPillEl && menuSyncTextEl) {
        menuSyncPillEl.classList.remove("is-error");
        menuSyncTextEl.textContent = "Live";
      }
      if (pollErrorEl) pollErrorEl.hidden = true;
      renderOrdersStatus(data.data);
      if (data.data.status === "paid" || data.data.status === "closed") {
        cart.clear();
        saveCartToStorage();
        renderCartSheet();
      }
    } catch (_e) {
      pollFailures += 1;
      if (pollFailures >= 2) {
        showPollNotice("Connection lost, retrying automatically...");
      }
    } finally {
      pollInFlight = false;
    }
  }

  function scheduleNextPoll() {
    if (pollTimer) window.clearTimeout(pollTimer);
    if (document.hidden || sessionEnded) return;
    pollTimer = window.setTimeout(async () => {
      await fetchSessionStatus();
      scheduleNextPoll();
    }, POLL_INTERVAL_MS);
  }

  if (menuRefreshBtn) {
    menuRefreshBtn.addEventListener("click", async () => {
      menuRefreshBtn.disabled = true;
      menuRefreshBtn.textContent = "Syncing...";
      await fetchSessionStatus();
      menuRefreshBtn.disabled = false;
      menuRefreshBtn.textContent = "Refresh";
      scheduleNextPoll();
    });
  }

  window.addEventListener("online", () => {
    fetchSessionStatus().then(scheduleNextPoll);
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      fetchSessionStatus().then(scheduleNextPoll);
    } else if (pollTimer) {
      window.clearTimeout(pollTimer);
    }
  });

  // User-friendly AI Dish Assistant (BR-45, BR-46, textContent only)
  const aiJumpBtn = document.getElementById("ai-jump-btn");
  const aiSubmitBtn = document.getElementById("ai-submit-btn");
  const aiModeBadge = document.getElementById("ai-mode-badge");

  if (aiJumpBtn && aiInput) {
    aiJumpBtn.addEventListener("click", () => {
      aiInput.scrollIntoView({ behavior: "smooth", block: "center" });
      window.setTimeout(() => aiInput.focus(), 250);
    });
  }

  async function runAssistantSearch(rawQuery) {
    if (!aiForm) return;
    const query = (rawQuery || "").trim();
    aiList.textContent = "";
    aiSummary.textContent = "Finding the best available dishes...";
    if (aiModeBadge) aiModeBadge.hidden = true;
    aiPanel.hidden = false;
    if (aiSubmitBtn) {
      aiSubmitBtn.disabled = true;
      aiSubmitBtn.textContent = "Thinking...";
    }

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

      if (aiModeBadge) {
        aiModeBadge.textContent = payload.data.source === "llm" ? "AI Match" : "Smart Search";
        aiModeBadge.hidden = false;
      }
      aiSummary.textContent = payload.data.summary;

      (payload.data.items || []).forEach((it) => {
        const row = document.createElement("div");
        row.className = "ai-result-card";

        const thumb = document.createElement("img");
        thumb.src = it.image_url || "/static/img/dish-placeholder.svg";
        thumb.alt = it.name;
        thumb.width = 52;
        thumb.height = 52;
        thumb.className = "ai-result-thumb";
        thumb.onerror = () => {
          thumb.src = "/static/img/dish-placeholder.svg";
        };
        row.appendChild(thumb);

        const info = document.createElement("div");
        info.className = "ai-result-info";
        info.style.cursor = "pointer";
        const nm = document.createElement("strong");
        nm.textContent = `${it.name} · ${formatINR(it.price)}`;
        info.appendChild(nm);

        const metaLine = document.createElement("div");
        metaLine.className = "ai-result-meta";
        const catSpan = document.createElement("span");
        catSpan.className = "tag-pill";
        catSpan.textContent = it.category_name || "Dish";
        metaLine.appendChild(catSpan);
        if (it.rating_avg) {
          const ratSpan = document.createElement("span");
          ratSpan.className = "dish-rating-badge";
          ratSpan.textContent = `★ ${it.rating_avg} (${it.rating_count})`;
          metaLine.appendChild(ratSpan);
        }
        info.appendChild(metaLine);

        if (it.description) {
          const desc = document.createElement("div");
          desc.className = "field-helper";
          desc.textContent = it.description;
          info.appendChild(desc);
        }
        info.addEventListener("click", () => {
          closeAiModal();
          openDishDetail(it.id);
        });

        const add = document.createElement("button");
        add.type = "button";
        add.className = "add-btn";
        const syncAddLabel = () => {
          const curQty = cart.get(it.id)?.quantity || 0;
          add.textContent = curQty > 0 ? `+ (${curQty})` : tr("add_btn", "+ Add");
        };
        syncAddLabel();
        add.addEventListener("click", () => {
          const cur = cart.get(it.id);
          updateCartQty(it.id, (cur ? cur.quantity : 0) + 1);
          syncAddLabel();
          showToast(`${it.name} ${lang === "hi" ? "कार्ट में जोड़ा गया" : "added to cart"}`);
        });

        row.append(info, add);
        aiList.appendChild(row);
      });
    } catch (_err) {
      aiSummary.textContent = "Network error during search. Try again.";
    } finally {
      if (aiSubmitBtn) {
        aiSubmitBtn.disabled = false;
        aiSubmitBtn.textContent = "Ask AI";
      }
    }
  }

  if (aiForm) {
    aiForm.addEventListener("submit", (e) => {
      e.preventDefault();
      runAssistantSearch(aiInput.value);
    });
  }

  document.querySelectorAll("[data-ai-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (!aiInput) return;
      aiInput.value = chip.dataset.aiPrompt || "";
      runAssistantSearch(aiInput.value);
    });
  });

  if (aiClearBtn) {
    aiClearBtn.addEventListener("click", () => {
      aiInput.value = "";
      aiPanel.hidden = true;
      if (aiModeBadge) aiModeBadge.hidden = true;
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
      saveCartToStorage();
      resetClientRequestId();
    } catch (_err) {
      // Ignore malformed reorder storage
    }
  }

  restoreCartFromStorage();
  applyPendingReorderCart();
  renderCardControls();
  renderOrdersStatus(sessionStatus);
  renderCartSheet();
  scheduleNextPoll();
});
