// campaigns.js: Seller campaign creation and management.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const fmtCount = (n) => (n >= 1000000 ? `${n / 1000000}M` : `${Math.round(n / 1000)}K`);

async function loadCampaigns() {
  const items = await api.get("/api/brand/campaigns");
  const list = $("campaign-list");
  list.replaceChildren();
  if (!items.length) {
    list.append(el("li", "row__meta", "No campaigns yet. Create your first campaign above."));
    return;
  }
  items.forEach((c) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${c.title}${c.budget ? ` (${c.budget})` : ""}`),
      el("p", "row__meta", `${c.preferred_platform.toUpperCase()} | Min ${fmtCount(c.min_followers)}+ followers | Min ${fmtCount(c.min_avg_views)}+ views${c.requires_video_editor ? " | Video Editor required" : ""}`),
      el("p", "row__meta", c.deliverables || c.objective)
    );
    const actions = el("div", "toolbar");
    const findLink = el("a", "btn btn-primary btn-sm", "Find Creators");
    findLink.href = `/pages/collaborations.html?min_followers=${c.min_followers}&min_views=${c.min_avg_views}&platform=${encodeURIComponent(c.preferred_platform)}`;
    const del = el("button", "btn btn-secondary btn-sm", "Delete");
    del.type = "button";
    del.addEventListener("click", async () => {
      del.disabled = true;
      await api.delete(`/api/brand/campaigns/${c.id}`);
      showToast("Campaign deleted.", "success");
      await loadCampaigns();
    });
    actions.append(findLink, del);
    row.append(main, actions);
    list.append(row);
  });
}

export async function initCampaigns() {
  await loadCampaigns();

  $("campaign-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.post("/api/brand/campaigns", {
        title: $("camp-title").value.trim(),
        objective: $("camp-objective").value.trim(),
        budget: $("camp-budget").value.trim(),
        preferred_platform: $("camp-platform").value,
        min_followers: Number($("camp-followers").value),
        min_avg_views: Number($("camp-views").value),
        requires_video_editor: $("camp-editor").checked,
        deliverables: $("camp-deliverables").value.trim(),
      });
      $("campaign-form").reset();
      showToast("Campaign created.", "success");
      await loadCampaigns();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}
