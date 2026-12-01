// seller-dashboard.js: Seller Home — enforces seller onboarding, displays business summary, AI content ideas (drafts only), campaign status, and products.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderBrandSummary(profile) {
  const box = $("brand-summary-body");
  box.replaceChildren();
  const list = el("ul", "list");
  const rows = [
    ["Brand", profile.brand_name],
    ["Business type", profile.playbook?.label || profile.business_type],
    ["Products / Services", profile.description || "Not provided"],
    ["Target audience", profile.target_audience || "Not provided"],
    ["Goals", profile.goals || "Not provided"],
    ["Budget", profile.budget || "Not provided"],
  ];
  rows.forEach(([label, val]) => {
    const li = el("li", "row");
    const main = el("div", "row__main");
    main.append(el("p", "row__meta", label), el("p", "row__title", val));
    li.append(main);
    list.append(li);
  });
  box.append(list);
}

function renderPlaybook(playbook) {
  const box = $("playbook-body");
  if (!box || !playbook) return;
  box.replaceChildren();
  box.append(el("p", "row__meta", `Recommended formats for ${playbook.label}: ${(playbook.recommended_formats || []).join(" · ")}`));
}

async function loadCampaignStatus() {
  const list = $("campaign-status-list");
  const items = await api.get("/api/brand/campaigns");
  list.replaceChildren();
  if (!items.length) {
    list.append(el("li", "row__meta", "No campaigns yet. Launch your first campaign to get started."));
    return;
  }
  items.slice(0, 5).forEach((c) => {
    const li = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${c.title} (${c.status})`),
      el("p", "row__meta", `${c.preferred_platform.toUpperCase()}${c.budget ? ` · Budget: ${c.budget}` : ""}`)
    );
    li.append(main);
    list.append(li);
  });
}

async function loadProducts() {
  const items = await api.get("/api/brand/products");
  const list = $("product-list");
  list.replaceChildren();
  if (!items.length) {
    list.append(el("li", "row__meta", "No products added yet."));
    return;
  }
  items.forEach((p) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${p.name}${p.price ? ` — ${p.price}` : ""}`),
      el("p", "row__meta", p.category || "General product")
    );
    const del = el("button", "btn btn-secondary btn-sm", "Remove");
    del.type = "button";
    del.addEventListener("click", async () => {
      del.disabled = true;
      await api.delete(`/api/brand/products/${p.id}`);
      showToast("Product removed.", "success");
      await loadProducts();
    });
    row.append(main, del);
    list.append(row);
  });
}

export async function initSellerDashboard() {
  const profile = await api.get("/api/brand/profile");
  if (!profile.onboarding_completed) {
    window.location.replace("/pages/seller-onboarding.html");
    return;
  }

  $("seller-heading").textContent = profile.brand_name ? `${profile.brand_name} — Brand Home` : "Brand Home";
  renderBrandSummary(profile);
  renderPlaybook(profile.playbook);

  await Promise.all([loadCampaignStatus(), loadProducts()]);

  $("btn-generate-ideas").addEventListener("click", async () => {
    const btn = $("btn-generate-ideas");
    const list = $("ai-ideas-list");
    btn.disabled = true;
    btn.textContent = "Generating...";
    list.replaceChildren(el("li", "row__meta", "Generating draft ideas with Gemini..."));
    try {
      const data = await api.post("/api/brand/content-ideas", {});
      list.replaceChildren();
      if (data.summary) list.append(el("li", "row__meta", `${data.summary} (Draft only · ${data.model})`));
      (data.ideas || []).forEach((idea) => {
        const li = el("li", "row");
        const main = el("div", "row__main");
        main.append(
          el("p", "row__title", `${idea.title} [${idea.format} · ${idea.platform}]`),
          el("p", "row__meta", `Hook: ${idea.hook}`),
          el("p", "row__meta", idea.brief)
        );
        li.append(main);
        list.append(li);
      });
      if (!data.ideas?.length) list.append(el("li", "row__meta", "No ideas returned. Try again."));
    } catch (err) {
      list.replaceChildren(el("li", "row__meta", err.message));
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate AI Ideas";
    }
  });

  $("product-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.post("/api/brand/products", {
        name: $("prod-name").value.trim(),
        price: $("prod-price").value.trim(),
        category: $("prod-cat").value.trim(),
      });
      $("product-form").reset();
      showToast("Product added.", "success");
      await loadProducts();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}
