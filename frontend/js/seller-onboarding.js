// seller-onboarding.js: Required first-login business onboarding for sellers/brands.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);

export async function initSellerOnboarding() {
  const isEdit = new URLSearchParams(window.location.search).get("edit") === "1";
  try {
    const profile = await api.get("/api/brand/profile");
    if (profile.onboarding_completed && !isEdit) {
      window.location.replace("/pages/seller-dashboard.html");
      return;
    }
    $("so-brand-name").value = profile.brand_name || "";
    $("so-business-type").value = profile.business_type || "ecommerce";
    $("so-audience").value = profile.target_audience || "";
    $("so-budget").value = profile.budget || "";
    $("so-goals").value = profile.goals || "";
    $("so-website").value = profile.website || "";
    $("so-products").value = profile.description || "";
  } catch (err) {
    showToast(err.message, "error");
  }

  $("seller-onboard-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("so-submit-btn");
    btn.disabled = true;
    try {
      await api.put("/api/brand/profile", {
        brand_name: $("so-brand-name").value.trim(),
        business_type: $("so-business-type").value,
        target_audience: $("so-audience").value.trim(),
        budget: $("so-budget").value.trim(),
        goals: $("so-goals").value.trim(),
        website: $("so-website").value.trim(),
        description: $("so-products").value.trim(),
      });
      showToast("Business profile saved.", "success");
      window.location.assign("/pages/seller-dashboard.html");
    } catch (err) {
      showToast(err.message, "error");
      btn.disabled = false;
    }
  });
}
