document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth()) return;
  const root = document.querySelector("#orders-list");
  const notice = document.querySelector("#orders-notice");

  async function load() {
    root.replaceChildren(Store.element("div", "loading", "Loading orders…"));
    try {
      const orders = await Store.orders();
      root.replaceChildren();
      if (!orders.length) {
        const empty = Store.element("div", "empty-state");
        empty.append(
          Store.element("h2", "", "No orders yet"),
          Store.element("p", "", "Your orders will appear here after checkout.")
        );
        const shop = Store.element("a", "button button-primary", "Explore the collection");
        shop.href = "/products.html";
        empty.append(shop);
        root.append(empty);
        return;
      }

      const wrapper = Store.element("div", "table-wrap");
      const table = document.createElement("table");
      const head = document.createElement("thead");
      const heading = document.createElement("tr");
      ["Order reference", "Date", "Status", "Payment", "Total", "Details"].forEach((label) => {
        heading.append(Store.element("th", "", label));
      });
      head.append(heading);
      const body = document.createElement("tbody");
      orders.forEach((order) => {
        const row = document.createElement("tr");
        row.append(
          Store.element("td", "", order.order_ref || `#${order.id}`),
          Store.element("td", "", Store.date(order.created_at))
        );
        const status = document.createElement("td");
        status.append(Store.element("span", "status-pill", order.status || "Pending"));
        row.append(
          status,
          Store.element("td", "", order.payment_status || "UNPAID"),
          Store.element("td", "", Store.money(order.total))
        );
        const action = document.createElement("td");
        const link = Store.element("a", "", "View order");
        link.href = `/order-details.html?id=${encodeURIComponent(order.id)}`;
        action.append(link);
        row.append(action);
        body.append(row);
      });
      table.append(head, body);
      wrapper.append(table);
      root.append(wrapper);
      Store.showNotice(notice, `${orders.length} order${orders.length === 1 ? "" : "s"} found.`);
    } catch (error) {
      root.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  document.querySelector("#refresh-orders").addEventListener("click", load);
  load();
});
