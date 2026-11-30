// profile-menu.js: replaces header Log in / Create account with a Clerk avatar menu and updates body CTAs when signed in.

import { api } from "./api.js";
import { loadClerk } from "./clerk.js";
import { homeFor, logout } from "./session.js";

function initialsFrom(text) {
  const parts = (text || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "U";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function makeAvatar(imageUrl, label) {
  const wrap = document.createElement("span");
  wrap.className = "profile-avatar";
  const fallback = () => {
    const span = document.createElement("span");
    span.className = "profile-avatar__initials";
    span.textContent = initialsFrom(label);
    wrap.replaceChildren(span);
  };
  if (imageUrl) {
    const img = document.createElement("img");
    img.src = imageUrl;
    img.alt = "";
    img.referrerPolicy = "no-referrer";
    img.addEventListener("error", fallback, { once: true });
    wrap.appendChild(img);
  } else {
    fallback();
  }
  return wrap;
}

function buildDropdown(displayName, handleOrEmail, imageUrl, workspaceUrl) {
  const root = document.createElement("div");
  root.className = "profile-menu";

  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "profile-menu__trigger";
  trigger.setAttribute("aria-haspopup", "menu");
  trigger.setAttribute("aria-expanded", "false");
  trigger.setAttribute("aria-label", "Account menu");
  trigger.appendChild(makeAvatar(imageUrl, displayName));

  const menu = document.createElement("div");
  menu.className = "profile-menu__dropdown";
  menu.setAttribute("role", "menu");
  menu.hidden = true;

  const head = document.createElement("div");
  head.className = "profile-menu__head";
  head.appendChild(makeAvatar(imageUrl, displayName));
  const meta = document.createElement("div");
  meta.className = "profile-menu__meta";
  const nameEl = document.createElement("p");
  nameEl.className = "profile-menu__name";
  nameEl.textContent = displayName;
  meta.appendChild(nameEl);
  if (handleOrEmail) {
    const subEl = document.createElement("p");
    subEl.className = "profile-menu__sub";
    subEl.textContent = handleOrEmail;
    meta.appendChild(subEl);
  }
  head.appendChild(meta);
  menu.appendChild(head);

  const links = [
    ["My workspace", workspaceUrl],
    ["Media library", "/pages/media-library.html"],
    ["Social accounts", "/pages/social-accounts.html"],
    ["Content studio", "/pages/content-studio.html"],
    ["Video editor", "/pages/video-editor.html"],
    ["Automation", "/pages/automation.html"],
    ["Analytics", "/pages/analytics.html"],
  ];

  const list = document.createElement("div");
  list.className = "profile-menu__list";
  links.forEach(([label, href]) => {
    const a = document.createElement("a");
    a.href = href;
    a.textContent = label;
    a.setAttribute("role", "menuitem");
    list.appendChild(a);
  });
  menu.appendChild(list);

  const foot = document.createElement("div");
  foot.className = "profile-menu__foot";
  const logoutBtn = document.createElement("button");
  logoutBtn.type = "button";
  logoutBtn.className = "profile-menu__logout";
  logoutBtn.setAttribute("role", "menuitem");
  logoutBtn.textContent = "Log out";
  logoutBtn.addEventListener("click", logout);
  foot.appendChild(logoutBtn);
  menu.appendChild(foot);

  function setOpen(open, focusFirst = false) {
    menu.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    if (open && focusFirst) {
      const first = menu.querySelector('[role="menuitem"]');
      if (first) first.focus();
    }
  }

  trigger.addEventListener("click", (event) => {
    event.stopPropagation();
    setOpen(menu.hidden);
  });

  trigger.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true, true);
    }
  });

  menu.addEventListener("keydown", (event) => {
    const items = Array.from(menu.querySelectorAll('[role="menuitem"]'));
    const idx = items.indexOf(document.activeElement);
    if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      trigger.focus();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      items[(idx + 1) % items.length]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      items[(idx - 1 + items.length) % items.length]?.focus();
    }
  });

  document.addEventListener("click", (event) => {
    if (!menu.hidden && !root.contains(event.target)) {
      setOpen(false);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !menu.hidden) {
      setOpen(false);
      trigger.focus();
    }
  });

  root.append(trigger, menu);
  return root;
}

function updateBodyCtas(workspaceUrl) {
  const main = document.querySelector("main");
  if (!main) return;
  main.querySelectorAll('a[href="/register.html"]').forEach((link) => {
    link.href = workspaceUrl;
    link.textContent = "Open my workspace";
  });
  main.querySelectorAll('a[href="/login.html"]').forEach((link) => {
    link.hidden = true;
  });
}

async function initProfileMenu() {
  const nav = document.getElementById("site-nav");
  if (!nav) return;

  let clerk;
  try {
    clerk = await loadClerk();
  } catch {
    return; // Signed-out header stays untouched if Clerk is unavailable.
  }
  if (!clerk?.user) return;

  let appUser = null;
  try {
    appUser = await api.get("/api/me");
  } catch {
    appUser = null;
  }

  const workspaceUrl = appUser ? homeFor(appUser.role) : "/onboarding.html";
  const clerkUser = clerk.user;
  const displayName = appUser?.name || clerkUser.fullName || clerkUser.firstName || "Account";
  const handleOrEmail = clerkUser.username
    ? `@${clerkUser.username}`
    : (clerkUser.primaryEmailAddress?.emailAddress || "");
  const imageUrl = clerkUser.hasImage === false ? "" : (clerkUser.imageUrl || "");

  const loginLink = nav.querySelector('a[href="/login.html"]');
  const registerLink = nav.querySelector('a[href="/register.html"]');
  if (loginLink) loginLink.hidden = true;
  if (registerLink) registerLink.hidden = true;

  nav.appendChild(buildDropdown(displayName, handleOrEmail, imageUrl, workspaceUrl));
  updateBodyCtas(workspaceUrl);
}

initProfileMenu();
