document.addEventListener("DOMContentLoaded", () => {
  const app = document.getElementById("orders-history-app");
  if (!app) return;

  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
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

  function createStarSvg(filled) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", filled ? "#E3A21A" : "none");
    svg.setAttribute("stroke", filled ? "#E3A21A" : "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("aria-hidden", "true");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poly.setAttribute("points", "12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2");
    svg.appendChild(poly);
    return svg;
  }

  document.querySelectorAll("[data-rate-item-id]").forEach((slot) => {
    const itemId = Number(slot.dataset.rateItemId);
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "note-toggle-btn";
    openBtn.textContent = "Rate Dish";
    slot.appendChild(openBtn);

    openBtn.addEventListener("click", () => {
      slot.textContent = "";
      let selected = 5;
      const box = document.createElement("div");
      box.className = "rate-inline-box";

      const starsRow = document.createElement("div");
      starsRow.className = "rate-stars-row";
      const renderStars = () => {
        starsRow.textContent = "";
        for (let r = 1; r <= 5; r += 1) {
          const sb = document.createElement("button");
          sb.type = "button";
          sb.className = `rate-star-btn${r <= selected ? " is-selected" : ""}`;
          sb.setAttribute("aria-label", `Rate ${r} stars`);
          sb.appendChild(createStarSvg(r <= selected));
          sb.addEventListener("click", () => {
            selected = r;
            renderStars();
          });
          starsRow.appendChild(sb);
        }
      };
      renderStars();

      const commentInput = document.createElement("input");
      commentInput.type = "text";
      commentInput.maxLength = 500;
      commentInput.className = "note-input";
      commentInput.placeholder = "Optional comment...";

      const submitBtn = document.createElement("button");
      submitBtn.type = "button";
      submitBtn.className = "btn btn-primary history-btn-sm";
      submitBtn.textContent = "Submit Rating";
      submitBtn.addEventListener("click", async () => {
        submitBtn.disabled = true;
        alertEl.hidden = true;
        try {
          const res = await fetch("/api/feedback/", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRFToken": csrfToken,
            },
            body: JSON.stringify({
              order_item_id: itemId,
              rating: selected,
              comment: commentInput.value.trim(),
            }),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) {
            alertEl.textContent = data?.error?.message || "Could not submit rating.";
            alertEl.hidden = false;
            submitBtn.disabled = false;
            return;
          }
          slot.textContent = "";
          const badge = document.createElement("span");
          badge.className = "rating-pill";
          badge.textContent = data.data.feedback.comment
            ? `Rated ${data.data.feedback.rating}/5 · ${data.data.feedback.comment}`
            : `Rated ${data.data.feedback.rating}/5`;
          slot.appendChild(badge);
        } catch (_e) {
          alertEl.textContent = "Network error while submitting rating.";
          alertEl.hidden = false;
          submitBtn.disabled = false;
        }
      });

      box.append(starsRow, commentInput, submitBtn);
      slot.appendChild(box);
    });
  });
});
