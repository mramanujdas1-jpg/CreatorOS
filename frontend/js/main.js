// main.js: loaded on every page. It starts the shared features and the page-specific script.

import { CONTACT } from "./config.js";
import { api } from "./api.js";
import { initMobileMenus } from "./shared/mobile-menu.js";
import { renderSidebar } from "./navigation.js";
import { requireSession } from "./session.js";
import { loadClerk } from "./clerk.js";
import { initWorkflowTabs } from "./workflow-tabs.js";
import { initTourDemos } from "./tour-demo.js";

// Keeps the copyright year correct without editing HTML each January.
function setCopyrightYear() {
  document.querySelectorAll("[data-year]").forEach((element) => {
    element.textContent = String(new Date().getFullYear());
  });
}

// Fills clickable email and phone links from config.js, or hides them when empty.
function fillContactDetails() {
  document.querySelectorAll("[data-contact-email]").forEach((container) => {
    const link = container.querySelector("a");
    if (!CONTACT.email || !link) { container.hidden = true; return; }
    link.href = `mailto:${CONTACT.email}`;
    link.textContent = CONTACT.email;
  });
  document.querySelectorAll("[data-contact-phone]").forEach((container) => {
    const link = container.querySelector("a");
    if (!CONTACT.phone || !link) { container.hidden = true; return; }
    link.href = `tel:${CONTACT.phone.replace(/[^\d+]/g, "")}`;
    link.textContent = CONTACT.phone;
  });
}

// Login and register pages: show Clerk's sign-in or sign-up form.
async function initClerkPages() {
  const mount = document.querySelector("[data-clerk-mount]");
  if (!mount) return;
  const note = document.getElementById("clerk-message");
  try {
    const clerk = await loadClerk();
    if (clerk.user) { window.location.replace("/onboarding.html"); return; } // signed in already: onboarding routes onward
    if (mount.dataset.clerkMount === "sign-up") {
      clerk.mountSignUp(mount, { signInUrl: "/login.html", forceRedirectUrl: "/onboarding.html" });
    } else {
      clerk.mountSignIn(mount, { signUpUrl: "/register.html", forceRedirectUrl: "/onboarding.html" });
    }
  } catch (error) {
    note.textContent = error.message;
    note.hidden = false;
  }
}

setCopyrightYear();
fillContactDetails();
initMobileMenus();
initWorkflowTabs();
initTourDemos();
await initClerkPages();

// App pages (the workspace) stay hidden until the server confirms who is signed in.
if (document.body.classList.contains("app")) {
  let user = await requireSession();
  if (user && user.role === "seller" && document.body.dataset.page !== "seller-onboarding") {
    try {
      const brandProfile = await api.get("/api/brand/profile");
      if (!brandProfile.onboarding_completed) {
        window.location.replace("/pages/seller-onboarding.html");
        user = null;
      }
    } catch { /* let page-level error handling deal with transient API errors */ }
  }
  if (user) renderSidebar(user);
  document.body.classList.toggle("is-ready", Boolean(user));
  if (user && document.body.dataset.page === "automation") {
    (await import("./automation.js")).initAutomation();
  }
  if (user && document.body.dataset.page === "social-accounts") {
    (await import("./social-accounts.js")).initSocialAccounts();
  }
  if (user && document.body.dataset.page === "content-studio") {
    (await import("./content-studio.js")).initContentStudio();
  }
  if (user && document.body.dataset.page === "video-editor") {
    (await import("./video-editor.js")).initVideoEditor();
  }
  if (user && document.body.dataset.page === "analytics") {
    (await import("./analytics.js")).initAnalytics();
  }
  if (user && document.body.dataset.page === "dashboard" && user.role === "seller") {
    (await import("./seller-dashboard.js")).initSellerDashboard();
  }
  if (user && document.body.dataset.page === "seller-onboarding") {
    (await import("./seller-onboarding.js")).initSellerOnboarding();
  }
  if (user && document.body.dataset.page === "campaigns") {
    (await import("./campaigns.js")).initCampaigns();
  }
  if (user && document.body.dataset.page === "collaborations") {
    (await import("./collaborations.js")).initCollaborations(user);
  }
  if (user && document.body.dataset.page === "ai-agent") {
    (await import("./agent-workspace.js")).initAgentWorkspace(user);
  }
  if (user && document.body.dataset.page !== "ai-agent") {
    (await import("./ai-assistant.js")).initAIAssistant(user);
  }
}

if (document.getElementById("onboard-form")) {
  (await import("./onboarding.js")).initOnboarding();
}
