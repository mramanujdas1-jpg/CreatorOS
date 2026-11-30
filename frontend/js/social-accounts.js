// social-accounts.js: link and unlink Instagram, Facebook and YouTube, and show the data each platform allows.
// Tokens never reach the browser. This page only sees names, statuses and numbers from our API.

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
// Numbers a platform did not provide stay visibly "Not available". We never fill them in.
const fmt = (value) => (value === null || value === undefined ? "Not available" : Number(value).toLocaleString());
const date = (iso) => (iso ? new Date(iso).toLocaleDateString([], { dateStyle: "medium" }) : "Date not available");

function button(label, handler, primary = false) {
  const node = el("button", `btn ${primary ? "btn-primary" : "btn-secondary"} btn-sm`, label);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    try { await handler(); } catch (error) { showToast(error.message, "error"); node.disabled = false; }
  });
  return node;
}

function stat(label, value) {
  const box = el("div", "stat");
  box.append(el("p", "stat__value", fmt(value)), el("p", "row__meta", label));
  return box;
}

function renderOverview(platform, label, data) {
  const panel = $("#overview-panel"), body = $("#overview-body");
  $("#overview-title").textContent = `${label} data`;
  const stats = el("div", "stats"), list = el("ul", "list");
  if (platform === "youtube") {
    stats.append(stat("Subscribers", data.channel.subscribers), stat("Total views", data.channel.views), stat("Videos", data.channel.videos));
    data.videos.forEach((video) => {
      const row = el("li", "row"), main = el("div", "row__main"), meta = `${date(video.published_at)} | Views ${fmt(video.views)} | Likes ${fmt(video.likes)} | Comments ${fmt(video.comments)}`;
      main.append(el("p", "row__title", video.title), el("p", "row__meta", meta));
      if (video.thumbnail) { const img = el("img", "thumb"); img.src = video.thumbnail; img.alt = ""; img.loading = "lazy"; img.referrerPolicy = "no-referrer"; row.append(img); }
      row.append(main);
      list.append(row);
    });
  } else if (platform === "instagram") {
    stats.append(stat("Followers", data.profile.followers), stat("Following", data.profile.following), stat("Posts", data.profile.posts));
    data.media.forEach((post) => {
      const row = el("li", "row"), main = el("div", "row__main");
      main.append(el("p", "row__title", (post.caption || "No caption").slice(0, 120)),
        el("p", "row__meta", `${date(post.published_at)} | ${post.type || "Post"} | Likes ${fmt(post.likes)} | Comments ${fmt(post.comments)}`));
      row.append(main);
      list.append(row);
    });
  } else if (platform === "linkedin") {
    const row = el("li", "row"), main = el("div", "row__main");
    main.append(el("p", "row__title", data.profile?.name || "LinkedIn member"),
      el("p", "row__meta", data.note || "Connected via LinkedIn OpenID Connect."));
    row.append(main);
    list.append(row);
  } else {
    (data.pages.length ? data.pages : [null]).forEach((page) => {
      const row = el("li", "row"), main = el("div", "row__main");
      main.append(el("p", "row__title", page ? page.name : "No Pages found for this account"), el("p", "row__meta", page ? page.category || "" : ""));
      row.append(main);
      list.append(row);
    });
  }
  body.replaceChildren(...[stats.children.length ? stats : null, list.children.length ? list : el("p", "row__meta", "Nothing to show yet.")].filter(Boolean));
  panel.hidden = false;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function load() {
  const connections = await api.get("/api/connections");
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
        button("View data", async () => { renderOverview(item.platform, item.label, await api.get(`/api/connections/${item.platform}/overview`)); }),
        button("Disconnect", async () => {
          if (!window.confirm(`Disconnect ${item.label}? CreatorOS will delete its saved access.`)) return;
          await api.delete(`/api/connections/${item.platform}`);
          $("#overview-panel").hidden = true;
          showToast(`${item.label} disconnected.`, "success");
          await load();
        }));
    } else {
      status.textContent = "Not connected";
      actions.append(button(`Connect ${item.label}`, async () => {
        const { authorize_url } = await api.post(`/api/connections/${item.platform}/start`);
        window.location.assign(authorize_url); // the platform's own sign-in screen opens here
      }, true));
    }
  });
}

export async function initSocialAccounts() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("connected")) showToast("Connected. CreatorOS can now read the data this platform allows.", "success");
  if (params.get("error")) showToast(ERRORS[params.get("error")] || ERRORS.provider_error, "error");
  if (params.toString()) window.history.replaceState(null, "", window.location.pathname);
  try { await load(); } catch (error) { showToast(error.message, "error"); }
}
