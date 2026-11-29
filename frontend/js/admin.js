document.addEventListener("DOMContentLoaded", async () => {
  if (!Store.requireAuth(true)) return;
  const root = document.querySelector("#admin-recent-products");
  try {
    const [report, users] = await Promise.all([
      Store.api("/api/orders/admin/analytics"),
      Store.api("/api/auth/users"),
    ]);
    document.querySelector("#admin-user-total").textContent = String(users.length);
    document.querySelector("#admin-product-total").textContent = String(report.summary.total_products);
    document.querySelector("#admin-order-total").textContent = String(report.summary.total_orders);
    document.querySelector("#admin-pending-total").textContent = String(report.summary.pending_orders);
    document.querySelector("#admin-completed-total").textContent = String(report.summary.completed_orders);
    document.querySelector("#admin-cancelled-total").textContent = String(report.summary.cancelled_orders);
    document.querySelector("#admin-revenue-total").textContent = Store.money(report.summary.total_revenue);
    document.querySelector("#admin-today-total").textContent = Store.money(report.summary.today_sales);
    document.querySelector("#admin-low-stock-total").textContent = String(report.low_stock_products.length);
    const products = await Store.products();
    if (!products.length) {
      root.replaceChildren(Store.element("div", "empty-state", "No products in the catalog yet."));
    } else {
      const wrapper = Store.element("div", "table-wrap");
      const table = document.createElement("table");
      const head = document.createElement("thead");
      const header = document.createElement("tr");
      ["Product", "Price", "Stock"].forEach((label) => {
        header.append(Store.element("th", "", label));
      });
      head.append(header);
      const body = document.createElement("tbody");
      products.filter((product) => product.status === "active").slice(0, 5).forEach((product) => {
        const row = document.createElement("tr");
        row.append(
          Store.element("td", "", `${product.name} (#${product.id})`),
          Store.element("td", "", Store.money(product.price)),
          Store.element("td", "", String(product.stock))
        );
        body.append(row);
      });
      table.append(head, body);
      wrapper.append(table);
      root.replaceChildren(wrapper);
    }
    renderRecentOrders(report.recent_orders);
  } catch (error) {
    root.replaceChildren(Store.element("div", "empty-state", error.message));
    Store.showNotice(document.querySelector("#admin-dashboard-notice"), error.message, "error");
  }

  function renderRecentOrders(orders) {
    const ordersRoot = document.querySelector("#admin-recent-orders");
    if (!orders?.length) {
      ordersRoot.replaceChildren(Store.element("div", "empty-state", "No orders have been placed."));
      return;
    }
    const wrapper = Store.element("div", "table-wrap");
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const heading = document.createElement("tr");
    ["Order", "Customer ID", "Status", "Payment", "Total"].forEach((label) => {
      heading.append(Store.element("th", "", label));
    });
    head.append(heading);
    const body = document.createElement("tbody");
    orders.slice(0, 8).forEach((order) => {
      const row = document.createElement("tr");
      row.append(
        Store.element("td", "", order.order_ref || `#${order.id}`),
        Store.element("td", "", `#${order.user_id}`),
        Store.element("td", "", order.status || "PENDING"),
        Store.element("td", "", order.payment_status || "UNPAID"),
        Store.element("td", "", Store.money(order.total))
      );
      body.append(row);
    });
    table.append(head, body);
    wrapper.append(table);
    ordersRoot.replaceChildren(wrapper);
  }
});
