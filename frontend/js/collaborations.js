// collaborations.js: Creator Opt-In + Verified Metrics, Seller Discovery with custom filters & match reasons, and Invitations.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);
let creatorSearchPage = 1;
let creatorSearchRequest = 0;
let creatorCampaigns = [];
let selectedCreator = null;
let creatorSearchTimer = null;
let creatorCampaignError = "";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const fmtMetric = (n) => (n === null || n === undefined ? "Not available" : Number(n).toLocaleString());
const displayError = (error) => {
  if (error?.status === 401) return "Your session expired. Sign in again to continue.";
  if (error?.status === 403) return "This workspace does not have permission to view this information.";
  if (error?.status === 0) return "CreatorOS could not reach the server. Check your connection and try again.";
  return error?.message || "CreatorOS could not load this information. Try again.";
};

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
      el("p", "row__meta", `${item.campaign_title ? `${item.campaign_title} | ` : ""}Followers: ${fmtMetric(item.creator_followers)} (${item.creator_metrics_status || "Not available"}) | Avg views: ${fmtMetric(item.creator_avg_views)} (${item.creator_metrics_status || "Not available"})${item.offer_amount ? ` | Offer: ${item.offer_amount}` : ""}`),
      item.creator_metrics_source ? el("p", "row__meta", `Metrics source: ${item.creator_metrics_source}${item.creator_metrics_updated_at ? ` · Updated ${new Date(item.creator_metrics_updated_at).toLocaleDateString()}` : ""}`) : null,
      item.message ? el("p", "row__meta", item.message) : null
    );
    row.append(main);
    if (role === "creator" && item.status === "invited") {
      const actions = el("div", "toolbar");
      const accept = el("button", "btn btn-primary btn-sm", "Accept");
      accept.type = "button";
      accept.addEventListener("click", async () => {
        accept.disabled = true;
        try {
          const saved = await api.patch(`/api/brand/collaborations/${item.id}`, { status: "accepted" });
          if (saved.status !== "accepted") throw new Error("The invitation status was not confirmed.");
          showToast("Collaboration accepted.", "success");
          await loadCollaborations(role);
        } catch (error) { accept.disabled = false; showToast(displayError(error), "error"); }
      });
      const decline = el("button", "btn btn-secondary btn-sm", "Decline");
      decline.type = "button";
      decline.addEventListener("click", async () => {
        decline.disabled = true;
        try {
          const saved = await api.patch(`/api/brand/collaborations/${item.id}`, { status: "declined" });
          if (saved.status !== "declined") throw new Error("The invitation status was not confirmed.");
          showToast("Collaboration declined.", "success");
          await loadCollaborations(role);
        } catch (error) { decline.disabled = false; showToast(displayError(error), "error"); }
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
        try {
          const saved = await api.post(`/api/brand/campaigns/${campaign.id}/apply`, { message });
          if (!saved?.id || saved.status !== "applied") throw new Error("CreatorOS did not confirm that the application was saved.");
          showToast("Application sent.", "success");
          await loadCampaigns();
          await loadCollaborations("creator");
        }
        catch (error) { apply.disabled = false; showToast(error.message, "error"); }
      });
      row.append(apply);
    }
    list.append(row);
  });
}

async function loadActiveCampaigns() {
  creatorCampaignError = "";
  try {
    const campaigns = await api.get("/api/brand/campaigns");
    creatorCampaigns = campaigns.filter((campaign) => campaign.status === "active");
  } catch (error) {
    creatorCampaignError = displayError(error);
  }
}

async function inviteCreator(creator) {
  await loadActiveCampaigns();
  const dialog = $("creator-invite-dialog");
  const campaignSelect = $("creator-invite-campaign");
  selectedCreator = creator;
  $("creator-invite-recipient").textContent = `Invitation for ${creator.name}. Choose one of your active campaigns and review the message before sending.`;
  $("creator-invite-error").hidden = true;
  $("creator-invite-error").textContent = "";
  $("creator-invite-offer").value = "";
  $("creator-invite-message").value = "";
  campaignSelect.replaceChildren(new Option("Select a campaign", ""));
  creatorCampaigns.forEach((campaign) => campaignSelect.add(new Option(campaign.title, String(campaign.id))));
  if (creatorCampaignError || !creatorCampaigns.length) {
    $("creator-invite-error").textContent = creatorCampaignError || "You need an active campaign before inviting a creator. Use the Create a campaign link, then return here.";
    $("creator-invite-error").hidden = false;
    $("creator-invite-send").disabled = true;
  } else {
    $("creator-invite-send").disabled = false;
  }
  dialog.showModal();
}

function renderCreatorResults(result) {
  const list = $("creator-results-list");
  const summary = $("creator-results-summary");
  const pagination = $("creator-results-pagination");
  list.replaceChildren();
  if (!result.eligible_total) {
    if (result.incomplete_profile_total) {
      list.append(el("li", "row__meta", `${result.incomplete_profile_total} creator${result.incomplete_profile_total === 1 ? " has" : "s have"} opted in but still need to choose a niche. They can complete that field under Brand Deals; CreatorOS will keep their profile out of search until then.`));
    } else {
      list.append(el("li", "row__meta", "No creators have opted in to discovery yet. Creators can enable Open to brand deals and choose a niche under Brand Deals. Profiles are never made discoverable without the creator's consent."));
    }
  } else if (!result.total) {
    list.append(el("li", "row__meta", "No eligible creators match these filters. Reset the filters or broaden your search."));
  } else {
    result.items.forEach((creator) => {
      const row = el("li", "article", "");
      row.className = "creator-match-card";
      const main = el("div", "row__main");
      const details = [
        `Followers/subscribers: ${fmtMetric(creator.followers)} (${creator.metrics_status})`,
        `Average views: ${fmtMetric(creator.avg_views)} (${creator.metrics_status})`,
        `Niche: ${creator.niche}`,
        `Languages: ${creator.language}`,
        `Location: ${creator.location}`,
      ];
      const verifiedDate = creator.metrics_status === "Verified" && creator.verified_at
        ? new Date(creator.verified_at).toLocaleDateString()
        : "";
      main.append(
        el("p", "row__title", `${creator.name} — ${creator.match_score}% match`),
        el("p", "row__meta", details.join(" · ")),
        creator.connected_platforms?.length ? el("p", "row__meta", `Connected platforms shared: ${creator.connected_platforms.join(", ")}`) : null,
        creator.metrics_source ? el("p", "row__meta", `${creator.metrics_status}: ${creator.metrics_source}${verifiedDate ? ` · Updated ${verifiedDate}` : ""}`) : null,
        el("p", "row__meta", `Why they match: ${(creator.match_reasons || []).join(" · ")}`),
        creator.bio ? el("p", "row__meta", creator.bio) : null,
      );
      const inviteButton = el("button", "btn btn-primary btn-sm", "Invite to campaign");
      inviteButton.type = "button";
      inviteButton.addEventListener("click", () => inviteCreator(creator));
      row.append(main, inviteButton);
      list.append(row);
    });
  }
  summary.textContent = `${result.total} matching · ${result.eligible_total} discoverable${result.incomplete_profile_total ? ` · ${result.incomplete_profile_total} opted-in profile${result.incomplete_profile_total === 1 ? "" : "s"} incomplete` : ""}`;
  pagination.hidden = result.total_pages <= 1;
  $("creator-page-label").textContent = `Page ${result.page} of ${result.total_pages}`;
  $("creator-page-prev").disabled = result.page <= 1;
  $("creator-page-next").disabled = result.page >= result.total_pages;
}

async function searchCreators(page = 1) {
  const requestId = ++creatorSearchRequest;
  creatorSearchPage = page;
  const list = $("creator-results-list");
  const summary = $("creator-results-summary");
  list.replaceChildren(el("li", "row__meta", "Searching opted-in creator profiles…"));
  summary.textContent = "Loading creator matches…";
  $("creator-results-pagination").hidden = true;
  const form = $("creator-filter-form");
  const submit = form.querySelector("button[type='submit']");
  submit.disabled = true;
  const params = new URLSearchParams({ page: String(page), page_size: "20" });
  const fields = [
    ["min_followers", "f-followers"], ["min_views", "f-views"], ["niche", "f-niche"],
    ["language", "f-language"], ["location", "f-location"], ["q", "f-keyword"],
  ];
  fields.forEach(([key, id]) => {
    const value = $(id).value.trim();
    if (value) params.set(key, value);
  });
  try {
    const result = await api.get(`/api/brand/creators/search?${params.toString()}`);
    if (requestId !== creatorSearchRequest) return;
    renderCreatorResults(result);
  } catch (error) {
    if (requestId !== creatorSearchRequest) return;
    list.replaceChildren(el("li", "form-error", displayError(error)));
    summary.textContent = "Creator matches could not be loaded.";
  } finally {
    if (requestId === creatorSearchRequest) submit.disabled = false;
  }
}

async function initCreatorOptIn() {
  const renderStatus = (p) => {
    if (p.verified_followers !== null || p.verified_avg_views !== null) {
      const date = p.verified_at ? new Date(p.verified_at) : null;
      const dt = date && !Number.isNaN(date.valueOf()) ? date.toLocaleDateString() : "";
      $("c-verified-status").textContent = `Verified (${p.verified_source}${dt ? ` · ${dt}` : ""}): Followers ${fmtMetric(p.verified_followers)}, Avg views ${fmtMetric(p.verified_avg_views)}`;
    } else {
      $("c-verified-status").textContent = "Verified metrics: Not synced yet. Connect YouTube or Instagram and click Sync Verified Metrics.";
    }
  };

  const p = await api.get("/api/brand/creator-profile");
  $("c-open-deals").checked = Boolean(p.open_to_deals);
  $("c-niche").required = Boolean(p.open_to_deals);
  $("c-open-deals").addEventListener("change", () => {
    $("c-niche").required = $("c-open-deals").checked;
  });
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
    const filterForm = $("creator-filter-form");
    filterForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearTimeout(creatorSearchTimer);
      await searchCreators(1);
    });
    filterForm.addEventListener("input", () => {
      clearTimeout(creatorSearchTimer);
      creatorSearchTimer = setTimeout(() => searchCreators(1), 300);
    });
    filterForm.addEventListener("change", () => {
      clearTimeout(creatorSearchTimer);
      creatorSearchTimer = setTimeout(() => searchCreators(1), 100);
    });
    $("creator-filter-reset").addEventListener("click", () => {
      clearTimeout(creatorSearchTimer);
      filterForm.reset();
      searchCreators(1);
    });
    $("creator-page-prev").addEventListener("click", () => searchCreators(Math.max(1, creatorSearchPage - 1)));
    $("creator-page-next").addEventListener("click", () => searchCreators(creatorSearchPage + 1));
    $("creator-invite-cancel").addEventListener("click", () => $("creator-invite-dialog").close());
    $("creator-invite-dialog").addEventListener("click", (event) => {
      if (event.target === $("creator-invite-dialog")) $("creator-invite-dialog").close();
    });
    $("creator-invite-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const send = $("creator-invite-send");
      const error = $("creator-invite-error");
      if (!selectedCreator || !$("creator-invite-campaign").value) {
        error.textContent = "Choose an active campaign before sending the invitation.";
        error.hidden = false;
        return;
      }
      send.disabled = true;
      error.hidden = true;
      try {
        const saved = await api.post("/api/brand/collaborations", {
          creator_user_id: selectedCreator.creator_user_id,
          campaign_id: Number($("creator-invite-campaign").value),
          offer_amount: $("creator-invite-offer").value.trim(),
          message: $("creator-invite-message").value.trim(),
        });
        if (!saved?.id || saved.status !== "invited") throw new Error("CreatorOS did not confirm that the invitation was saved.");
        $("creator-invite-dialog").close();
        showToast(`Invitation sent to ${selectedCreator.name}.`, "success");
        selectedCreator = null;
        await Promise.all([loadCollaborations("seller"), searchCreators(creatorSearchPage)]);
      } catch (requestError) {
        error.textContent = displayError(requestError);
        error.hidden = false;
      } finally {
        send.disabled = false;
      }
    });

    await loadActiveCampaigns();
    await searchCreators(1);
  } else {
    $("collab-title").textContent = "Brand Deals";
    $("collab-intro").textContent = "Opt in to brand deals, control your shared metrics, and respond to invitations.";
    $("creator-optin-panel").hidden = false;
    try { await initCreatorOptIn(); }
    catch (error) {
      $("c-verified-status").textContent = displayError(error);
      showToast(displayError(error), "error");
    }
    $("campaign-discovery-panel").hidden = false;
    try { await loadCampaigns(); }
    catch (error) { $("campaign-results-list").replaceChildren(el("li", "form-error", displayError(error))); }
  }

  try { await loadCollaborations(role); }
  catch (error) { $("collab-list").replaceChildren(el("li", "form-error", displayError(error))); }
}
