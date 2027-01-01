document.addEventListener("DOMContentLoaded", () => {
  const root = document.getElementById("waiter-assist-app");
  if (!root) return;

  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const phoneEl = document.getElementById("assist-phone");
  const nameEl = document.getElementById("assist-name");
  const tableWrapEl = document.getElementById("assist-table-wrap");
  const tableEl = document.getElementById("assist-table");
  const parcelWrapEl = document.getElementById("assist-parcel-wrap");
  const parcelEl = document.getElementById("assist-parcel");
  const searchEl = document.getElementById("assist-search");
  const summaryCountEl = document.getElementById("assist-summary-count");
  const summaryTotalEl = document.getElementById("assist-summary-total");
  const submitBtn = document.getElementById("assist-submit-btn");
  const errorEl = document.getElementById("assist-error");
  const successEl = document.getElementById("assist-success");
  const trayPreviewEl = document.getElementById("assist-tray-preview");
  const clearBtn = document.getElementById("assist-clear-btn");
  const vegBtn = document.getElementById("assist-veg-btn");

  let mode = "dine_in";
  let activeCat = "all";
  let vegOnly = false;
  const cart = new Map();
  let clientRequestId = makeUuid();

  function makeUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0;
      const v = c === "x" ? r : (r & 0x3) | 0x8;
      return v.toString(16);
    });
  }

  function prefillFromTableOption() {
    if (mode !== "dine_in") return;
    const opt = tableEl.options[tableEl.selectedIndex];
    if (!opt) return;
    const phone = opt.dataset.phone || "";
    const name = opt.dataset.name || "";
    if (phone) phoneEl.value = phone;
    if (name) nameEl.value = name;
  }

  tableEl.addEventListener("change", prefillFromTableOption);
  prefillFromTableOption();

  document.querySelectorAll("[data-assist-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      mode = btn.dataset.assistMode;
      document.querySelectorAll("[data-assist-mode]").forEach((b) => {
        b.classList.toggle("is-active", b.dataset.assistMode === mode);
      });
      const isDineIn = mode === "dine_in";
      tableWrapEl.hidden = !isDineIn;
      parcelWrapEl.hidden = !isDineIn;
    });
  });

  function updateSummary() {
    let totalCount = 0;
    let totalAmount = 0;
    cart.forEach((entry) => {
      totalCount += entry.quantity;
      totalAmount += entry.quantity * entry.price;
    });
    summaryCountEl.textContent = `${totalCount} item${totalCount === 1 ? "" : "s"}`;
    summaryTotalEl.textContent = `₹${totalAmount.toFixed(2)}`;
    submitBtn.disabled = totalCount === 0;

    if (clearBtn) clearBtn.hidden = totalCount === 0;
    if (trayPreviewEl) {
      trayPreviewEl.textContent = "";
      if (cart.size === 0) {
        const p = document.createElement("p");
        p.className = "field-helper";
        p.textContent = "No dishes selected yet. Tap + on dishes to build the order.";
        trayPreviewEl.appendChild(p);
      } else {
        cart.forEach((entry) => {
          const line = document.createElement("div");
          line.className = "cart-line-row";
          const left = document.createElement("div");
          const nm = document.createElement("strong");
          nm.textContent = `${entry.quantity}× ${entry.name}`;
          left.appendChild(nm);
          if (entry.note) {
            const nt = document.createElement("div");
            nt.className = "field-helper";
            nt.textContent = entry.note;
            left.appendChild(nt);
          }
          const pr = document.createElement("span");
          pr.className = "field-helper tabular-nums";
          pr.textContent = `₹${(entry.quantity * entry.price).toFixed(2)}`;
          line.append(left, pr);
          trayPreviewEl.appendChild(line);
        });
      }
    }
  }

  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      cart.clear();
      document.querySelectorAll("[data-assist-qty]").forEach((el) => (el.textContent = "0"));
      document.querySelectorAll("[data-assist-note]").forEach((el) => {
        el.value = "";
        el.hidden = true;
      });
      clientRequestId = makeUuid();
      updateSummary();
    });
  }

  document.querySelectorAll("[data-assist-dish]").forEach((row) => {
    const itemId = Number(row.dataset.id);
    const name = row.dataset.name || "";
    const price = parseFloat(row.dataset.price || "0");
    const qtyEl = row.querySelector(`[data-assist-qty="${itemId}"]`);
    const noteEl = row.querySelector(`[data-assist-note="${itemId}"]`);
    const incBtn = row.querySelector(`[data-assist-inc="${itemId}"]`);
    const decBtn = row.querySelector(`[data-assist-dec="${itemId}"]`);

    function syncRow() {
      const entry = cart.get(itemId);
      const q = entry ? entry.quantity : 0;
      qtyEl.textContent = String(q);
      noteEl.hidden = q === 0;
      clientRequestId = makeUuid();
      updateSummary();
    }

    incBtn.addEventListener("click", () => {
      const cur = cart.get(itemId) || { menu_item_id: itemId, name, price, quantity: 0, note: "" };
      if (cur.quantity >= 20) return;
      cur.quantity += 1;
      cart.set(itemId, cur);
      syncRow();
    });

    decBtn.addEventListener("click", () => {
      const cur = cart.get(itemId);
      if (!cur) return;
      cur.quantity -= 1;
      if (cur.quantity <= 0) {
        cart.delete(itemId);
      }
      syncRow();
    });

    noteEl.addEventListener("input", () => {
      const cur = cart.get(itemId);
      if (cur) {
        cur.note = noteEl.value.trim();
        clientRequestId = makeUuid();
      }
    });
  });

  function applyAssistFilters() {
    const q = (searchEl.value || "").trim().toLowerCase();
    document.querySelectorAll("[data-assist-dish]").forEach((row) => {
      const hay = row.dataset.search || "";
      const catMatch = activeCat === "all" || row.dataset.catId === activeCat;
      const vegMatch = !vegOnly || row.dataset.foodType === "veg";
      const searchMatch = !q || hay.includes(q);
      row.hidden = !(catMatch && vegMatch && searchMatch);
    });
  }

  searchEl.addEventListener("input", applyAssistFilters);

  document.querySelectorAll("[data-assist-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCat = btn.dataset.assistCat;
      document.querySelectorAll("[data-assist-cat]").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
      });
      applyAssistFilters();
    });
  });

  if (vegBtn) {
    vegBtn.addEventListener("click", () => {
      vegOnly = !vegOnly;
      vegBtn.classList.toggle("is-active", vegOnly);
      vegBtn.setAttribute("aria-pressed", String(vegOnly));
      applyAssistFilters();
    });
  }

  submitBtn.addEventListener("click", async () => {
    errorEl.hidden = true;
    successEl.hidden = true;

    const items = Array.from(cart.values()).map((it) => ({
      menu_item_id: it.menu_item_id,
      quantity: it.quantity,
      note: it.note || "",
    }));
    const payload = {
      phone_number: phoneEl.value.trim(),
      customer_name: nameEl.value.trim(),
      mode,
      table_id: mode === "dine_in" ? tableEl.value || null : null,
      order_type: mode === "dine_in" && parcelEl.checked ? "takeaway" : mode,
      client_request_id: clientRequestId,
      items,
    };

    submitBtn.disabled = true;
    try {
      const res = await fetch("/waiter/assist/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken,
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        errorEl.textContent = data?.error?.message || "Could not place assisted order.";
        errorEl.hidden = false;
        submitBtn.disabled = cart.size === 0;
        return;
      }

      const ord = data.data.order;
      const codePart = data.data.join_code ? ` · Join Code: ${data.data.join_code}` : "";
      successEl.textContent = `Order #${ord.id} sent directly to kitchen${codePart}. Redirecting to floor queue...`;
      successEl.hidden = false;
      window.setTimeout(() => {
        window.location.href = "/waiter/";
      }, 900);
    } catch (_err) {
      errorEl.textContent = "Network error while sending order. Tap Place Assisted Order to retry safely.";
      errorEl.hidden = false;
      submitBtn.disabled = cart.size === 0;
    }
  });

  updateSummary();
});
