document.addEventListener("DOMContentLoaded", () => {
  const loginForm = document.querySelector("#login-form");
  const registerForm = document.querySelector("#register-form");
  const form = loginForm || registerForm;
  if (!form) return;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector('button[type="submit"]');
    const notice = document.querySelector("#auth-notice");
    const isLogin = Boolean(loginForm);
    const email = form.elements.email.value.trim();
    const password = form.elements.password.value;
    button.disabled = true;
    Store.showNotice(notice, isLogin ? "Signing you in…" : "Creating your account…");

    try {
      const result = await Store.api(`/api/auth/${isLogin ? "login" : "register"}`, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      if (!isLogin) {
        Store.showNotice(notice, "Your account is ready. Log in to continue.", "success");
        form.reset();
        return;
      }
      if (!result?.access_token || !result.user) {
        throw new Error("The authentication service returned an incomplete login response.");
      }
      localStorage.setItem("store.accessToken", result.access_token);
      location.assign(Store.safeNext());
    } catch (error) {
      Store.showNotice(notice, error.message, "error");
    } finally {
      button.disabled = false;
    }
  });
});
