document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth()) return;
  const root = document.querySelector("#wishlist-grid");
  const notice = document.querySelector("#wishlist-notice");

  async function load() {
    root.replaceChildren(Store.element("div", "loading", "Loading your wishlist…"));
    try {
      const products = await Store.wishlist();
      if (!products.length) {
        const empty = Store.element("div", "empty-state");
        empty.append(
          Store.element("h2", "", "Your wishlist is empty"),
          Store.element("p", "", "Save products you like and find them here later.")
        );
        const shop = Store.element("a", "button button-primary", "Explore the collection");
        shop.href = "/products.html";
        empty.append(shop);
        root.replaceChildren(empty);
        return;
      }

      const cards = products.map((product) => {
        const card = Store.productCard(product);
        const actions = card.querySelector(".product-actions");
        const remove = Store.element("button", "button button-danger button-small", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          remove.disabled = true;
          try {
            await Store.removeFromWishlist(product.id);
            Store.showNotice(notice, `${product.name} removed from your wishlist.`, "success");
            await load();
          } catch (error) {
            Store.showNotice(notice, error.message, "error");
            remove.disabled = false;
          }
        });
        actions.append(remove);
        return card;
      });
      root.replaceChildren(...cards);
      Store.showNotice(notice, `${products.length} saved product${products.length === 1 ? "" : "s"}.`);
    } catch (error) {
      root.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  load();
});
