document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth(true)) return;
  const root = document.querySelector("#users-list");
  const notice = document.querySelector("#users-notice");
  const search = document.querySelector("#user-search");
  let users = [];
  const self = Store.session()?.claims;

  function render() {
    const query = search.value.trim().toLocaleLowerCase();
    const filtered = users.filter((user) =>
      `${user.id} ${user.email} ${user.role}`.toLocaleLowerCase().includes(query)
    );
    root.replaceChildren();
    if (!filtered.length) {
      root.append(Store.element("div", "empty-state", "No users match your search."));
      return;
    }
    const wrapper = Store.element("div", "table-wrap");
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const header = document.createElement("tr");
    ["User", "Email", "Role", "Registered", "Orders", "Role management"].forEach((label) => {
      header.append(Store.element("th", "", label));
    });
    head.append(header);
    const body = document.createElement("tbody");
    filtered.forEach((user) => {
      const row = document.createElement("tr");
      row.append(
        Store.element("td", "", `#${user.id}`),
        Store.element("td", "", user.email),
        Store.element("td", "", user.role),
        Store.element("td", "", Store.date(user.created_at))
      );
      const history = document.createElement("td");
      const ordersLink = Store.element("a", "", "View orders");
      ordersLink.href = `/admin-orders.html?user_id=${encodeURIComponent(user.id)}`;
      history.append(ordersLink);
      row.append(history);
      const controls = document.createElement("td");
      const role = document.createElement("select");
      role.className = "select";
      ["customer", "admin"].forEach((value) => role.add(new Option(value, value)));
      role.value = user.role;
      role.setAttribute("aria-label", `Role for ${user.email}`);
      role.disabled = String(self?.sub) === String(user.id);
      role.addEventListener("change", async () => {
        if (!window.confirm(`Change ${user.email}'s role to ${role.value}? They must sign in again to receive updated access.`)) {
          role.value = user.role;
          return;
        }
        role.disabled = true;
        try {
          await Store.api(`/api/auth/users/${encodeURIComponent(user.id)}/role`, {
            method: "PATCH",
            body: JSON.stringify({ role: role.value }),
          });
          Store.showNotice(notice, `Updated ${user.email} to ${role.value}.`, "success");
          await load();
        } catch (error) {
          Store.showNotice(notice, error.message, "error");
          role.value = user.role;
          role.disabled = String(self?.sub) === String(user.id);
        }
      });
      controls.append(role);
      row.append(controls);
      body.append(row);
    });
    table.append(head, body);
    wrapper.append(table);
    root.append(wrapper);
    Store.showNotice(notice, `${filtered.length} of ${users.length} users shown.`);
  }

  async function load() {
    root.replaceChildren(Store.element("div", "loading", "Loading users…"));
    try {
      const result = await Store.api("/api/auth/users");
      if (!Array.isArray(result)) throw new Error("Auth service returned an unexpected user list.");
      users = result;
      render();
    } catch (error) {
      root.replaceChildren(Store.element("div", "empty-state", error.message));
      Store.showNotice(notice, error.message, "error");
    }
  }

  search.addEventListener("input", render);
  document.querySelector("#refresh-users").addEventListener("click", load);
  load();
});
