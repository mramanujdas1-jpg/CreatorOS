// session.js: who is signed in. App pages call requireSession() before showing anything.
// This guard only decides what the page shows. The API enforces the same rules, so the real protection is on the server.

import { api } from "./api.js";
import { loadClerk } from "./clerk.js";
import { showToast } from "./shared/toast.js";

const HOME = { creator: "/pages/creator-dashboard.html", seller: "/pages/seller-dashboard.html" };

export function homeFor(role) {
  return HOME[role] || "/login.html";
}

// Returns our user record, or null after redirecting (signed out, not onboarded, or the page belongs to the other role).
export async function requireSession() {
  try {
    const clerk = await loadClerk();
    if (!clerk.user) { window.location.replace("/login.html"); return null; }
    const user = await api.get("/api/me");
    const requiredRole = document.body.dataset.role;
    if (requiredRole && requiredRole !== user.role) {
      window.location.replace(homeFor(user.role));
      return null;
    }
    return user;
  } catch (error) {
    if (error.status === 404) { window.location.replace("/onboarding.html"); return null; }
    if (error.status === 401) { window.location.replace("/login.html"); return null; }
    showToast(error.message, "error", 0);
    return null;
  }
}

export async function logout() {
  try {
    const clerk = await loadClerk();
    await clerk.signOut();
  } finally {
    window.location.replace("/login.html");
  }
}
