document.addEventListener("DOMContentLoaded", () => {
  const user = Store.requireAuth();
  if (!user) return;
  document.querySelector("#profile-email").textContent = user.email || "Unavailable";
  document.querySelector("#profile-role").textContent = user.role || "customer";
  document.querySelector("#profile-logout").addEventListener("click", () => {
    localStorage.removeItem("store.accessToken");
    location.assign("/");
  });
});
