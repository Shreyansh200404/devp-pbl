document.addEventListener("DOMContentLoaded", async () => {
  const itemsRoot = document.querySelector("#cart-items");
  const summaryRoot = document.querySelector("#cart-summary");
  const notice = document.querySelector("#cart-notice");
  let catalog = [];

  async function render() {
    Store.showNotice(notice, "");
    const items = Store.cart();
    itemsRoot.replaceChildren();
    summaryRoot.replaceChildren();
    if (!items.length) {
      const empty = Store.element("div", "empty-state");
      empty.append(
        Store.element("h2", "", "Your cart is waiting"),
        Store.element("p", "", "Browse the collection and add something you love.")
      );
      const link = Store.element("a", "button button-primary", "Shop products");
      link.href = "/products.html";
      itemsRoot.append(empty);
      summaryRoot.append(Store.element("h2", "", "Order summary"), link);
      return;
    }

    const heading = Store.element("h2", "", "Items in your cart");
    itemsRoot.append(heading);
    let subtotal = 0;
    let needsReview = false;
    items.forEach((item) => {
      const product = catalog.find((entry) => Number(entry.id) === item.product_id);
      const row = Store.element("div", "cart-row");
      const description = document.createElement("div");
      description.append(
        Store.element("strong", "", product?.name || `Product #${item.product_id}`),
        Store.element("div", "muted", product ? Store.money(product.price) : "This product is no longer available")
      );
      const quantity = Store.element("input", "field quantity-input");
      quantity.type = "number";
      quantity.min = "1";
      quantity.step = "1";
      quantity.value = String(item.quantity);
      quantity.setAttribute("aria-label", `Quantity for ${product?.name || "product"}`);
      quantity.disabled = !product;
      if (product) quantity.max = String(product.stock);
      quantity.addEventListener("change", () => {
        const nextQuantity = Number(quantity.value);
        if (!product || !Number.isInteger(nextQuantity) || nextQuantity < 1 || nextQuantity > Number(product.stock)) {
          Store.showNotice(notice, `Choose a quantity between 1 and ${product?.stock ?? 0}.`, "error");
          quantity.value = String(item.quantity);
          return;
        }
        const updated = Store.cart().map((entry) =>
          entry.product_id === item.product_id ? { ...entry, quantity: nextQuantity } : entry
        );
        Store.saveCart(updated);
        render();
      });
      const line = product ? Number(product.price) * item.quantity : 0;
      subtotal += line;
      if (!product || item.quantity > Number(product.stock)) needsReview = true;
      const price = Store.element("strong", "", Store.money(line));
      const remove = Store.element("button", "button button-quiet button-small", "Remove");
      remove.type = "button";
      remove.addEventListener("click", () => {
        Store.saveCart(Store.cart().filter((entry) => entry.product_id !== item.product_id));
        render();
      });
      row.append(description, quantity, price, remove);
      itemsRoot.append(row);
    });

    summaryRoot.append(Store.element("h2", "", "Order summary"));
    const line = Store.element("div", "summary-line");
    line.append(Store.element("span", "", "Subtotal"), Store.element("strong", "", Store.money(subtotal)));
    summaryRoot.append(line);
    summaryRoot.append(Store.element("p", "muted", "Final prices and stock are confirmed by the order service at checkout."));
    if (needsReview) Store.showNotice(notice, "Some items are unavailable or exceed current stock. Update or remove them before checkout.", "warning");
    const checkout = Store.element("a", "button button-primary", "Continue to checkout");
    checkout.href = "/checkout.html";
    if (needsReview) {
      checkout.classList.add("is-disabled");
      checkout.setAttribute("aria-disabled", "true");
      checkout.addEventListener("click", (event) => event.preventDefault());
    }
    const clear = Store.element("button", "button button-quiet", "Empty cart");
    clear.type = "button";
    clear.addEventListener("click", () => {
      Store.saveCart([]);
      render();
      Store.showNotice(notice, "Your cart has been emptied.", "success");
    });
    summaryRoot.append(checkout, clear);
  }

  try {
    catalog = await Store.products();
    await render();
  } catch (error) {
    itemsRoot.replaceChildren(Store.element("div", "empty-state", error.message));
    Store.showNotice(notice, error.message, "error");
  }
});
