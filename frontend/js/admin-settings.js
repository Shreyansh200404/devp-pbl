document.addEventListener("DOMContentLoaded", () => {
  if (!Store.requireAuth(true)) return;
  const threshold = document.querySelector("#low-stock-threshold");
  const compact = document.querySelector("#compact-tables");
  const notice = document.querySelector("#settings-notice");
  threshold.value = localStorage.getItem("store.admin.lowStockThreshold") || "5";
  compact.checked = localStorage.getItem("store.admin.compactTables") === "true";
  document.body.classList.toggle("compact-admin", compact.checked);

  compact.addEventListener("change", () => {
    document.body.classList.toggle("compact-admin", compact.checked);
  });
  document.querySelector("#save-settings").addEventListener("click", () => {
    const value = Number(threshold.value);
    if (!Number.isInteger(value) || value < 0 || value > 10000) {
      Store.showNotice(notice, "Enter a whole number from 0 to 10,000.", "error");
      return;
    }
    localStorage.setItem("store.admin.lowStockThreshold", String(value));
    localStorage.setItem("store.admin.compactTables", String(compact.checked));
    Store.showNotice(notice, "Preferences saved in this browser.", "success");
  });
});
