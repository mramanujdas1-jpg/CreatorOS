// social-accounts.js: link/unlink platforms and open dedicated workspaces for connected platforms only.
// Disconnected platforms show one clear Connect CTA (or honest server status) and nothing else.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (selector, root = document) => root.querySelector(selector);
const ERRORS = {
  denied: "The connection was cancelled or refused.",
  invalid_state: "That sign-in link was not valid. Please try again.",
  expired_state: "That sign-in link expired. Please try again.",
  no_channel: "That Google account has no YouTube channel.",
  expired: "The connection expired. Please connect again.",
  server_not_ready: "The server is not fully set up for connections yet.",
  provider_error: "The platform returned an error. Please try again.",
  server_error: "Something went wrong on our server while connecting. Please try again.",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const fmt = (value) => (value === null || value === undefined ? "Not available" : Number(value).toLocaleString());
const date = (iso) => (iso ? new Date(iso).toLocaleDateString([], { dateStyle: "medium" }) : "Date not available");

function button(label, handler, primary = false) {
  const node = el("button", `btn ${primary ? "btn-primary" : "btn-secondary"} btn-sm`, label);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    try { await handler(); } catch (error) { showToast(error.message, "error"); } finally { node.disabled = false; }
  });
  return node;
}

function stat(label, value) {
  const box = el("div", "stat");
  box.append(el("p", "stat__value", fmt(value)), el("p", "row__meta", label));
  return box;
}

function quickActionLink(title, subtitle, href) {
  const a = el("a", "quick");
  a.href = href;
  a.append(el("span", "quick__title", title), el("span", "quick__text", subtitle));
  return a;
}

function noticeRow(title, meta) {
  const box = el("div", "row");
  const main = el("div", "row__main");
  main.append(el("p", "row__title", title), el("p", "row__meta", meta));
  box.append(main);
  return box;
}

function renderLinkedInWorkspace(body, data) {
  body.append(
    noticeRow(
      `Connected Member: ${data?.profile?.name || "LinkedIn member"}`,
      `${data?.note || "Connected via LinkedIn OpenID Connect."} Video editing and post/comment automation are disabled on LinkedIn.`
    )
  );

  // 1. LinkedIn Post Writer (AI Draft -> Approval Queue -> Publish to member profile if w_member_social exists)
  const writerHead = el("h3", "", "LinkedIn Post Writer (Draft & Approval)");
  writerHead.style.marginTop = "1rem";
  const writerForm = el("form", "form-grid");
  writerForm.style.margin = "0.5rem 0";
  writerForm.innerHTML = `
    <div class="field"><label>Topic</label><input class="input" name="topic" required minlength="3" maxlength="500" placeholder="e.g. What we learned launching our latest product"></div>
    <div class="field"><label>Tone</label><select class="input" name="tone"><option value="professional">Professional</option><option value="storytelling">Storytelling</option><option value="educational">Educational</option><option value="friendly">Friendly</option></select></div>
    <div class="field" style="align-self:end;"><button class="btn btn-primary btn-sm" type="submit">Generate AI Draft</button></div>
  `;
  const draftBox = el("div", "");
  draftBox.hidden = true;
  draftBox.innerHTML = `
    <div class="field"><label>Draft Title</label><input class="input" id="li-draft-title" maxlength="150"></div>
    <div class="field"><label>Post Text</label><textarea class="input" id="li-draft-body" rows="4" maxlength="2000"></textarea></div>
    <div class="toolbar">
      <button class="btn btn-secondary btn-sm" type="button" id="li-queue-btn">Save to Approval Queue</button>
      <button class="btn btn-primary btn-sm" type="button" id="li-publish-btn" hidden>Approve &amp; Publish to Profile</button>
    </div>
  `;
  let savedDraftId = null;

  writerForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(writerForm);
    const submitBtn = writerForm.querySelector("button[type=submit]");
    submitBtn.disabled = true;
    try {
      const draft = await api.post("/api/ai/generate", {
        topic: String(fd.get("topic") || "").trim(),
        platform: "linkedin",
        tone: String(fd.get("tone") || "professional"),
      });
      draftBox.querySelector("#li-draft-title").value = draft.title || "";
      draftBox.querySelector("#li-draft-body").value = draft.caption || draft.script || "";
      draftBox.hidden = false;
      savedDraftId = null;
      draftBox.querySelector("#li-publish-btn").hidden = true;
      showToast("AI draft ready. Review before saving or publishing.", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      submitBtn.disabled = false;
    }
  });

  draftBox.querySelector("#li-queue-btn").addEventListener("click", async () => {
    const title = draftBox.querySelector("#li-draft-title").value.trim();
    const caption = draftBox.querySelector("#li-draft-body").value.trim();
    if (!title) { showToast("Enter a draft title.", "error"); return; }
    try {
      const created = await api.post("/api/drafts", { title, caption, platform: "linkedin" });
      savedDraftId = created.id;
      draftBox.querySelector("#li-publish-btn").hidden = false;
      showToast("Saved to approval queue.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  draftBox.querySelector("#li-publish-btn").addEventListener("click", async () => {
    if (!savedDraftId) return;
    const pubBtn = draftBox.querySelector("#li-publish-btn");
    pubBtn.disabled = true;
    try {
      await api.post(`/api/drafts/${savedDraftId}/decision`, { decision: "approve" });
      const published = await api.post(`/api/drafts/${savedDraftId}/publish`, {});
      showToast(`Published to LinkedIn (${published.external_post_id || "ok"}).`, "success");
      pubBtn.hidden = true;
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      pubBtn.disabled = false;
    }
  });

  // 2. Manual Brand & Contact Tracker (DB-backed)
  const trackerHead = el("h3", "", "Manual Brand & Contact Tracker");
  trackerHead.style.marginTop = "1.25rem";
  const trackerNote = el("p", "row__meta", "Maintained manually by you. CreatorOS does not read your LinkedIn connections or messages.");
  const trackerForm = el("form", "form-grid");
  trackerForm.style.margin = "0.5rem 0 0.75rem";
  trackerForm.innerHTML = `
    <div class="field"><label>Type</label><select class="input" name="kind"><option value="contact">Contact</option><option value="brand">Brand</option></select></div>
    <div class="field"><label>Name</label><input class="input" name="name" required maxlength="120" placeholder="Person or brand name"></div>
    <div class="field"><label>Organization / Role</label><input class="input" name="organization" maxlength="120" placeholder="Company or role"></div>
    <div class="field"><label>Status</label><select class="input" name="status"><option value="To Connect">To Connect</option><option value="Connected">Connected</option><option value="Pitched">Pitched</option><option value="Partnered">Partnered</option></select></div>
    <div class="field" style="align-self:end;"><button class="btn btn-primary btn-sm" type="submit">Save Entry</button></div>
  `;
  const trackerList = el("ul", "list");

  async function loadContacts() {
    const items = await api.get("/api/connections/linkedin/contacts");
    trackerList.replaceChildren();
    if (!items.length) {
      trackerList.append(el("li", "row__meta", "No manual contacts or brands saved yet."));
      return;
    }
    items.forEach((item) => {
      const row = el("li", "row");
      const main = el("div", "row__main");
      main.append(
        el("p", "row__title", `[${item.kind.toUpperCase()}] ${item.name} — ${item.status}`),
        el("p", "row__meta", item.organization || "No organization listed")
      );
      const del = button("Remove", async () => {
        await api.delete(`/api/connections/linkedin/contacts/${item.id}`);
        showToast("Entry removed.", "success");
        await loadContacts();
      });
      row.append(main, del);
      trackerList.append(row);
    });
  }

  trackerForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(trackerForm);
    try {
      await api.post("/api/connections/linkedin/contacts", {
        kind: String(fd.get("kind") || "contact"),
        name: String(fd.get("name") || "").trim(),
        organization: String(fd.get("organization") || "").trim(),
        status: String(fd.get("status") || "To Connect"),
      });
      trackerForm.reset();
      showToast("Saved to your LinkedIn tracker.", "success");
      await loadContacts();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  body.append(writerHead, writerForm, draftBox, trackerHead, trackerNote, trackerForm, trackerList);
  loadContacts().catch((err) => showToast(err.message, "error"));
}

function renderOverview(platform, label, data) {
  const panel = $("#overview-panel"), body = $("#overview-body");
  $("#overview-title").textContent = `${label} Workspace`;
  body.replaceChildren();

  if (platform === "linkedin") {
    renderLinkedInWorkspace(body, data);
    panel.hidden = false;
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }

  const stats = el("div", "stats");
  const list = el("ul", "list");
  const actionsGrid = el("div", "quick-grid");
  actionsGrid.style.margin = "1rem 0";

  if (platform === "youtube") {
    if (data?.channel) {
      stats.append(stat("Subscribers", data.channel.subscribers), stat("Total views", data.channel.views), stat("Videos", data.channel.videos));
    }
    actionsGrid.append(
      quickActionLink("Content Drafts & Scheduling Queue", "Manage YouTube drafts & approvals", "/pages/automation.html?platform=youtube"),
      quickActionLink("YouTube Analytics", "Channel performance & regional trends", "/pages/analytics.html"),
      quickActionLink("YouTube Script & Title AI", "Draft titles, hooks & scripts", "/pages/content-studio.html?platform=youtube")
    );
    body.append(
      stats,
      actionsGrid,
      noticeRow(
        "Comments & AI Reply Suggestions",
        "Not available yet: reading and replying to YouTube comments requires youtube.force-ssl scope and Google OAuth verification."
      )
    );
    (data?.videos || []).forEach((video) => {
      const row = el("li", "row"), main = el("div", "row__main");
      const meta = `${date(video.published_at)} | Views ${fmt(video.views)} | Likes ${fmt(video.likes)} | Comments ${fmt(video.comments)}`;
      main.append(el("p", "row__title", video.title), el("p", "row__meta", meta));
      if (video.thumbnail) { const img = el("img", "thumb"); img.src = video.thumbnail; img.alt = ""; img.loading = "lazy"; img.referrerPolicy = "no-referrer"; row.append(img); }
      row.append(main);
      list.append(row);
    });
    if (list.children.length) body.append(list);
  } else if (platform === "instagram") {
    if (data?.profile) {
      stats.append(stat("Followers", data.profile.followers), stat("Following", data.profile.following), stat("Posts", data.profile.posts));
    }
    body.append(
      stats,
      noticeRow(
        "Comments, DMs & Story Replies",
        "Waiting for Meta approval. Once Meta App Review grants messaging and comment permissions, they will appear here."
      )
    );
    (data?.media || []).forEach((post) => {
      const row = el("li", "row"), main = el("div", "row__main");
      main.append(
        el("p", "row__title", (post.caption || "No caption").slice(0, 120)),
        el("p", "row__meta", `${date(post.published_at)} | ${post.type || "Post"} | Likes ${fmt(post.likes)} | Comments ${fmt(post.comments)}`)
      );
      row.append(main);
      list.append(row);
    });
    if (list.children.length) body.append(list);
  } else if (platform === "facebook") {
    body.append(
      noticeRow(
        "Page Insights & Publishing",
        "Waiting for Meta approval (pages_read_engagement and pages_manage_posts). Currently showing Pages you manage."
      )
    );
    ((data?.pages && data.pages.length) ? data.pages : [null]).forEach((page) => {
      const row = el("li", "row"), main = el("div", "row__main");
      main.append(el("p", "row__title", page ? page.name : "No Pages found for this account"), el("p", "row__meta", page ? page.category || "" : ""));
      row.append(main);
      list.append(row);
    });
    body.append(list);
  }

  panel.hidden = false;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function openWorkspace(item) {
  const data = await api.get(`/api/connections/${item.platform}/overview`);
  renderOverview(item.platform, item.label, data);
}

async function load() {
  const connections = await api.get("/api/connections");
  const switcherPanel = $("#platform-switcher-panel");
  const switcher = $("#platform-switcher");
  switcher.replaceChildren();

  const connectedItems = connections.filter((c) => c.connected);
  switcherPanel.hidden = connectedItems.length === 0;
  connectedItems.forEach((item) => {
    switcher.append(button(`${item.label} Workspace`, () => openWorkspace(item), true));
  });

  connections.forEach((item) => {
    const row = $(`[data-platform="${item.platform}"]`);
    if (!row) return;
    const status = $("[data-status]", row), actions = $("[data-actions]", row);
    actions.replaceChildren();

    if (!item.configured) {
      status.textContent = "Not set up on the server yet";
    } else if (item.connected) {
      status.textContent = `Connected as ${item.account_name}`;
      actions.append(
        button("Open Workspace", () => openWorkspace(item), true),
        button("Disconnect", async () => {
          if (!window.confirm(`Disconnect ${item.label}? CreatorOS will delete its saved access.`)) return;
          await api.delete(`/api/connections/${item.platform}`);
          $("#overview-panel").hidden = true;
          showToast(`${item.label} disconnected.`, "success");
          await load();
        })
      );
    } else {
      status.textContent = "Not connected";
      actions.append(
        button(`Connect ${item.label}`, async () => {
          const { authorize_url } = await api.post(`/api/connections/${item.platform}/start`);
          window.location.assign(authorize_url);
        }, true)
      );
    }
  });

  const requested = new URLSearchParams(window.location.search).get("platform");
  const target = connectedItems.find((c) => c.platform === requested);
  if (target) await openWorkspace(target);
}

export async function initSocialAccounts() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("connected")) showToast("Connected. CreatorOS can now read the data this platform allows.", "success");
  if (params.get("error")) showToast(ERRORS[params.get("error")] || ERRORS.provider_error, "error");
  if (params.get("connected") || params.get("error")) window.history.replaceState(null, "", window.location.pathname);
  try { await load(); } catch (error) { showToast(error.message, "error"); }
}
