document.addEventListener("DOMContentLoaded", () => {
  const app = document.getElementById("orders-history-app");
  if (!app) return;

  const hasOpenSession = app.dataset.hasOpenSession === "true";
  const alertEl = document.getElementById("history-alert");

  document.querySelectorAll("[data-reorder-order]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const orderId = btn.dataset.reorderOrder;
      alertEl.hidden = true;

      if (!hasOpenSession) {
        alertEl.textContent = "Scan a table QR code or start Takeaway first to reorder into an active session.";
        alertEl.hidden = false;
        return;
      }

      btn.disabled = true;
      btn.textContent = "Adding...";
      try {
        const res = await fetch(`/api/orders/${orderId}/reorder/`);
        const payload = await res.json();
        if (!res.ok || !payload.ok) {
          alertEl.textContent = payload?.error?.message || "Could not load order items.";
          alertEl.hidden = false;
          btn.disabled = false;
          btn.textContent = "Reorder to Cart";
          return;
        }
        const items = payload.data.items || [];
        const skipped = payload.data.skipped_items || [];
        if (items.length === 0) {
          alertEl.textContent = skipped.length
            ? `None of those items are currently available (${skipped.join(", ")}).`
            : "No available items found to reorder.";
          alertEl.hidden = false;
          btn.disabled = false;
          btn.textContent = "Reorder to Cart";
          return;
        }
        localStorage.setItem(
          "dineiq_reorder_cart",
          JSON.stringify({ items, skipped })
        );
        window.location.href = "/menu/";
      } catch (_err) {
        alertEl.textContent = "Network error while loading reorder items.";
        alertEl.hidden = false;
        btn.disabled = false;
        btn.textContent = "Reorder to Cart";
      }
    });
  });
});
