// page-boot.js: starts a page. Gets the signed-in user and makes sure the sidebar is drawn exactly once.
import { requireSession } from "./session.js";
import { renderSidebar } from "./navigation.js";

export async function bootPage() {
  const user = await requireSession();
  if (!user) return null;
  const nav = document.getElementById("sidebar-nav");
  const start = Date.now();
  // main.js normally draws the sidebar. Wait briefly, and draw it ourselves only if it did not.
  while (nav && !nav.children.length && Date.now() - start < 1500) await new Promise((r) => setTimeout(r, 100));
  if (nav && !nav.children.length) { renderSidebar(user); document.body.classList.add("is-ready"); }
  return user;
}