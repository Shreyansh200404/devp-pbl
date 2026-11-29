document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth(true)) return;
  const notice = document.querySelector("#analytics-notice");

  function renderBars(root, rows, key) {
    root.replaceChildren();
    if (!rows.length) {
      root.append(Store.element("div", "empty-state", "No successful simulated payments in this period."));
      return;
    }
    const maximum = Math.max(1, ...rows.map((row) => Number(row.amount) || 0));
    rows.forEach((row) => {
      const column = Store.element("div", "chart-column");
      const value = Number(row.amount) || 0;
      const bar = Store.element("div", "chart-bar");
      bar.style.height = `${Math.max(3, value / maximum * 100)}%`;
      bar.title = `${row[key]}: ${Store.money(value)} (${row.orders} orders)`;
      column.append(
        Store.element("span", "chart-value", Store.money(value)),
        bar,
        Store.element("span", "chart-label", String(row[key]).slice(-5))
      );
      root.append(column);
    });
  }

  function renderSummary(summary) {
    const root = document.querySelector("#analytics-summary");
    const values = [
      ["Revenue", Store.money(summary.total_revenue), "Successful simulated payments"],
      ["Today's sales", Store.money(summary.today_sales), "Successful payments today"],
      ["Orders", summary.total_orders, "All recorded orders"],
      ["Users", "Loading…", "Registered accounts"],
    ];
    root.replaceChildren();
    values.forEach(([label, value, detail]) => {
      const card = Store.element("article", "stat-card");
      card.append(
        Store.element("span", "eyebrow", label),
        Store.element("strong", "stat-number", String(value)),
        Store.element("span", "muted", detail)
      );
      root.append(card);
    });
  }

  function renderDistribution(summary) {
    const root = document.querySelector("#status-chart");
    root.replaceChildren();
    const statuses = [
      ["Pending", summary.pending_orders],
      ["Processing", summary.processing_orders],
      ["Shipped", summary.shipped_orders],
      ["Delivered", summary.completed_orders],
      ["Cancelled", summary.cancelled_orders],
    ];
    const maximum = Math.max(1, ...statuses.map(([, count]) => Number(count) || 0));
    statuses.forEach(([label, count]) => {
      const row = Store.element("div", "distribution-row");
      const track = Store.element("div", "distribution-track");
      const bar = document.createElement("span");
      bar.style.width = `${Number(count || 0) / maximum * 100}%`;
      track.append(bar);
      row.append(Store.element("span", "", label), track, Store.element("strong", "", String(count || 0)));
      root.append(row);
    });
  }

  function renderList(root, rows, empty, renderRow) {
    root.replaceChildren();
    if (!rows.length) {
      root.append(Store.element("div", "empty-state", empty));
      return;
    }
    rows.forEach((row) => root.append(renderRow(row)));
  }

  async function load() {
    Store.showNotice(notice, "Loading current reports…");
    try {
      const threshold = Number(localStorage.getItem("store.admin.lowStockThreshold") || 5);
      const [report, users] = await Promise.all([
        Store.api(`/api/orders/admin/analytics?low_stock_threshold=${encodeURIComponent(threshold)}`),
        Store.api("/api/auth/users"),
      ]);
      renderSummary(report.summary);
      document.querySelector("#analytics-summary .stat-card:last-child .stat-number").textContent = String(users.length);
      renderBars(document.querySelector("#daily-chart"), report.daily_sales, "date");
      renderBars(document.querySelector("#weekly-chart"), report.weekly_sales, "week");
      renderBars(document.querySelector("#monthly-chart"), report.monthly_sales, "month");
      renderDistribution(report.summary);
      renderList(
        document.querySelector("#top-products"),
        report.top_products,
        "No paid product sales have been recorded.",
        (product) => Store.element("p", "summary-line", `${product.name} · ${product.quantity} sold`)
      );
      renderList(
        document.querySelector("#low-stock"),
        report.low_stock_products,
        "No active products are below the configured stock alert.",
        (product) => Store.element(
          "p",
          "summary-line",
          `${product.name} · ${product.stock} in stock`
        )
      );
      Store.showNotice(notice, `Reports loaded. Low-stock threshold: ${threshold} units.`, "success");
    } catch (error) {
      Store.showNotice(notice, error.message, "error");
    }
  }

  document.querySelector("#refresh-analytics").addEventListener("click", load);
  load();
});
