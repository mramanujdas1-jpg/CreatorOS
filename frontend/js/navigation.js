// navigation.js: builds the app sidebar from one list, so the menu is edited in one place.
// Which links show depends on the signed-in user's role (creator or seller).

import { logout } from "./session.js";

const NAV_ITEMS = {
  creator: [
    { id: "dashboard", label: "Workspace", href: "/pages/creator-dashboard.html" },
    { id: "ai-agent", label: "AI Workspace", href: "/pages/ai-agent.html" },
    { id: "social-accounts", label: "Platforms", href: "/pages/social-accounts.html" },
    { id: "automation", label: "Automation", href: "/pages/automation.html" },
    { id: "video-editor", label: "AI Video Editor", href: "/pages/video-editor.html" },
    { id: "content-studio", label: "Content Studio", href: "/pages/content-studio.html" },
    { id: "media-library", label: "Media Library", href: "/pages/media-library.html" },
    { id: "analytics", label: "Analytics", href: "/pages/analytics.html" },
    { id: "collaborations", label: "Brand Deals", href: "/pages/collaborations.html" },
  ],
  seller: [
    { id: "dashboard", label: "Brand Home", href: "/pages/seller-dashboard.html" },
    { id: "ai-agent", label: "AI Workspace", href: "/pages/ai-agent.html" },
    { id: "collaborations", label: "Find Creators", href: "/pages/collaborations.html" },
    { id: "campaigns", label: "Campaigns", href: "/pages/campaigns.html" },
  ],
};

export function renderSidebar(user) {
  const nav = document.getElementById("sidebar-nav");
  if (!nav) return;

  const currentPage = document.body.dataset.page;
  NAV_ITEMS[user.role].forEach((item) => {
    const link = document.createElement("a");
    link.href = item.href;
    link.textContent = item.label;
    if (item.id === currentPage) link.setAttribute("aria-current", "page");
    nav.appendChild(link);
  });

  const account = document.getElementById("sidebar-account");
  if (account) {
    const name = document.createElement("p");
    name.className = "sidebar__account-name";
    name.textContent = user.name;
    const role = document.createElement("p");
    role.className = "sidebar__account-role";
    role.textContent = user.role === "creator" ? "Content creator" : "Product seller or brand";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-secondary btn-block";
    button.textContent = "Log out";
    button.addEventListener("click", logout);
    account.append(name, role, button);
  }
}
