document.addEventListener("DOMContentLoaded", async () => {
  const user = Store.requireAuth();
  if (!user) return;
  const itemsRoot = document.querySelector("#checkout-items");
  const summaryRoot = document.querySelector("#checkout-summary");
  const notice = document.querySelector("#checkout-notice");
  const placeButton = document.querySelector("#place-order");
  let items = Store.cart();
  let catalog = [];
  let valid = false;

  function render() {
    itemsRoot.replaceChildren();
    summaryRoot.replaceChildren();
    if (!items.length) {
      itemsRoot.append(Store.element("div", "empty-state", "Your cart is empty."));
      placeButton.disabled = true;
      return;
    }
    let subtotal = 0;
    valid = true;
    items.forEach((item) => {
      const product = catalog.find((entry) => Number(entry.id) === item.product_id);
      const available = Boolean(product) && item.quantity <= Number(product.stock);
      if (!available) valid = false;
      const line = Store.element("div", "summary-line");
      const label = product
        ? `${product.name} × ${item.quantity}`
        : `Unavailable product #${item.product_id}`;
      const lineTotal = product ? Number(product.price) * item.quantity : 0;
      subtotal += lineTotal;
      line.append(Store.element("span", "", label), Store.element("strong", "", Store.money(lineTotal)));
      itemsRoot.append(line);
      if (!available) {
        Store.showNotice(notice, product
          ? `${product.name} does not have enough stock. Update your cart before placing the order.`
          : `Product #${item.product_id} is no longer available. Update your cart before placing the order.`, "error");
      }
    });
    const subtotalLine = Store.element("div", "summary-line");
    subtotalLine.append(Store.element("span", "", "Subtotal"), Store.element("strong", "", Store.money(subtotal)));
    const totalLine = Store.element("div", "summary-line summary-total");
    totalLine.append(Store.element("span", "", "Total"), Store.element("strong", "", Store.money(subtotal)));
    summaryRoot.append(subtotalLine, totalLine);
    placeButton.disabled = !valid;
  }

  try {
    catalog = await Store.products();
    render();
  } catch (error) {
    itemsRoot.replaceChildren(Store.element("div", "empty-state", error.message));
    Store.showNotice(notice, error.message, "error");
    placeButton.disabled = true;
    return;
  }

  placeButton.addEventListener("click", async () => {
    if (!items.length || !valid || placeButton.disabled) return;
    placeButton.disabled = true;
    placeButton.textContent = "Checking availability…";
    try {
      catalog = await Store.products();
      render();
      if (!valid) {
        placeButton.textContent = "Place order";
        return;
      }
      placeButton.textContent = "Placing order…";
      const result = await Store.api("/api/orders/", {
        method: "POST",
        body: JSON.stringify({
          items: items.map((item) => ({
            product_id: item.product_id,
            quantity: item.quantity,
          })),
        }),
      });
      if (!result?.id || !result.order_ref) {
        throw new Error("The order service returned an incomplete order response.");
      }
      Store.saveCart([]);
      location.assign(`/order-details.html?id=${encodeURIComponent(result.id)}`);
    } catch (error) {
      Store.showNotice(notice, error.message, "error");
      placeButton.disabled = !valid;
      placeButton.textContent = "Place order";
    }
  });
});
