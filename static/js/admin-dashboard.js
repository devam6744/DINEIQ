document.addEventListener("DOMContentLoaded", () => {
  const root = document.getElementById("admin-dash-app");
  if (!root) return;

  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  let analytics = JSON.parse(
    document.getElementById("dash-initial-json")?.textContent || "{}"
  );

  const alertEl = document.getElementById("dash-alert");
  const errorEl = document.getElementById("dash-error");
  const dateForm = document.getElementById("dash-date-form");
  const startInput = document.getElementById("dash-start");
  const endInput = document.getElementById("dash-end");
  const refreshBtn = document.getElementById("dash-refresh-bestsellers");

  const kpiRev = document.getElementById("kpi-revenue");
  const kpiSplit = document.getElementById("kpi-split");
  const kpiBills = document.getElementById("kpi-bills");
  const kpiAvg = document.getElementById("kpi-avg");
  const kpiComplaints = document.getElementById("kpi-complaints");
  const kpiAttention = document.getElementById("kpi-attention");

  const worstListEl = document.getElementById("dash-worst-list");
  const compListEl = document.getElementById("dash-complaints-list");
  const attListEl = document.getElementById("dash-attention-list");

  let revChart = null;
  let topChart = null;

  function renderCharts(data) {
    if (typeof window.Chart === "undefined") return;
    const revCtx = document.getElementById("dash-revenue-chart");
    const topCtx = document.getElementById("dash-top-chart");

    if (revChart) revChart.destroy();
    if (topChart) topChart.destroy();

    const series = data.daily_series || { labels: [], revenue: [] };
    revChart = new window.Chart(revCtx, {
      type: "bar",
      data: {
        labels: series.labels,
        datasets: [
          {
            label: "Revenue (₹)",
            data: series.revenue,
            backgroundColor: "#1F6F4A",
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true } },
      },
    });

    const topItems = data.top_items || [];
    topChart = new window.Chart(topCtx, {
      type: "bar",
      data: {
        labels: topItems.map((i) => i.name),
        datasets: [
          {
            label: "Qty Sold",
            data: topItems.map((i) => i.quantity),
            backgroundColor: "#E3A21A",
            borderRadius: 6,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { x: { beginAtZero: true } },
      },
    });
  }

  function renderLists(data) {
    const sum = data.summary || {};
    kpiRev.textContent = `₹${sum.total_revenue || "0.00"}`;
    kpiSplit.textContent = `Cash ₹${sum.cash_revenue || "0.00"} · Online ₹${sum.online_revenue || "0.00"}`;
    kpiBills.textContent = String(sum.paid_bills || 0);
    kpiAvg.textContent = `Avg Bill: ₹${sum.avg_bill || "0.00"}`;
    kpiComplaints.textContent = String(sum.real_complaints_count || 0);
    kpiAttention.textContent = String(sum.attention_count || 0);

    worstListEl.textContent = "";
    const worst = data.worst_items || [];
    if (worst.length === 0) {
      const p = document.createElement("p");
      p.className = "field-helper";
      p.textContent = "No menu items found.";
      worstListEl.appendChild(p);
    } else {
      worst.forEach((it) => {
        const row = document.createElement("div");
        row.className = "dash-row-item";
        const left = document.createElement("span");
        left.textContent = `${it.name} (${it.category})`;
        const right = document.createElement("strong");
        right.className = "tabular-nums";
        right.textContent = `${it.quantity} sold · ₹${it.revenue}`;
        row.append(left, right);
        worstListEl.appendChild(row);
      });
    }

    compListEl.textContent = "";
    const comps = data.complaints_by_category || [];
    if (comps.length === 0) {
      const p = document.createElement("p");
      p.className = "field-helper";
      p.textContent = "Zero complaints recorded in this date range.";
      compListEl.appendChild(p);
    } else {
      comps.forEach((c) => {
        const row = document.createElement("div");
        row.className = "dash-row-item";
        const left = document.createElement("strong");
        left.textContent = c.category;
        const right = document.createElement("span");
        right.className = "field-helper";
        right.textContent = `Total ${c.total} (Open ${c.open || 0} · Ack ${c.acknowledged || 0} · Resolved ${c.resolved || 0})`;
        row.append(left, right);
        compListEl.appendChild(row);
      });
    }

    attListEl.textContent = "";
    const att = data.attention_bills || [];
    if (att.length === 0) {
      const p = document.createElement("p");
      p.className = "field-helper";
      p.textContent = "No flagged bills requiring attention.";
      attListEl.appendChild(p);
    } else {
      att.forEach((b) => {
        const row = document.createElement("div");
        row.className = "dash-row-item";

        const info = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = `${b.invoice_number} · ${b.location} · ₹${b.total_amount}`;
        const note = document.createElement("div");
        note.className = "field-helper";
        note.textContent = b.attention_note || "Flagged payment anomaly";
        info.append(title, note);

        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "btn btn-secondary history-btn-sm";
        clearBtn.textContent = "Mark Reviewed";
        clearBtn.addEventListener("click", async () => {
          clearBtn.disabled = true;
          const res = await fetch(`/dashboard/api/bills/${b.id}/clear-attention/`, {
            method: "POST",
            headers: { "X-CSRFToken": csrfToken },
          });
          if (res.ok) await loadAnalytics();
          else clearBtn.disabled = false;
        });

        row.append(info, clearBtn);
        attListEl.appendChild(row);
      });
    }
  }

  async function loadAnalytics() {
    errorEl.hidden = true;
    const qs = new URLSearchParams({
      start: startInput.value,
      end: endInput.value,
    });
    try {
      const res = await fetch(`/dashboard/api/analytics/?${qs.toString()}`);
      const payload = await res.json();
      if (!res.ok || !payload.ok) {
        errorEl.textContent = payload?.error?.message || "Failed to load analytics.";
        errorEl.hidden = false;
        return;
      }
      analytics = payload.data;
      renderLists(analytics);
      renderCharts(analytics);
    } catch (_err) {
      errorEl.textContent = "Network error while loading analytics.";
      errorEl.hidden = false;
    }
  }

  dateForm.addEventListener("submit", (e) => {
    e.preventDefault();
    loadAnalytics();
  });

  refreshBtn.addEventListener("click", async () => {
    alertEl.hidden = true;
    errorEl.hidden = true;
    refreshBtn.disabled = true;
    try {
      const res = await fetch("/dashboard/bestsellers/refresh/", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
      });
      const payload = await res.json();
      if (!res.ok || !payload.ok) {
        errorEl.textContent = payload?.error?.message || "Bestseller refresh failed.";
        errorEl.hidden = false;
      } else {
        const d = payload.data;
        alertEl.textContent = `Bestsellers refreshed: ${d.tagged_count} dishes tagged across ${d.categories_updated} categories.`;
        alertEl.hidden = false;
      }
    } catch (_err) {
      errorEl.textContent = "Network error while refreshing bestsellers.";
      errorEl.hidden = false;
    } finally {
      refreshBtn.disabled = false;
    }
  });

  renderLists(analytics);
  renderCharts(analytics);
});
