document.addEventListener("DOMContentLoaded", () => {
  const root = document.querySelector("#products-grid");
  const notice = document.querySelector("#products-notice");
  const search = document.querySelector("#product-search");
  const sort = document.querySelector("#sort-products");
  const category = document.querySelector("#category-filter");
  const stockOnly = document.querySelector("#in-stock-only");
  let catalog = [];

  function render() {
    const query = search.value.trim().toLocaleLowerCase();
    const filtered = catalog.filter((product) => {
      const matches = `${product.name || ""} ${product.description || ""}`.toLocaleLowerCase().includes(query);
      return matches &&
        (!category.value || product.category === category.value) &&
        (!stockOnly.checked || Number(product.stock) > 0);
    });
    if (sort.value === "price-low") filtered.sort((a, b) => Number(a.price) - Number(b.price));
    if (sort.value === "price-high") filtered.sort((a, b) => Number(b.price) - Number(a.price));
    if (sort.value === "name") filtered.sort((a, b) => String(a.name).localeCompare(String(b.name)));
    root.replaceChildren();
    if (!filtered.length) {
      root.append(Store.element("div", "empty-state", "No products match your search."));
      return;
    }
    filtered.forEach((product) => root.append(Store.productCard(product)));
  }

  async function load() {
    root.replaceChildren(Store.element("div", "loading", "Loading products…"));
    try {
      catalog = await Store.products();
      const categories = [...new Set(catalog.map((product) => product.category || "General"))].sort();
      category.replaceChildren(new Option("All categories", ""));
      categories.forEach((value) => category.add(new Option(value, value)));
      Store.showNotice(notice, `${catalog.length} product${catalog.length === 1 ? "" : "s"} available.`);
      render();
    } catch (error) {
      root.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  search.addEventListener("input", render);
  sort.addEventListener("change", render);
  category.addEventListener("change", render);
  stockOnly.addEventListener("change", render);
  document.querySelector("#refresh-products").addEventListener("click", load);
  load();
});
