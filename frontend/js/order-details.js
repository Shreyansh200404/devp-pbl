document.addEventListener("DOMContentLoaded", async () => {
  if (!Store.requireAuth()) return;
  const root = document.querySelector("#order-detail");
  const notice = document.querySelector("#order-notice");
  const id = Number(new URLSearchParams(location.search).get("id"));
  if (!Number.isInteger(id) || id < 1) {
    root.replaceChildren(Store.element("div", "empty-state", "A valid order ID is required."));
    return;
  }

  try {
    const order = await Store.api(`/api/orders/${encodeURIComponent(id)}`);
    const items = Store.orderItems(order);
    let catalog = [];
    if (items.some((item) => !item.name || item.unit_price === undefined)) {
      try {
        catalog = await Store.products();
      } catch {
        catalog = [];
      }
    }

    const panel = Store.element("section", "panel");
    const heading = Store.element("div", "section-heading");
    const title = document.createElement("div");
    title.append(
      Store.element("span", "eyebrow", "Order details"),
      Store.element("h1", "", order.order_ref || `Order #${order.id}`)
    );
    const status = Store.element("span", "status-pill", order.status || "Pending");
    heading.append(title, status);
    panel.append(heading);

    const info = Store.element("div", "summary-line");
    info.append(Store.element("span", "", "Placed"), Store.element("strong", "", Store.date(order.created_at)));
    panel.append(info);
    if (!items.length) {
      panel.append(Store.element("div", "empty-state", "No item details were stored for this order."));
    } else {
      const wrapper = Store.element("div", "table-wrap");
      const table = document.createElement("table");
      const head = document.createElement("thead");
      const header = document.createElement("tr");
      ["Product", "Quantity", "Unit price", "Line total"].forEach((label) => {
        header.append(Store.element("th", "", label));
      });
      head.append(header);
      const body = document.createElement("tbody");
      items.forEach((item) => {
        const product = catalog.find((entry) => Number(entry.id) === Number(item.product_id));
        const name = item.name || product?.name || `Product #${item.product_id}`;
        const unitPrice = item.unit_price !== undefined
          ? Number(item.unit_price)
          : product ? Number(product.price) : null;
        const quantity = Number(item.quantity) || 0;
        const lineTotal = item.line_total !== undefined
          ? Number(item.line_total)
          : unitPrice === null ? null : unitPrice * quantity;
        const row = document.createElement("tr");
        row.append(
          Store.element("td", "", name),
          Store.element("td", "", String(quantity)),
          Store.element("td", "", unitPrice === null ? "Unavailable" : Store.money(unitPrice)),
          Store.element("td", "", lineTotal === null ? "Unavailable" : Store.money(lineTotal))
        );
        body.append(row);
      });
      table.append(head, body);
      wrapper.append(table);
      panel.append(wrapper);
    }

    const total = Store.element("div", "summary-line summary-total");
    total.append(Store.element("span", "", "Order total"), Store.element("strong", "", Store.money(order.total)));
    panel.append(total);
    const payment = Store.element("div", "summary-line");
    payment.append(
      Store.element("span", "", "Payment status"),
      Store.element("strong", "", order.payment_status || "UNPAID")
    );
    panel.append(payment);
    if (order.payment_method) {
      const method = Store.element("div", "summary-line");
      method.append(Store.element("span", "", "Payment method"), Store.element("strong", "", order.payment_method));
      panel.append(method);
    }
    if (order.payments?.length) {
      panel.append(Store.element("h2", "", "Payment history"));
      order.payments.forEach((entry) => {
        const row = Store.element("div", "summary-line");
        row.append(
          Store.element("span", "", `${entry.status} · ${entry.payment_method} · ${Store.date(entry.created_at)}`),
          Store.element("strong", "", entry.transaction_id)
        );
        panel.append(row);
      });
    }
    const actions = Store.element("div", "toolbar");
    if (order.status === "PENDING" && order.payment_status !== "SUCCESS") {
      const pay = Store.element("button", "button button-primary", "Pay with simulation");
      pay.type = "button";
      pay.addEventListener("click", async () => {
        pay.disabled = true;
        try {
          await Store.api(`/api/orders/${encodeURIComponent(order.id)}/pay`, {
            method: "POST",
            body: JSON.stringify({ payment_method: "simulation" }),
          });
          location.reload();
        } catch (error) {
          Store.showNotice(notice, error.message, "error");
          pay.disabled = false;
        }
      });
      actions.append(pay);
    }
    if (
      order.payment_status !== "SUCCESS" &&
      (order.status === "PENDING" ||
        (Store.session()?.claims.role === "admin" && order.status === "PROCESSING"))
    ) {
      const cancel = Store.element("button", "button button-danger", "Cancel order");
      cancel.type = "button";
      cancel.addEventListener("click", async () => {
        if (!window.confirm("Cancel this order? Reserved stock will be restored.")) return;
        cancel.disabled = true;
        try {
          await Store.api(`/api/orders/${encodeURIComponent(order.id)}/status`, {
            method: "PATCH",
            body: JSON.stringify({ status: "CANCELLED" }),
          });
          location.reload();
        } catch (error) {
          Store.showNotice(notice, error.message, "error");
          cancel.disabled = false;
        }
      });
      actions.append(cancel);
    }
    if (actions.childElementCount) panel.append(actions);
    root.replaceChildren(panel);
  } catch (error) {
    root.replaceChildren(Store.element("div", "empty-state", error.message));
    Store.showNotice(notice, error.message, "error");
  }
});
