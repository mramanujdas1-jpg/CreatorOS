// navigation.js: builds the app sidebar from one list, so the menu is edited in one place.
// Which links show depends on the signed-in user's role (creator or seller).

import { logout } from "./session.js";

const NAV_ITEMS = {
  creator: [
    { id: "dashboard", label: "Workspace", href: "/pages/creator-dashboard.html" },
    { id: "media-library", label: "Media library", href: "/pages/media-library.html" },
    { id: "automation", label: "Automation", href: "/pages/automation.html" },
    { id: "social-accounts", label: "Social accounts", href: "/pages/social-accounts.html" },
    { id: "content-studio", label: "Content studio", href: "/pages/content-studio.html" },
    { id: "video-editor", label: "Video editor", href: "/pages/video-editor.html" },
    { id: "analytics", label: "Analytics", href: "/pages/analytics.html" },
    { id: "collaborations", label: "Collaborations", href: "/pages/collaborations.html" },
  ],
  seller: [
    { id: "dashboard", label: "Home", href: "/pages/seller-dashboard.html" },
    { id: "media-library", label: "Media library", href: "/pages/media-library.html" },
    { id: "automation", label: "Automation", href: "/pages/automation.html" },
    { id: "social-accounts", label: "Social accounts", href: "/pages/social-accounts.html" },
    { id: "content-studio", label: "Content studio", href: "/pages/content-studio.html" },
    { id: "video-editor", label: "Video editor", href: "/pages/video-editor.html" },
    { id: "analytics", label: "Analytics", href: "/pages/analytics.html" },
    { id: "campaigns", label: "Campaigns", href: "/pages/campaigns.html" },
    { id: "collaborations", label: "Collaborations", href: "/pages/collaborations.html" },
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