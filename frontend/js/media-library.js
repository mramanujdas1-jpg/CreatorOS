// media-library.js: upload, browse, tag and delete videos and photos. Files stay on our server; this page only sees names and signed preview links.
import { api } from "./api.js";
import { API_BASE_URL } from "./config.js";
import { getToken } from "./clerk.js";
import { showToast } from "./shared/toast.js";
import { bootPage } from "./page-boot.js";

const $ = (selector, root = document) => root.querySelector(selector);
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
const size = (bytes) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
const day = (iso) => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`).toLocaleDateString([], { dateStyle: "medium" });

function uploadOne(file, onProgress) {
  return getToken().then((token) => new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE_URL}/api/media`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded / event.total); };
    xhr.onload = () => {
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* no JSON body */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(body && typeof body.detail === "string" ? body.detail : "Upload failed."));
    };
    xhr.onerror = () => reject(new Error("Cannot reach the server."));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  }));
}

function smallButton(label, handler) {
  const node = el("button", "btn btn-secondary btn-sm", label);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    try { await handler(); } catch (error) { showToast(error.message, "error"); node.disabled = false; }
  });
  return node;
}

function card(item) {
  const li = el("li", "media-card");
  let preview;
  if (item.kind === "video") {
    preview = el("video", "media-card__preview");
    preview.controls = true; preview.preload = "metadata"; preview.playsInline = true;
  } else if (item.kind === "audio") {
    preview = el("audio", "media-card__preview");
    preview.controls = true; preview.preload = "metadata";
  } else {
    preview = el("img", "media-card__preview");
    preview.alt = item.name; preview.loading = "lazy";
  }
  preview.src = item.url;
  const body = el("div", "media-card__body");
  const kindLabel = item.kind === "video" ? "Video" : (item.kind === "audio" ? "Audio" : "Photo");
  body.append(
    el("p", "media-card__name", item.name),
    el("p", "row__meta", `${kindLabel} | ${size(item.size_bytes)} | ${day(item.created_at)}`),
    el("p", "row__meta", item.tags ? `Tags: ${item.tags}` : "No tags yet"),
  );
  if (item.suggested_tags) {
    body.append(el("p", "row__meta", `Suggested: ${item.suggested_tags}`));
  }
  const actions = el("div", "media-card__actions");
  if (item.kind === "image") {
    actions.append(
      smallButton("Suggest tags (AI)", async () => {
        await api.post(`/api/ai/media/${item.id}/suggest-tags`);
        showToast("Tag suggestions ready.", "success");
        await load();
      }),
    );
  }
  if (item.suggested_tags) {
    actions.append(
      smallButton("Accept tags", async () => {
        const merged = [item.tags, item.suggested_tags].filter(Boolean).join(", ");
        await api.patch(`/api/media/${item.id}`, { tags: merged, clear_suggestions: true });
        showToast("Tags saved.", "success");
        await load();
      }),
      smallButton("Dismiss", async () => {
        await api.patch(`/api/media/${item.id}`, { tags: item.tags, clear_suggestions: true });
        await load();
      }),
    );
  }
  actions.append(
    smallButton("Edit tags", async () => {
      const value = window.prompt("Tags, separated by commas", item.tags);
      if (value === null) { await load(); return; }
      await api.patch(`/api/media/${item.id}`, { tags: value });
      await load();
    }),
    smallButton("Delete", async () => {
      if (!window.confirm(`Delete "${item.name}"? This removes the file permanently.`)) { await load(); return; }
      await api.delete(`/api/media/${item.id}`);
      showToast("Deleted.", "success");
      await load();
    }),
  );
  body.append(actions);
  li.append(preview, body);
  return li;
}

async function load() {
  const params = new URLSearchParams();
  if ($("#kind").value) params.set("kind", $("#kind").value);
  if ($("#search").value.trim()) params.set("q", $("#search").value.trim());
  const items = await api.get(`/api/media${params.toString() ? `?${params}` : ""}`);
  $("#grid").replaceChildren(...items.map(card));
  const box = $("#empty");
  box.hidden = items.length > 0;
  if (!items.length) {
    const filtered = params.toString().length > 0;
    box.replaceChildren(el("div", "empty"));
    box.firstChild.append(el("p", "empty__title", filtered ? "No files match" : "Your library is empty"),
      el("p", "empty__text", filtered ? "Try a different search or type." : "Upload your first video or photo above."));
  }
  $("#summary").textContent = items.length ? `${items.length} file${items.length === 1 ? "" : "s"}` : "";
}

async function handleFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  const status = $("#upload-status"), progress = $("#progress"), bar = $("#progress-bar");
  progress.hidden = false;
  let done = 0;
  for (const [index, file] of files.entries()) {
    status.textContent = `Uploading ${index + 1} of ${files.length}: ${file.name}`;
    bar.style.width = "0%";
    try { await uploadOne(file, (fraction) => { bar.style.width = `${Math.round(fraction * 100)}%`; }); done += 1; }
    catch (error) { showToast(`${file.name}: ${error.message}`, "error"); }
  }
  progress.hidden = true;
  status.textContent = done ? `Uploaded ${done} of ${files.length} file${files.length === 1 ? "" : "s"}.` : "";
  $("#file-input").value = "";
  await load();
}

async function init() {
  const user = await bootPage();
  if (!user) return;
  const drop = $("#drop");
  $("#file-input").addEventListener("change", (event) => handleFiles(event.target.files));
  ["dragenter", "dragover"].forEach((name) => drop.addEventListener(name, (event) => { event.preventDefault(); drop.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((name) => drop.addEventListener(name, (event) => { event.preventDefault(); drop.classList.remove("is-over"); }));
  drop.addEventListener("drop", (event) => handleFiles(event.dataTransfer.files));
  let timer;
  $("#search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => load().catch((e) => showToast(e.message, "error")), 300); });
  $("#kind").addEventListener("change", () => load().catch((e) => showToast(e.message, "error")));
  try { await load(); } catch (error) { showToast(error.message, "error"); }
}

init();