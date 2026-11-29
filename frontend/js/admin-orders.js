document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth(true)) return;
  const root = document.querySelector("#admin-orders-list");
  const notice = document.querySelector("#admin-orders-notice");
  const search = document.querySelector("#order-search");
  const userFilter = new URLSearchParams(location.search).get("user_id");
  if (userFilter) search.value = userFilter;
  let allOrders = [];
  let usersById = new Map();

  function render() {
    let rows = [...allOrders];
    const query = search.value.trim().toLocaleLowerCase();
    const status = document.querySelector("#order-status-filter").value;
    const payment = document.querySelector("#payment-status-filter").value;
    const paymentMethod = document.querySelector("#payment-method-filter").value;
    const from = document.querySelector("#order-date-from").value;
    const to = document.querySelector("#order-date-to").value;
    rows = rows.filter((order) => {
      const user = usersById.get(String(order.user_id));
      const searchable = [
        order.id, order.order_ref, order.user_id, user?.email,
        ...Store.orderItems(order).map((item) => item.name || item.product_id),
      ].join(" ").toLocaleLowerCase();
      const date = order.created_at ? new Date(order.created_at).toISOString().slice(0, 10) : "";
      return (!query || searchable.includes(query)) &&
        (!status || order.status === status) &&
        (!payment || (order.payment_status || "UNPAID") === payment) &&
        (!paymentMethod || order.payment_method === paymentMethod) &&
        (!from || date >= from) &&
        (!to || date <= to);
    });
    const sort = document.querySelector("#order-sort").value;
    if (sort === "oldest") rows.sort((a, b) => Number(a.id) - Number(b.id));
    if (sort === "recent") rows.sort((a, b) => Number(b.id) - Number(a.id));
    if (sort === "amount-high") rows.sort((a, b) => Number(b.total) - Number(a.total));
    if (sort === "amount-low") rows.sort((a, b) => Number(a.total) - Number(b.total));
    root.replaceChildren();
    if (!rows.length) {
      root.append(Store.element("div", "empty-state", "No orders match these filters."));
      return;
    }

    const wrapper = Store.element("div", "table-wrap");
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const header = document.createElement("tr");
    ["Order", "Customer", "Items", "Total", "Payment", "Status", "Placed", "Actions"].forEach((label) => {
      header.append(Store.element("th", "", label));
    });
    head.append(header);
    const body = document.createElement("tbody");
    rows.forEach((order) => {
      const row = document.createElement("tr");
      const user = usersById.get(String(order.user_id));
      const items = Store.orderItems(order);
      row.append(
        Store.element("td", "", order.order_ref || `#${order.id}`),
        Store.element("td", "", user?.email || `User #${order.user_id}`),
        Store.element("td", "", items.map((item) => `${item.name || `#${item.product_id}`} × ${item.quantity}`).join(", ") || "—"),
        Store.element("td", "", Store.money(order.total)),
        Store.element("td", "", order.payment_status || "UNPAID"),
        Store.element("td", "", order.status || "PENDING"),
        Store.element("td", "", Store.date(order.created_at))
      );
      const actions = document.createElement("td");
      const detail = Store.element("a", "button button-quiet button-small", "Details");
      detail.href = `/order-details.html?id=${encodeURIComponent(order.id)}`;
      actions.append(detail);
      const transitions = {
        PENDING: ["PROCESSING", "CANCELLED"],
        PROCESSING: ["SHIPPED", "CANCELLED"],
        SHIPPED: ["DELIVERED"],
      };
      const availableTransitions = (transitions[order.status] || []).filter(
        (next) => next !== "CANCELLED" || order.payment_status !== "SUCCESS"
      );
      for (const next of availableTransitions) {
        const action = Store.element("button", "button button-quiet button-small", next);
        action.type = "button";
        action.addEventListener("click", async () => {
          if (next === "CANCELLED" && !window.confirm(`Cancel order ${order.order_ref || order.id}? Inventory will be restored.`)) return;
          action.disabled = true;
          try {
            await Store.api(`/api/orders/${encodeURIComponent(order.id)}/status`, {
              method: "PATCH",
              body: JSON.stringify({ status: next }),
            });
            Store.showNotice(notice, `Order updated to ${next}.`, "success");
            await load();
          } catch (error) {
            Store.showNotice(notice, error.message, "error");
            action.disabled = false;
          }
        });
        actions.append(action);
      }
      row.append(actions);
      body.append(row);
    });
    table.append(head, body);
    wrapper.append(table);
    root.append(wrapper);
    Store.showNotice(notice, `${rows.length} of ${allOrders.length} orders shown.`);
  }

  async function load() {
    root.replaceChildren(Store.element("div", "loading", "Loading orders…"));
    try {
      const [orders, users] = await Promise.all([
        Store.orders(),
        Store.api("/api/auth/users"),
      ]);
      if (!Array.isArray(users)) throw new Error("Auth service returned an unexpected user list.");
      allOrders = orders;
      usersById = new Map(users.map((user) => [String(user.id), user]));
      render();
    } catch (error) {
      root.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  [
    "#order-search", "#order-status-filter", "#payment-status-filter",
    "#payment-method-filter",
    "#order-sort", "#order-date-from", "#order-date-to",
  ].forEach((selector) => document.querySelector(selector).addEventListener("input", render));
  document.querySelector("#refresh-admin-orders").addEventListener("click", load);
  load();
});
