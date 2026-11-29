document.addEventListener("DOMContentLoaded", async () => {
  const root = document.querySelector("#product-detail");
  const notice = document.querySelector("#detail-notice");
  const id = Number(new URLSearchParams(location.search).get("id"));
  if (!Number.isInteger(id) || id < 1) {
    root.replaceChildren(Store.element("div", "empty-state", "A valid product ID is required."));
    return;
  }
  try {
    const catalog = await Store.products();
    const product = catalog.find((item) => Number(item.id) === id);
    if (!product) {
      root.replaceChildren(Store.element("div", "empty-state", "This product could not be found."));
      return;
    }
    const layout = Store.element("div", "detail-layout");
    const art = Store.element("div", "product-detail-art");
    art.setAttribute("aria-hidden", "true");
    art.append(Store.element("span", "", String(product.name || "?").trim().charAt(0).toUpperCase() || "?"));
    const copy = Store.element("section", "product-detail-copy");
    copy.append(
      Store.element("span", "eyebrow", `Product #${product.id}`),
      Store.element("h1", "", product.name),
      Store.element("p", "muted", product.description || "A thoughtful addition to your everyday."),
      Store.element("strong", "product-price", Store.money(product.price)),
      Store.element("p", "stock", Number(product.stock) > 0 ? `${product.stock} in stock` : "Currently out of stock")
    );
    const label = Store.element("label", "", "Quantity");
    label.htmlFor = "product-quantity";
    const quantity = Store.element("input", "field quantity-input");
    quantity.id = "product-quantity";
    quantity.type = "number";
    quantity.min = "1";
    quantity.max = String(product.stock);
    quantity.step = "1";
    quantity.value = "1";
    quantity.disabled = Number(product.stock) < 1;
    const add = Store.element("button", "button button-primary", "Add to cart");
    add.type = "button";
    add.disabled = Number(product.stock) < 1;
    add.addEventListener("click", () => {
      const amount = Number(quantity.value);
      if (!Number.isInteger(amount) || amount < 1 || amount > Number(product.stock)) {
        Store.showNotice(notice, `Choose a quantity between 1 and ${product.stock}.`, "error");
        return;
      }
      try {
        Store.addToCart(product, amount);
        Store.showNotice(notice, `${amount} × ${product.name} added to your cart.`, "success");
      } catch (error) {
        Store.showNotice(notice, error.message, "error");
      }
    });
    copy.append(label, quantity, add);
    layout.append(art, copy);
    root.replaceChildren(layout);
  } catch (error) {
    root.replaceChildren(Store.element("div", "empty-state", error.message));
  }
});
