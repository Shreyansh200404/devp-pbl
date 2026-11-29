document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth(true)) return;
  const form = document.querySelector("#product-form");
  const list = document.querySelector("#admin-product-list");
  const notice = document.querySelector("#admin-notice");
  const search = document.querySelector("#admin-search");
  let catalog = [];

  function resetForm() {
    form.reset();
    document.querySelector("#edit-product-id").value = "";
    document.querySelector("#product-form-title").textContent = "Add a product";
    document.querySelector("#save-product").textContent = "Add product";
    document.querySelector("#cancel-edit").hidden = true;
  }

  function beginEdit(product) {
    document.querySelector("#edit-product-id").value = String(product.id);
    document.querySelector("#product-name").value = product.name || "";
    document.querySelector("#product-price").value = product.price;
    document.querySelector("#product-stock").value = product.stock;
    document.querySelector("#product-category").value = product.category || "General";
    document.querySelector("#product-status").value = product.status || "active";
    document.querySelector("#product-description").value = product.description || "";
    document.querySelector("#product-form-title").textContent = `Edit product #${product.id}`;
    document.querySelector("#save-product").textContent = "Save changes";
    document.querySelector("#cancel-edit").hidden = false;
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function render() {
    const query = search.value.trim().toLocaleLowerCase();
    const status = document.querySelector("#admin-status-filter").value;
    const stockFilter = document.querySelector("#admin-stock-filter").value;
    const filtered = catalog.filter((product) => {
      const matchesQuery = `${product.id} ${product.name || ""} ${product.description || ""} ${product.category || ""}`.toLocaleLowerCase().includes(query);
      const matchesStatus = !status || product.status === status;
      const matchesStock = !stockFilter ||
        (stockFilter === "low" && Number(product.stock) <= Number(localStorage.getItem("store.admin.lowStockThreshold") || 5)) ||
        (stockFilter === "out" && Number(product.stock) === 0);
      return matchesQuery && matchesStatus && matchesStock;
    });
    const sort = document.querySelector("#admin-sort").value;
    if (sort === "name") filtered.sort((a, b) => String(a.name).localeCompare(String(b.name)));
    if (sort === "price-low") filtered.sort((a, b) => Number(a.price) - Number(b.price));
    if (sort === "price-high") filtered.sort((a, b) => Number(b.price) - Number(a.price));
    if (sort === "stock") filtered.sort((a, b) => Number(a.stock) - Number(b.stock));
    if (!filtered.length) {
      list.replaceChildren(Store.element("div", "empty-state", "No products match your search."));
      return;
    }

    const wrapper = Store.element("div", "table-wrap");
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const header = document.createElement("tr");
    ["Product", "Category", "Price", "Stock", "Status", "Description", "Actions"].forEach((label) => {
      header.append(Store.element("th", "", label));
    });
    head.append(header);
    const body = document.createElement("tbody");
    filtered.forEach((product) => {
      const row = document.createElement("tr");
      row.append(
        Store.element("td", "", `${product.name} (#${product.id})`),
        Store.element("td", "", product.category || "General"),
        Store.element("td", "", Store.money(product.price)),
        Store.element("td", "", String(product.stock)),
        Store.element("td", "", product.status || "active"),
        Store.element("td", "", product.description || "—")
      );
      const actions = document.createElement("td");
      const edit = Store.element("button", "button button-quiet button-small", "Edit");
      edit.type = "button";
      edit.addEventListener("click", () => beginEdit(product));
      const remove = Store.element("button", "button button-danger button-small", "Delete");
      remove.type = "button";
      remove.textContent = product.status === "inactive" ? "Archived" : "Archive";
      remove.disabled = product.status === "inactive";
      remove.addEventListener("click", async () => {
        if (!window.confirm(`Archive "${product.name}"? It will be hidden from customers; saved orders remain intact.`)) return;
        remove.disabled = true;
        try {
          await Store.api(`/api/products/${encodeURIComponent(product.id)}`, { method: "DELETE" });
          Store.showNotice(notice, "Product archived from the customer catalog.", "success");
          await load();
        } catch (error) {
          Store.showNotice(notice, error.message, "error");
          remove.disabled = false;
        }
      });
      actions.className = "admin-row-actions";
      actions.append(edit, remove);
      row.append(actions);
      body.append(row);
    });
    table.append(head, body);
    wrapper.append(table);
    list.replaceChildren(wrapper);
  }

  async function load() {
    list.replaceChildren(Store.element("div", "loading", "Loading catalog…"));
    try {
      catalog = await Store.products();
      render();
    } catch (error) {
      list.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const id = document.querySelector("#edit-product-id").value;
    const button = document.querySelector("#save-product");
    button.disabled = true;
    try {
      const payload = {
        name: document.querySelector("#product-name").value.trim(),
        price: Number(document.querySelector("#product-price").value),
        stock: Number(document.querySelector("#product-stock").value),
        description: document.querySelector("#product-description").value,
        category: document.querySelector("#product-category").value.trim(),
        status: document.querySelector("#product-status").value,
      };
      if (!Number.isFinite(payload.price) || payload.price < 0 ||
          !Number.isInteger(payload.stock) || payload.stock < 0) {
        throw new Error("Enter a non-negative price and whole-number stock.");
      }
      await Store.api(id ? `/api/products/${encodeURIComponent(id)}` : "/api/products/", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      Store.showNotice(notice, id ? "Product updated." : "Product added.", "success");
      resetForm();
      await load();
    } catch (error) {
      Store.showNotice(notice, error.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  document.querySelector("#cancel-edit").addEventListener("click", resetForm);
  document.querySelector("#refresh-admin-products").addEventListener("click", load);
  ["#admin-search", "#admin-status-filter", "#admin-stock-filter", "#admin-sort"].forEach((selector) => {
    document.querySelector(selector).addEventListener("input", render);
    document.querySelector(selector).addEventListener("change", render);
  });
  load();
});
