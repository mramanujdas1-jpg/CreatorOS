// home.js: the Home page. Each block loads on its own, so one failure never blanks the page.
import { api } from "./api.js";
import { showToast } from "./shared/toast.js";
import { bootPage } from "./page-boot.js";

const $ = (selector) => document.querySelector(selector);
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
const when = (iso) => {
  if (!iso) return "";
  const date = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
};
const cap = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) : "");

function emptyBox(title, text) {
  const box = el("div", "empty");
  box.append(el("p", "empty__title", title), el("p", "empty__text", text));
  return box;
}

function greet(user) {
  const hour = new Date().getHours();
  const part = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  $("#greeting").textContent = `${part}, ${(user.name || "").split(" ")[0] || "creator"}`;
}

async function decide(draft, decision, label) {
  await api.post(`/api/drafts/${draft.id}/decision`, { decision });
  showToast(decision === "approve"
    ? `Approved: ${label}. Download the video to upload it manually.`
    : `Skipped: ${label}.`, "success");
  await renderApprovals();
}

async function renderApprovals() {
  const body = $("#approvals-body");
  const allDrafts = await api.get("/api/drafts");
  const pending = allDrafts.filter((draft) => (draft.status || "pending_approval") === "pending_approval");
  const approvedDownloads = allDrafts.filter((draft) => draft.status === "approved" && (draft.video_url || draft.platform === "linkedin")).slice(0, 3);
  if (!pending.length && !approvedDownloads.length) {
    body.replaceChildren(emptyBox("Nothing is waiting for you", "When it is time to post, the post proposed for you appears here for a yes or no."));
    return;
  }
  const list = el("ul", "list");
  pending.slice(0, 5).forEach((draft) => {
    const row = el("li", "row"), main = el("div", "row__main"), actions = el("div", "toolbar");
    main.append(el("p", "row__title", draft.title),
      el("p", "row__meta", `${cap(draft.platform)}${draft.caption ? ` | ${draft.caption.slice(0, 120)}` : ""}`));
    if (draft.hashtags) main.append(el("p", "row__meta", draft.hashtags));
    if (draft.trend_note) main.append(el("p", "row__meta", `Trends: ${draft.trend_note}`));
    if (draft.video_url) {
      const video = el("video", "media-card__preview");
      video.controls = true; video.preload = "metadata"; video.src = draft.video_url;
      video.style.maxWidth = "20rem"; video.style.marginTop = "0.5rem";
      main.append(video);
    }
    [["Approve", "approve", true], ["Not now", "reject", false]].forEach(([label, decision, primary]) => {
      const button = el("button", `btn ${primary ? "btn-primary" : "btn-secondary"} btn-sm`, label);
      button.type = "button";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try { await decide(draft, decision, draft.title); } catch (error) { showToast(error.message, "error"); button.disabled = false; }
      });
      actions.append(button);
    });
    const editBtn = el("button", "btn btn-secondary btn-sm", "Edit caption");
    editBtn.type = "button";
    editBtn.addEventListener("click", async () => {
      const next = window.prompt("Edit caption", draft.caption || "");
      if (next === null) return;
      try { await api.patch(`/api/drafts/${draft.id}`, { caption: next }); showToast("Caption updated.", "success"); await renderApprovals(); }
      catch (error) { showToast(error.message, "error"); }
    });
    const reEdit = el("a", "btn btn-secondary btn-sm", "Re-edit");
    reEdit.href = "/pages/video-editor.html";
    actions.append(editBtn, reEdit);
    row.append(main, actions);
    list.append(row);
  });
  approvedDownloads.forEach((draft) => {
    const row = el("li", "row"), main = el("div", "row__main"), actions = el("div", "toolbar");
    main.append(el("p", "row__title", `${draft.title} (Approved)`), el("p", "row__meta", draft.note || "Ready."));
    if (draft.video_url) {
      const dl = el("a", "btn btn-secondary btn-sm", "Download video");
      dl.href = draft.video_url;
      dl.setAttribute("download", "");
      actions.append(dl);
    }
    if (draft.platform === "linkedin" && draft.publish_status !== "published") {
      const pub = el("button", "btn btn-primary btn-sm", "Publish to LinkedIn");
      pub.type = "button";
      pub.addEventListener("click", async () => {
        pub.disabled = true;
        pub.textContent = "Publishing...";
        try {
          const out = await api.post(`/api/drafts/${draft.id}/publish`, {});
          showToast(`Published to LinkedIn (${out.external_post_id || "ok"})`, "success");
          await renderApprovals();
        } catch (error) {
          showToast(error.message, "error");
          await renderApprovals();
        }
      });
      actions.append(pub);
    }
    row.append(main, actions);
    list.append(row);
  });
  body.replaceChildren(list);
}

async function renderAccounts() {
  const list = $("#accounts-body");
  const connections = await api.get("/api/connections");
  list.replaceChildren(...connections.map((item) => {
    const row = el("li", "row"), main = el("div", "row__main");
    const status = !item.configured ? "Not set up on the server yet" : item.connected ? `Connected as ${item.account_name}` : "Not connected";
    main.append(el("p", "row__title", item.label), el("p", "row__meta", status));
    row.append(main);
    if (item.configured && !item.connected) {
      const link = el("a", "btn btn-secondary btn-sm", "Connect");
      link.href = "/pages/social-accounts.html";
      row.append(link);
    }
    return row;
  }));
}

async function renderActivity() {
  const list = $("#activity-body");
  const items = (await api.get("/api/notifications")).slice(0, 5);
  if (!items.length) { list.replaceChildren(emptyBox("No activity yet", "Reminders and review requests will show up here.")); return; }
  list.replaceChildren(...items.map((item) => {
    const row = el("li", "row"), main = el("div", "row__main");
    main.append(el("p", "row__title", item.title), el("p", "row__meta", `${item.body} | ${when(item.created_at)}`));
    row.append(main);
    return row;
  }));
}

async function init() {
  const user = await bootPage();
  if (!user) return;
  greet(user);
  const blocks = [[renderApprovals, "#approvals-body"], [renderAccounts, "#accounts-body"], [renderActivity, "#activity-body"]];
  await Promise.all(blocks.map(async ([render, target]) => {
    try { await render(); } catch (error) { $(target).replaceChildren(el("p", "row__meta", `Could not load this section: ${error.message}`)); }
  }));
}

init();