document.addEventListener("DOMContentLoaded", async () => {
  const user = Store.requireAuth();
  if (!user) return;
  document.querySelector("#welcome").textContent = `Welcome, ${user.email || "back"}`;
  document.querySelector("#cart-total").textContent = String(Store.cartCount());

  const root = document.querySelector("#recent-orders");
  try {
    const [orders, products] = await Promise.all([Store.orders(), Store.products()]);
    document.querySelector("#order-total").textContent = String(orders.length);
    document.querySelector("#product-total").textContent = String(products.length);
    root.replaceChildren();
    if (!orders.length) {
      const empty = Store.element("div", "empty-state");
      empty.append(
        Store.element("h2", "", "Your first order starts here"),
        Store.element("p", "", "Explore the collection and place an order when something catches your eye.")
      );
      const link = Store.element("a", "button button-primary", "Browse products");
      link.href = "/products.html";
      empty.append(link);
      root.append(empty);
      return;
    }
    const table = Store.element("div", "table-wrap");
    const body = document.createElement("table");
    const head = document.createElement("thead");
    const heading = document.createElement("tr");
    ["Order", "Date", "Status", "Total", ""].forEach((label) => {
      const cell = Store.element("th", "", label);
      heading.append(cell);
    });
    head.append(heading);
    const rows = document.createElement("tbody");
    orders.slice(0, 5).forEach((order) => {
      const row = document.createElement("tr");
      [
        order.order_ref || `#${order.id}`,
        Store.date(order.created_at),
        order.status || "Pending",
        Store.money(order.total),
      ].forEach((value) => row.append(Store.element("td", "", value)));
      const action = document.createElement("td");
      const link = Store.element("a", "", "View");
      link.href = `/order-details.html?id=${encodeURIComponent(order.id)}`;
      action.append(link);
      row.append(action);
      rows.append(row);
    });
    body.append(head, rows);
    table.append(body);
    root.append(table);
  } catch (error) {
    root.replaceChildren();
    Store.showNotice(document.querySelector("#dashboard-notice"), error.message, "error");
  }
});
