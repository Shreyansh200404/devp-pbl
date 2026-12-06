(() => {
  const TOKEN_KEY = "store.accessToken";
  const CART_KEY = "store.cart";
  const PUBLIC_AUTH_PATH = /^\/api\/auth\/(login|register)\/?$/;

  function decodeToken(token) {
    try {
      const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      const binary = atob(payload.padEnd(Math.ceil(payload.length / 4) * 4, "="));
      const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
      return JSON.parse(new TextDecoder().decode(bytes));
    } catch {
      return null;
    }
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
  }

  function session() {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) return null;
    const claims = decodeToken(token);
    if (!claims || !claims.sub || !claims.exp || claims.exp * 1000 <= Date.now()) {
      clearSession();
      return null;
    }
    return { token, claims };
  }

  function goToLogin() {
    const next = `${location.pathname}${location.search}`;
    location.replace(`/login.html?next=${encodeURIComponent(next)}`);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const current = session();
    if (current && !PUBLIC_AUTH_PATH.test(path)) {
      headers.set("Authorization", `Bearer ${current.token}`);
    }

    let response;
    try {
      response = await fetch(path, { ...options, headers });
    } catch {
      throw new Error("The service could not be reached. Check the gateway and try again.");
    }

    const text = await response.text();
    let data = null;
    if (text.trim()) {
      try {
        data = JSON.parse(text);
      } catch {
        throw new Error(`The service returned an invalid response (HTTP ${response.status}).`);
      }
    }

    if (!response.ok) {
      if (response.status === 401 && !PUBLIC_AUTH_PATH.test(path)) {
        clearSession();
        if (document.body.dataset.protected === "true") goToLogin();
      }
      const message = data && typeof data === "object"
        ? data.error || data.message
        : "";
      throw new Error(message || `Request failed (HTTP ${response.status}).`);
    }
    return data;
  }

  function requireAuth(adminOnly = false) {
    const current = session();
    if (!current) {
      goToLogin();
      return null;
    }
    if (adminOnly && current.claims.role !== "admin") {
      location.replace("/");
      return null;
    }
    return current.claims;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderShell() {
    const root = document.querySelector("#site-header");
    if (!root) return;
    const current = session();
    const header = element("header", "site-header");
    const bar = element("div", "nav-wrap");
    const brand = element("a", "brand", "Morrow");
    brand.href = "/";
    const mark = element("span", "brand-mark", "M");
    brand.prepend(mark);
    const nav = element("nav", "main-nav");
    const navigation = [["Shop", "/products.html"]];
    if (current) navigation.push(["Wishlist", "/wishlist.html"]);
    navigation.push(["My orders", "/orders.html"], ["Dashboard", "/dashboard.html"]);
    navigation.forEach(([label, href]) => {
      const link = element("a", "", label);
      link.href = href;
      nav.append(link);
    });
    if (current?.claims.role === "admin") {
      [
        ["Admin", "/admin.html"],
        ["Products", "/admin-products.html"],
        ["Orders", "/admin-orders.html"],
        ["Users", "/admin-users.html"],
        ["Analytics", "/admin-analytics.html"],
        ["Settings", "/admin-settings.html"],
      ].forEach(([label, href]) => {
        const link = element("a", "", label);
        link.href = href;
        nav.append(link);
      });
    }
    const actions = element("div", "nav-actions");
    const cart = element("a", "cart-link", "Cart");
    cart.href = "/cart.html";
    const badge = element("span", "cart-count", String(cartCount()));
    badge.setAttribute("aria-label", `${cartCount()} items in cart`);
    cart.append(badge);
    actions.append(cart);
    if (current) {
      const account = element("a", "account-link", current.claims.email || "Account");
      account.href = "/profile.html";
      const logout = element("button", "button button-quiet button-small", "Log out");
      logout.type = "button";
      logout.addEventListener("click", () => {
        clearSession();
        location.assign("/");
      });
      actions.append(account, logout);
    } else {
      const login = element("a", "button button-quiet button-small", "Log in");
      login.href = "/login.html";
      const register = element("a", "button button-primary button-small", "Create account");
      register.href = "/register.html";
      actions.append(login, register);
    }
    bar.append(brand, nav, actions);
    header.append(bar);
    root.replaceChildren(header);
  }

  function showNotice(target, message, kind = "") {
    if (!target) return;
    target.className = `notice${kind ? ` notice-${kind}` : ""}`;
    target.textContent = message;
  }

  function money(amount) {
    const value = Number(amount);
    return Number.isFinite(value)
      ? new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(value)
      : "Price unavailable";
  }

  function date(value) {
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? "Date unavailable" : parsed.toLocaleString();
  }

  async function products() {
    const data = await api("/api/products/");
    if (!Array.isArray(data)) throw new Error("Product service returned an unexpected response.");
    return data;
  }

  async function orders() {
    const data = await api("/api/orders/");
    if (!Array.isArray(data)) throw new Error("Order service returned an unexpected response.");
    return data;
  }

  async function wishlist() {
    const data = await api("/api/products/wishlist");
    if (!Array.isArray(data)) throw new Error("Product service returned an unexpected wishlist.");
    return data;
  }

  function addToWishlist(productId) {
    return api("/api/products/wishlist", {
      method: "POST",
      body: JSON.stringify({ product_id: Number(productId) }),
    });
  }

  function removeFromWishlist(productId) {
    return api(`/api/products/wishlist/${encodeURIComponent(productId)}`, {
      method: "DELETE",
    });
  }

  function cart() {
    try {
      const value = JSON.parse(localStorage.getItem(CART_KEY) || "[]");
      if (!Array.isArray(value)) return [];
      return value.filter((item) =>
        Number.isInteger(Number(item.product_id)) &&
        Number.isInteger(Number(item.quantity)) &&
        Number(item.product_id) > 0 &&
        Number(item.quantity) > 0
      ).map((item) => ({
        product_id: Number(item.product_id),
        quantity: Number(item.quantity),
      }));
    } catch {
      return [];
    }
  }

  function saveCart(items) {
    localStorage.setItem(CART_KEY, JSON.stringify(items));
    document.querySelectorAll(".cart-count").forEach((badge) => {
      const count = cartCount();
      badge.textContent = String(count);
      badge.setAttribute("aria-label", `${count} items in cart`);
    });
  }

  function cartCount() {
    return cart().reduce((total, item) => total + item.quantity, 0);
  }

  function addToCart(product, quantity = 1) {
    const stock = Number(product.stock);
    if (!Number.isInteger(quantity) || quantity < 1 || !Number.isInteger(stock) || stock < 1) {
      throw new Error("This product is currently out of stock.");
    }
    const items = cart();
    const existing = items.find((item) => item.product_id === Number(product.id));
    const nextQuantity = (existing?.quantity || 0) + quantity;
    if (nextQuantity > stock) {
      throw new Error(`Only ${stock} units are currently available.`);
    }
    if (existing) existing.quantity = nextQuantity;
    else items.push({ product_id: Number(product.id), quantity });
    saveCart(items);
  }

  function productCard(product) {
    const card = element("article", "product-card");
    const art = element("div", "product-art");
    art.setAttribute("aria-hidden", "true");
    art.append(element("span", "", String(product.name || "?").trim().charAt(0).toUpperCase() || "?"));
    const info = element("div", "product-info");
    const name = element("h3", "", product.name || "Unnamed product");
    const description = element("p", "", product.description || "A thoughtful addition to your everyday.");
    const category = element("span", "stock", product.category || "General");
    const meta = element("div", "product-meta");
    meta.append(
      element("strong", "product-price", money(product.price)),
      element("span", "stock", Number(product.stock) > 0 ? `${product.stock} in stock` : "Out of stock")
    );
    const actions = element("div", "product-actions");
    const detail = element("a", "button button-quiet button-small", "Details");
    detail.href = `/product-details.html?id=${encodeURIComponent(product.id)}`;
    const add = element("button", "button button-primary button-small", "Add to cart");
    add.type = "button";
    add.disabled = Number(product.stock) < 1;
    add.addEventListener("click", () => {
      try {
        addToCart(product);
        showNotice(document.querySelector("#products-notice, #home-notice, #detail-notice"), `${product.name} added to your cart.`, "success");
      } catch (error) {
        showNotice(document.querySelector("#products-notice, #home-notice, #detail-notice"), error.message, "error");
      }
    });
    const save = element("button", "button button-quiet button-small", "Save");
    save.type = "button";
    save.setAttribute("aria-label", `Save ${product.name || "product"} to wishlist`);
    save.addEventListener("click", async () => {
      if (!session()) {
        const next = `${location.pathname}${location.search}`;
        location.assign(`/login.html?next=${encodeURIComponent(next)}`);
        return;
      }
      save.disabled = true;
      try {
        await addToWishlist(product.id);
        save.textContent = "Saved";
        save.setAttribute("aria-label", `${product.name || "Product"} saved to wishlist`);
        showNotice(
          document.querySelector("#products-notice, #home-notice, #detail-notice"),
          `${product.name} saved to your wishlist.`,
          "success"
        );
      } catch (error) {
        showNotice(
          document.querySelector("#products-notice, #home-notice, #detail-notice"),
          error.message,
          "error"
        );
      } finally {
        save.disabled = false;
      }
    });
    actions.append(detail, save, add);
    info.append(category, name, description, meta, actions);
    card.append(art, info);
    return card;
  }

  function orderItems(order) {
    if (Array.isArray(order.items)) return order.items;
    if (typeof order.items === "string") {
      try {
        const parsed = JSON.parse(order.items);
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    }
    return [];
  }

  function safeNext() {
    const candidate = new URLSearchParams(location.search).get("next") || "/dashboard.html";
    return candidate.startsWith("/") && !candidate.startsWith("//")
      ? candidate
      : "/dashboard.html";
  }

  window.Store = {
    api,
    addToCart,
    cart,
    cartCount,
    date,
    element,
    money,
    orderItems,
    orders,
    addToWishlist,
    productCard,
    products,
    renderShell,
    requireAuth,
    safeNext,
    saveCart,
    session,
    showNotice,
    removeFromWishlist,
    wishlist,
  };
  document.addEventListener("DOMContentLoaded", renderShell);
})();
