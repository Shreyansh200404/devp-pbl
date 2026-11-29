document.addEventListener("DOMContentLoaded", async () => {
  const root = document.querySelector("#featured-products");
  const count = document.querySelector("#product-count");
  try {
    const products = await Store.products();
    count.textContent = String(products.length);
    root.replaceChildren();
    if (!products.length) {
      root.append(Store.element("div", "empty-state", "The collection is empty right now."));
      return;
    }
    products.slice(0, 4).forEach((product) => root.append(Store.productCard(product)));
  } catch (error) {
    root.replaceChildren(Store.element("div", "empty-state", error.message));
    Store.showNotice(document.querySelector("#home-notice"), error.message, "error");
  }
});
