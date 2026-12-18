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

  let mode = "dine_in";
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
    if (phone && !phoneEl.value.trim()) phoneEl.value = phone;
    if (name && !nameEl.value.trim()) nameEl.value = name;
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

  searchEl.addEventListener("input", () => {
    const q = (searchEl.value || "").trim().toLowerCase();
    document.querySelectorAll("[data-assist-dish]").forEach((row) => {
      const hay = row.dataset.search || "";
      row.hidden = Boolean(q) && !hay.includes(q);
    });
  });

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
