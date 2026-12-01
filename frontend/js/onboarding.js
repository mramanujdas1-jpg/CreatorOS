// onboarding.js: the one-time step after the first sign-in where the person chooses creator or seller.

import { api } from "./api.js";
import { loadClerk } from "./clerk.js";
import { homeFor, logout } from "./session.js";
import { validateForm } from "./shared/validation.js";
import { showToast } from "./shared/toast.js";

export async function initOnboarding() {
  const form = document.getElementById("onboard-form");
  try {
    const clerk = await loadClerk();
    if (!clerk.user) { window.location.replace("/login.html"); return; }
    try {
      const existing = await api.get("/api/me");   // already set up: go straight to the role's workspace
      window.location.replace(homeFor(existing.role));
      return;
    } catch (error) {
      if (error.status !== 404) throw error;       // 404 means "not onboarded yet", which is what we expect here
    }
    form.querySelector("#name").value = clerk.user.fullName || clerk.user.firstName || "";
    form.hidden = false;
  } catch (error) {
    showToast(error.message, "error", 0);
    return;
  }

  document.getElementById("switch-account").addEventListener("click", logout);
  form.noValidate = true;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const { valid, firstInvalid } = validateForm(form);
    if (!valid) { showToast("Choose an account type and enter your name.", "error"); firstInvalid.focus(); return; }
    const values = Object.fromEntries(new FormData(form));
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const created = await api.post("/api/me/onboard", { name: values.name, role: values.role });
      showToast("All set. Opening CreatorOS.", "success");
      setTimeout(() => window.location.assign(homeFor(created.role)), 600);
    } catch (error) {
      showToast(error.message, "error");
      button.disabled = false;
    }
  });
}
