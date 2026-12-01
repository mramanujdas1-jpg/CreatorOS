// collaborations.js: Creator Opt-In + Verified Metrics, Seller Discovery with custom filters & match reasons, and Invitations.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const fmtMetric = (n) => (n === null || n === undefined ? "Not available" : Number(n).toLocaleString());

async function loadCollaborations(role) {
  const items = await api.get("/api/brand/collaborations");
  const list = $("collab-list");
  list.replaceChildren();
  if (!items.length) {
    list.append(el("li", "row__meta", role === "seller" ? "No invitations sent yet." : "No brand invitations yet."));
    return;
  }
  items.forEach((item) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${item.creator_name} — ${item.status.toUpperCase()}`),
      el("p", "row__meta", `${item.campaign_title ? `${item.campaign_title} | ` : ""}Followers: ${fmtMetric(item.creator_followers)} | Avg views: ${fmtMetric(item.creator_avg_views)} (${item.creator_metrics_status || "Not available"})${item.offer_amount ? ` | Offer: ${item.offer_amount}` : ""}`),
      item.message ? el("p", "row__meta", item.message) : null
    );
    row.append(main);
    if (role === "creator" && item.status === "invited") {
      const actions = el("div", "toolbar");
      const accept = el("button", "btn btn-primary btn-sm", "Accept");
      accept.type = "button";
      accept.addEventListener("click", async () => {
        await api.patch(`/api/brand/collaborations/${item.id}`, { status: "accepted" });
        showToast("Collaboration accepted.", "success");
        await loadCollaborations(role);
      });
      const decline = el("button", "btn btn-secondary btn-sm", "Decline");
      decline.type = "button";
      decline.addEventListener("click", async () => {
        await api.patch(`/api/brand/collaborations/${item.id}`, { status: "declined" });
        showToast("Collaboration declined.", "success");
        await loadCollaborations(role);
      });
      actions.append(accept, decline);
      row.append(actions);
    } else if (role === "creator" && item.status === "applied") {
      const withdraw = el("button", "btn btn-secondary btn-sm", "Withdraw application");
      withdraw.type = "button";
      withdraw.addEventListener("click", async () => {
        try { await api.patch(`/api/brand/collaborations/${item.id}`, { status: "withdrawn" }); showToast("Application withdrawn.", "success"); await loadCollaborations(role); }
        catch (error) { showToast(error.message, "error"); }
      });
      row.append(withdraw);
    } else if (role === "seller" && item.status === "applied") {
      const actions = el("div", "toolbar");
      for (const [status, label] of [["accepted", "Accept application"], ["declined", "Decline"]]) {
        const button = el("button", status === "accepted" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm", label);
        button.type = "button";
        button.addEventListener("click", async () => { try { await api.patch(`/api/brand/collaborations/${item.id}`, { status }); showToast(`Application ${status}.`, "success"); await loadCollaborations(role); } catch (error) { showToast(error.message, "error"); } });
        actions.append(button);
      }
      row.append(actions);
    } else if (role === "seller" && item.status === "accepted") {
      const complete = el("button", "btn btn-secondary btn-sm", "Mark completed");
      complete.type = "button";
      complete.addEventListener("click", async () => {
        if (!window.confirm("Mark this accepted collaboration completed?")) return;
        complete.disabled = true;
        try {
          await api.patch(`/api/brand/collaborations/${item.id}`, { status: "completed" });
          showToast("Collaboration marked complete.", "success");
          await loadCollaborations(role);
        } catch (error) {
          complete.disabled = false;
          showToast(error.message, "error");
        }
      });
      row.append(complete);
    }
    list.append(row);
  });
}

async function loadCampaigns() {
  const campaigns = await api.get("/api/brand/campaigns/discover");
  const list = $("campaign-results-list");
  list.replaceChildren();
  if (!campaigns.length) { list.append(el("li", "row__meta", "No open campaigns are available right now.")); return; }
  campaigns.forEach((campaign) => {
    const row = el("li", "row");
    const details = el("div", "row__main");
    details.append(el("p", "row__title", `${campaign.title} — ${campaign.brand_name}`),
      el("p", "row__meta", `${campaign.objective} | ${campaign.preferred_platform} | Minimum ${fmtMetric(campaign.min_followers)} followers and ${fmtMetric(campaign.min_avg_views)} avg views`),
      campaign.deliverables ? el("p", "row__meta", campaign.deliverables) : null,
      campaign.application_status ? el("p", "row__meta", `Status: ${campaign.application_status}`) : null);
    row.append(details);
    if (!campaign.application_status) {
      const apply = el("button", "btn btn-primary btn-sm", "Apply");
      apply.type = "button";
      apply.addEventListener("click", async () => {
        const message = window.prompt("Add a short message to the brand (optional):", "");
        if (message === null) return;
        apply.disabled = true;
        try { await api.post(`/api/brand/campaigns/${campaign.id}/apply`, { message }); showToast("Application sent.", "success"); await loadCampaigns(); await loadCollaborations("creator"); }
        catch (error) { apply.disabled = false; showToast(error.message, "error"); }
      });
      row.append(apply);
    }
    list.append(row);
  });
}

async function searchCreators() {
  const params = new URLSearchParams();
  if ($("f-followers").value.trim()) params.set("min_followers", $("f-followers").value.trim());
  if ($("f-views").value.trim()) params.set("min_views", $("f-views").value.trim());
  if ($("f-niche").value) params.set("niche", $("f-niche").value);
  if ($("f-language").value.trim()) params.set("language", $("f-language").value.trim());
  if ($("f-location").value.trim()) params.set("location", $("f-location").value.trim());

  const creators = await api.get(`/api/brand/creators?${params.toString()}`);
  const list = $("creator-results-list");
  list.replaceChildren();
  if (!creators.length) {
    list.append(el("li", "row__meta", "No opted-in creators match those filters yet."));
    return;
  }

  creators.forEach((c) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    const verifiedNote = c.metrics_status === "Verified" && c.verified_at
      ? `Verified (${c.metrics_source} · ${new Date(`${c.verified_at}Z`).toLocaleDateString()})`
      : c.metrics_status;

    main.append(
      el("p", "row__title", `${c.name} — ${c.match_score}% Match [${verifiedNote}]`),
      el("p", "row__meta", `Followers: ${fmtMetric(c.followers)} | Avg views: ${fmtMetric(c.avg_views)} | Niche: ${c.niche} | Language: ${c.language} | Location: ${c.location}`),
      el("p", "row__meta", `Why they match: ${(c.match_reasons || []).join(" · ")}`),
      c.bio ? el("p", "row__meta", c.bio) : null
    );

    const inviteBtn = el("button", "btn btn-primary btn-sm", "Invite to Brand");
    inviteBtn.type = "button";
    inviteBtn.addEventListener("click", async () => {
      const offer = window.prompt(`Enter offer for ${c.name} (optional):`, "");
      if (offer === null) return;
      inviteBtn.disabled = true;
      try {
        await api.post("/api/brand/collaborations", {
          creator_user_id: c.creator_user_id,
          creator_key: c.creator_key,
          creator_name: c.name,
          creator_platform: c.platform === "Not available" ? "" : c.platform,
          creator_followers: c.followers || 0,
          creator_avg_views: c.avg_views || 0,
          offer_amount: offer.trim(),
          message: `Invited by brand (${(c.match_reasons || []).join(", ")}).`,
        });
        showToast(`Invitation sent to ${c.name}.`, "success");
        await loadCollaborations("seller");
      } catch (err) {
        showToast(err.message, "error");
        inviteBtn.disabled = false;
      }
    });
    row.append(main, inviteBtn);
    list.append(row);
  });
}

async function initCreatorOptIn() {
  const renderStatus = (p) => {
    if (p.verified_followers !== null || p.verified_avg_views !== null) {
      const dt = p.verified_at ? new Date(`${p.verified_at}Z`).toLocaleDateString() : "";
      $("c-verified-status").textContent = `Verified (${p.verified_source}${dt ? ` · ${dt}` : ""}): Followers ${fmtMetric(p.verified_followers)}, Avg views ${fmtMetric(p.verified_avg_views)}`;
    } else {
      $("c-verified-status").textContent = "Verified metrics: Not synced yet. Connect YouTube or Instagram and click Sync Verified Metrics.";
    }
  };

  const p = await api.get("/api/brand/creator-profile");
  $("c-open-deals").checked = Boolean(p.open_to_deals);
  $("c-share-verified").checked = Boolean(p.share_verified_metrics);
  $("c-niche").value = p.niche || "";
  $("c-language").value = p.language || "";
  $("c-location").value = p.location || "";
  $("c-bio").value = p.bio || "";
  $("c-sr-followers").value = p.self_reported_followers ?? "";
  $("c-sr-views").value = p.self_reported_avg_views ?? "";
  renderStatus(p);

  $("c-sync-btn").addEventListener("click", async () => {
    const btn = $("c-sync-btn");
    btn.disabled = true;
    try {
      const updated = await api.post("/api/brand/creator-profile/sync-verified", {});
      renderStatus(updated);
      showToast("Verified metrics synced.", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("creator-optin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const fVal = $("c-sr-followers").value.trim();
      const vVal = $("c-sr-views").value.trim();
      const updated = await api.put("/api/brand/creator-profile", {
        open_to_deals: $("c-open-deals").checked,
        share_verified_metrics: $("c-share-verified").checked,
        niche: $("c-niche").value,
        language: $("c-language").value.trim(),
        location: $("c-location").value.trim(),
        bio: $("c-bio").value.trim(),
        self_reported_followers: fVal === "" ? null : Number(fVal),
        self_reported_avg_views: vVal === "" ? null : Number(vVal),
      });
      renderStatus(updated);
      showToast("Brand deals profile saved.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

export async function initCollaborations(user) {
  const role = user?.role || "creator";
  if (role === "seller") {
    $("collab-title").textContent = "Find & Match Creators";
    $("collab-intro").textContent = "Filter opted-in creators by your own criteria. Metrics show Verified, Unverified, or Not available.";
    $("seller-discovery-panel").hidden = false;

    $("creator-filter-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      await searchCreators();
    });

    await searchCreators();
  } else {
    $("collab-title").textContent = "Brand Deals";
    $("collab-intro").textContent = "Opt in to brand deals, control your shared metrics, and respond to invitations.";
    $("creator-optin-panel").hidden = false;
    await initCreatorOptIn();
    $("campaign-discovery-panel").hidden = false;
    await loadCampaigns();
  }

  await loadCollaborations(role);
}
