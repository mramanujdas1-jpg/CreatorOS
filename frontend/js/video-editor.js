// video-editor.js: CapCut-style AI-powered multi-track video editing studio.
import { api } from "./api.js";
import { API_BASE_URL } from "./config.js";
import { getToken } from "./clerk.js";
import { showToast } from "./shared/toast.js";
import { cloneTimelineClip, reorderMainClips, splitTimelineClip } from "./video-timeline.mjs";

const $ = (id) => document.getElementById(id);

const TRACK_DEFS = [
  { key: "main_video", label: "Main Video" },
  { key: "overlay", label: "Overlay / B-Roll" },
  { key: "images", label: "Images" },
  { key: "audio", label: "Audio / Music" },
  { key: "text", label: "Text & Titles" },
  { key: "subtitles", label: "Subtitles" },
];

const RATIO_DIMS = {
  "9:16": [1080, 1920],
  "1:1": [1080, 1080],
  "16:9": [1920, 1080],
  "4:5": [1080, 1350],
};

const FILTER_CSS = {
  none: "",
  warm: "saturate(1.18) brightness(1.03) sepia(0.12)",
  cool: "saturate(1.08) hue-rotate(8deg)",
  bw: "grayscale(1) contrast(1.12)",
  vivid: "saturate(1.35) contrast(1.08)",
};

const state = {
  projectId: null,
  title: "Untitled Project",
  aspectRatio: "9:16",
  width: 1080,
  height: 1920,
  fps: 30,
  pxPerSec: 28,
  playhead: 0,
  playing: false,
  rafId: null,
  lastTick: 0,
  selectedId: null,
  mediaFilter: "all",
  mediaSearch: "",
  folderFilter: "",
  media: [],
  projects: [],
  durations: {},
  mutedTracks: {},
  tracks: {
    main_video: [],
    overlay: [],
    images: [],
    audio: [],
    text: [],
    subtitles: [],
  },
  undoStack: [],
  redoStack: [],
  lastAiPlan: null,
  ffmpegAvailable: true,
  activeRenderJobId: null,
  veoConfig: null,
  veoJobs: [],
};

let veoPollTimer = null;
const overlayPreviewElements = new Map();
const audioPreviewElements = new Map();

function uid() {
  return `c_${Math.random().toString(36).slice(2, 9)}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function snapshot() {
  return JSON.stringify({
    title: state.title,
    aspectRatio: state.aspectRatio,
    width: state.width,
    height: state.height,
    fps: state.fps,
    tracks: state.tracks,
  });
}

function pushHistory(before = snapshot()) {
  state.undoStack.push(before);
  if (state.undoStack.length > 40) state.undoStack.shift();
  state.redoStack = [];
}

function restoreSnapshot(raw) {
  const data = JSON.parse(raw);
  state.title = data.title;
  state.aspectRatio = data.aspectRatio;
  state.width = data.width;
  state.height = data.height;
  state.fps = data.fps;
  state.tracks = data.tracks;
  state.selectedId = null;
  $("project-title").value = state.title;
  $("preview-ratio").value = state.aspectRatio;
  $("studio-stage").dataset.ratio = state.aspectRatio;
  renderAll();
}

function undo() {
  if (!state.undoStack.length) return;
  state.redoStack.push(snapshot());
  restoreSnapshot(state.undoStack.pop());
}

function redo() {
  if (!state.redoStack.length) return;
  state.undoStack.push(snapshot());
  restoreSnapshot(state.redoStack.pop());
}

function findClip(clipId) {
  for (const def of TRACK_DEFS) {
    const idx = state.tracks[def.key].findIndex((c) => c.id === clipId);
    if (idx !== -1) return { track: def.key, index: idx, clip: state.tracks[def.key][idx] };
  }
  return null;
}

function totalDuration() {
  let maxEnd = 0;
  for (const def of TRACK_DEFS) {
    for (const c of state.tracks[def.key]) {
      const dur = Math.max(0.5, (c.end_sec ?? c.duration_sec ?? 5) - (c.start_sec ?? 0)) / (c.speed || 1);
      const start = c.timeline_start ?? 0;
      const end = def.key === "text" || def.key === "subtitles" ? (c.end_sec ?? 3) : start + dur;
      if (end > maxEnd) maxEnd = end;
    }
  }
  return Math.max(5, Number(maxEnd.toFixed(2)));
}

function reflowMainTrack() {
  let cursor = 0;
  state.tracks.main_video.forEach((c) => {
    c.timeline_start = Number(cursor.toFixed(2));
    const dur = Math.max(0.5, (c.end_sec - c.start_sec) / (c.speed || 1));
    cursor += dur;
  });
}

function fmtTime(sec) {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${String(m).padStart(2, "0")}:${s}`;
}

const UPLOAD_LIMITS = {
  video: 500 * 1024 * 1024,
  image: 25 * 1024 * 1024,
  audio: 50 * 1024 * 1024,
};
const UPLOAD_EXTS = {
  ".mp4": "video",
  ".mov": "video",
  ".webm": "video",
  ".mkv": "video",
  ".jpg": "image",
  ".jpeg": "image",
  ".png": "image",
  ".webp": "image",
  ".gif": "image",
  ".mp3": "audio",
  ".wav": "audio",
  ".m4a": "audio",
  ".aac": "audio",
  ".ogg": "audio",
};
let activeUploadXhr = null;

function fmtBytes(bytes) {
  if (bytes >= 1073741824) return `${(bytes / 1073741824).toFixed(2)} GB`;
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${bytes} B`;
}

function validateUploadFile(file) {
  if (!file) return { ok: false, error: "No file selected." };
  const name = file.name || "";
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot).toLowerCase() : "";
  const kind = UPLOAD_EXTS[ext];
  if (!kind) {
    return { ok: false, error: "Unsupported format. Use MP4, MOV, or WebM videos (or JPG, PNG, WebP, GIF, MP3, WAV, M4A, AAC, OGG)." };
  }
  const mime = (file.type || "").toLowerCase();
  if (mime && mime !== "application/octet-stream" && !mime.startsWith(`${kind}/`)) {
    return { ok: false, error: `Unsupported file content type (${mime}) for ${ext.toUpperCase()}.` };
  }
  if (file.size === 0) {
    return { ok: false, error: "The selected file is empty (0 bytes). Choose a valid file." };
  }
  const limit = UPLOAD_LIMITS[kind];
  if (file.size > limit) {
    const mb = Math.round(limit / (1024 * 1024));
    return { ok: false, error: `File is too large (${fmtBytes(file.size)}). ${kind[0].toUpperCase() + kind.slice(1)}s can be up to ${mb} MB.` };
  }
  return { ok: true, kind };
}

function setUploadUi({ name = "", size = "", progress = null, status = "", tone = "" }) {
  const card = $("studio-upload-file");
  const nameEl = $("studio-upload-name");
  const sizeEl = $("studio-upload-size");
  const progEl = $("studio-upload-progress");
  const barEl = $("studio-upload-bar");
  const statusEl = $("studio-upload-status");
  if (!card) return;
  if (!name && !status) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  nameEl.textContent = name;
  sizeEl.textContent = size;
  if (progress === null) {
    progEl.hidden = true;
    barEl.style.width = "0%";
  } else {
    progEl.hidden = false;
    barEl.style.width = `${Math.max(0, Math.min(100, Math.round(progress)))}%`;
  }
  statusEl.textContent = status;
  statusEl.className = `studio-upload-status${tone ? ` is-${tone}` : ""}`;
}

function uploadWithProgress(file, onProgress) {
  return getToken().then((token) => new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    activeUploadXhr = xhr;
    xhr.open("POST", `${API_BASE_URL}/api/media`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress((event.loaded / event.total) * 100);
      }
    };
    xhr.onload = () => {
      activeUploadXhr = null;
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* non-JSON body */ }
      if (xhr.status >= 200 && xhr.status < 300 && body && body.id && body.url) {
        resolve(body);
      } else {
        const msg = body && typeof body.detail === "string"
          ? body.detail
          : `Upload failed (HTTP ${xhr.status || "error"}).`;
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => {
      activeUploadXhr = null;
      reject(new Error("Cannot reach the server. Check your connection and try again."));
    };
    xhr.onabort = () => {
      activeUploadXhr = null;
      reject(new Error("Upload cancelled."));
    };
    const fd = new FormData();
    fd.append("file", file);
    xhr.send(fd);
  }));
}

async function handleSelectedFile(file) {
  if (!file) return;
  if (activeUploadXhr) {
    activeUploadXhr.abort();
    activeUploadXhr = null;
  }
  const check = validateUploadFile(file);
  if (!check.ok) {
    setUploadUi({
      name: file.name || "Selected file",
      size: fmtBytes(file.size || 0),
      progress: null,
      status: check.error,
      tone: "error",
    });
    showToast(check.error, "error");
    return;
  }

  setUploadUi({
    name: file.name,
    size: fmtBytes(file.size),
    progress: 0,
    status: "Uploading... 0%",
    tone: "",
  });

  try {
    const uploaded = await uploadWithProgress(file, (pct) => {
      setUploadUi({
        name: file.name,
        size: fmtBytes(file.size),
        progress: pct,
        status: `Uploading... ${Math.round(pct)}%`,
        tone: "",
      });
    });
    state.media.unshift(uploaded);
    renderMediaList();
    setUploadUi({
      name: uploaded.name,
      size: fmtBytes(uploaded.size_bytes),
      progress: 100,
      status: "Uploaded and ready in preview.",
      tone: "success",
    });
    await addMediaToTimeline(uploaded, uploaded.kind === "video" ? "main_video" : null);
    showToast(`Uploaded ${uploaded.name}`, "success");
  } catch (err) {
    if (err.message === "Upload cancelled.") {
      setUploadUi({});
      return;
    }
    setUploadUi({
      name: file.name,
      size: fmtBytes(file.size),
      progress: null,
      status: err.message || "Upload failed.",
      tone: "error",
    });
    showToast(err.message || "Upload failed.", "error");
  }
}

// ---- Media Browser ----
function renderMediaList() {
  const box = $("studio-media-list");
  const folderSel = $("media-folder-filter");
  const folders = [...new Set(state.media.map((m) => m.folder).filter(Boolean))].sort();
  const prevFolder = folderSel.value;
  folderSel.replaceChildren(el("option", "", "All folders"), ...folders.map((f) => {
    const o = el("option", "", f);
    o.value = f;
    return o;
  }));
  folderSel.firstChild.value = "";
  if (folders.includes(prevFolder)) folderSel.value = prevFolder;

  let items = state.media.slice();
  if (state.mediaFilter === "recent") items = items.slice(0, 12);
  else if (state.mediaFilter !== "all") items = items.filter((m) => m.kind === state.mediaFilter);
  if (state.folderFilter) items = items.filter((m) => m.folder === state.folderFilter);
  if (state.mediaSearch.trim()) {
    const q = state.mediaSearch.trim().toLowerCase();
    items = items.filter((m) => m.name.toLowerCase().includes(q) || (m.tags || "").toLowerCase().includes(q));
  }

  if (!items.length) {
    box.replaceChildren(el("p", "studio-media-meta", "No matching media. Import files or adjust filters."));
    return;
  }

  box.replaceChildren(...items.map((item) => {
    const row = el("div", "studio-media-item");
    let thumb;
    if (item.kind === "image") {
      thumb = el("img", "studio-media-thumb");
      thumb.src = item.url;
      thumb.alt = "";
    } else if (item.kind === "video") {
      thumb = el("video", "studio-media-thumb");
      thumb.src = item.url;
      thumb.muted = true;
      thumb.preload = "metadata";
    } else {
      thumb = el("div", "studio-media-thumb", "AUDIO");
    }

    const info = el("div", "");
    info.style.minWidth = "0";
    info.append(
      el("p", "studio-media-name", item.name),
      el("p", "studio-media-meta", `${item.kind.toUpperCase()} | ${(item.size_bytes / 1048576).toFixed(1)} MB${item.folder ? ` | ${item.folder}` : ""}`),
    );
    const actions = el("div", "studio-topbar__group");
    actions.style.marginTop = "0.25rem";

    const addBtn = el("button", "btn btn-primary studio-btn-xs", "+ Timeline");
    addBtn.type = "button";
    addBtn.addEventListener("click", () => addMediaToTimeline(item));

    const folderBtn = el("button", "btn btn-secondary studio-btn-xs", "Folder");
    folderBtn.type = "button";
    folderBtn.addEventListener("click", async () => {
      const name = window.prompt("Folder name (leave empty to clear):", item.folder || "");
      if (name === null) return;
      try {
        const updated = await api.patch(`/api/media/${item.id}/folder`, { folder: name });
        item.folder = updated.folder;
        renderMediaList();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    actions.append(addBtn, folderBtn);
    info.append(actions);
    row.append(thumb, info);
    return row;
  }));
}

function renderVeoSourceImages() {
  const select = $("veo-source-image");
  if (!select) return;
  const selected = select.value;
  const eligible = state.media.filter((item) => item.kind === "image" && ["image/jpeg", "image/png"].includes(item.mime)
    && Number(item.size_bytes) <= 20 * 1024 * 1024);
  select.replaceChildren(new Option("Text-to-video", ""), ...eligible.map((item) => new Option(item.name, String(item.id))));
  if (eligible.some((item) => String(item.id) === selected)) select.value = selected;
}

function selectedVeoPrice() {
  const config = state.veoConfig;
  const model = $("veo-model")?.value;
  const resolution = $("veo-resolution")?.value;
  return config?.estimated_prices_usd?.[model]?.[resolution];
}

function renderVeoPrice() {
  const label = $("veo-price-estimate");
  const button = $("btn-veo-generate");
  if (!label || !button) return;
  const price = selectedVeoPrice();
  const selectedModel = $("veo-model")?.value;
  const selectedResolution = $("veo-resolution")?.value;
  const resolutionAllowed = state.veoConfig?.models?.some((model) => model.id === selectedModel && model.resolutions.includes(selectedResolution));
  const enabled = Boolean(state.veoConfig?.available && resolutionAllowed && Number.isFinite(price));
  label.textContent = enabled
    ? `Estimated provider list price: US$${price.toFixed(2)} for one ${selectedResolution} video. This is a paid request; project billing may differ. Duration does not change this estimate.`
    : (state.veoConfig?.available
      ? "Choose a supported model and resolution."
      : state.veoConfig?.credentials_configured && !state.veoConfig?.worker_enabled
        ? "Veo generation is unavailable because the backend background worker is disabled."
        : "Google Cloud service-account credentials are missing or invalid. Ask an administrator to configure Veo." );
  button.disabled = !enabled;
}

function updateVeoDurationChoices() {
  const duration = $("veo-duration");
  const imageMode = Boolean($("veo-source-image")?.value);
  if (!duration) return;
  [...duration.options].forEach((option) => { option.disabled = imageMode && option.value !== "8"; });
  if (imageMode) duration.value = "8";
}

function renderVeoJobs() {
  const box = $("veo-generation-jobs");
  if (!box) return;
  if (!state.veoJobs.length) {
    box.replaceChildren(el("p", "studio-media-meta", "No Veo generations yet."));
    return;
  }
  box.replaceChildren(...state.veoJobs.map((job) => {
    const card = el("article", "studio-field");
    card.style.padding = "0.55rem";
    card.style.marginBottom = "0.5rem";
    card.append(el("p", "studio-media-name", `Generation #${job.id} · ${job.status.replaceAll("_", " ")}`));
    card.append(el("p", "studio-media-meta", `${job.model.replace("veo-3.1-", "").replace("-generate-001", "")} · ${job.resolution} · ${job.aspect_ratio} · ${job.duration_seconds}s · estimate US$${Number(job.estimated_cost_usd).toFixed(2)}`));
    if (job.status === "queued" || job.status === "submitting" || job.status === "running" || job.status === "polling") {
      card.append(el("p", "studio-media-meta", job.status === "queued" ? "Waiting for the background worker." : "Waiting for Google Veo to finish. Provider does not report percent progress."));
    }
    if (job.error_message) card.append(el("p", "studio-media-meta", job.error_message));
    if (job.output_url && job.status === "succeeded") {
      const preview = el("video", "");
      preview.controls = true;
      preview.preload = "metadata";
      preview.src = job.output_url;
      preview.style.width = "100%";
      preview.style.maxHeight = "240px";
      const download = el("a", "btn btn-secondary studio-btn-xs", "Download MP4");
      download.href = job.output_url;
      download.download = `creatoros-veo-${job.id}.mp4`;
      download.style.display = "inline-flex";
      download.style.marginTop = "0.4rem";
      card.append(preview, download);
      const importButton = el("button", "btn btn-primary studio-btn-xs", "Add to timeline");
      importButton.type = "button";
      importButton.style.marginLeft = "0.4rem";
      importButton.addEventListener("click", async () => {
        try {
          const media = state.media.find((item) => item.id === job.output_media_id);
          if (!media) throw new Error("Generated media is not available in your library yet.");
          await addMediaToTimeline(media, "main_video");
          showToast("Generated video added to the timeline.", "success");
        } catch (error) { showToast(error.message, "error"); }
      });
      card.append(importButton);
    }
    if (job.cancellable) {
      const cancel = el("button", "btn btn-secondary studio-btn-xs", "Cancel queued request");
      cancel.type = "button";
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try {
          await api.post(`/api/video/generations/${job.id}/cancel`, {});
          await refreshVeoJobs();
        } catch (error) { cancel.disabled = false; showToast(error.message, "error"); }
      });
      card.append(cancel);
    }
    return card;
  }));
}

async function refreshVeoJobs() {
  state.veoJobs = await api.get("/api/video/generations");
  const successfulMissing = state.veoJobs.some((job) => job.status === "succeeded" && job.output_media_id
    && !state.media.some((item) => item.id === job.output_media_id));
  if (successfulMissing) {
    state.media = await api.get("/api/media");
    renderMediaList();
    renderVeoSourceImages();
  }
  renderVeoJobs();
  const active = state.veoJobs.some((job) => ["queued", "submitting", "running", "polling"].includes(job.status));
  if (active && veoPollTimer === null) {
    veoPollTimer = window.setInterval(() => refreshVeoJobs().catch((error) => {
      const status = $("veo-config-status");
      if (status) status.textContent = error.message || "Veo job updates are temporarily unavailable.";
    }), 4000);
  } else if (!active && veoPollTimer !== null) {
    window.clearInterval(veoPollTimer);
    veoPollTimer = null;
  }
}

async function loadVeoWorkspace() {
  try {
    state.veoConfig = await api.get("/api/video/generation/config");
    const status = $("veo-config-status");
    if (status) {
      if (!state.veoConfig.credentials_configured) {
        status.textContent = "Google Cloud project or service-account credentials are missing or invalid. Ask an administrator to configure Veo on the backend.";
      } else if (!state.veoConfig.worker_enabled) {
        status.textContent = "Veo credentials are present, but the backend background worker is disabled. Set SCHEDULER_ENABLED=true before generating.";
      } else {
        status.textContent = `Veo text-to-video and owned JPEG/PNG image-to-video are available. Each paid request requires approval. ${state.veoConfig.provider_notice || "Billing and quota are not verified here; confirm Google Cloud access before generating."} ${state.veoConfig.storage_notice || "The API and worker must share durable MEDIA_DIR storage."}`;
      }
    }
    renderVeoSourceImages();
    renderVeoPrice();
    await refreshVeoJobs();
  } catch (error) {
    const status = $("veo-config-status");
    if (status) status.textContent = error.message || "Veo status is unavailable.";
    renderVeoPrice();
  }
}

async function ensureDuration(item) {
  if (state.durations[item.id]) return state.durations[item.id];
  if (item.kind === "image") {
    state.durations[item.id] = 5;
    return 5;
  }
  try {
    const info = await api.get(`/api/media/${item.id}/probe`);
    const dur = Math.max(1, Number(info.duration_sec || 10));
    state.durations[item.id] = dur;
    return dur;
  } catch {
    return 10;
  }
}

async function addMediaToTimeline(item, targetTrack = null) {
  pushHistory();
  const dur = await ensureDuration(item);
  const track = targetTrack || (item.kind === "audio" ? "audio" : (item.kind === "image" && state.tracks.main_video.length > 0 ? "images" : "main_video"));

  if (track === "main_video") {
    state.tracks.main_video.push({
      id: uid(),
      media_id: item.id,
      name: item.name,
      kind: item.kind,
      url: item.url,
      start_sec: 0,
      end_sec: Math.min(dur, 30),
      max_dur: dur,
      speed: 1.0,
      volume: 1.0,
      mute: false,
      rotate: 0,
      filter_preset: "none",
      transition: "none",
      timeline_start: 0,
    });
    reflowMainTrack();
  } else if (track === "overlay" || track === "images") {
    state.tracks[track].push({
      id: uid(),
      media_id: item.id,
      name: item.name,
      kind: item.kind,
      url: item.url,
      timeline_start: Number(state.playhead.toFixed(2)),
      start_sec: 0,
      end_sec: Math.min(dur, 5),
      duration_sec: Math.min(dur, 5),
      scale: 0.4,
      opacity: 1.0,
      x_pct: 0.55,
      y_pct: 0.1,
    });
  } else if (track === "audio") {
    state.tracks.audio.push({
      id: uid(),
      media_id: item.id,
      name: item.name,
      kind: "audio",
      url: item.url,
      timeline_start: Number(state.playhead.toFixed(2)),
      start_sec: 0,
      end_sec: Math.min(dur, 30),
      duration_sec: Math.min(dur, 30),
      volume: 0.45,
      fade_in: 0.5,
      fade_out: 1.0,
      mute: false,
    });
  }
  renderAll();
}

// ---- Timeline Rendering & Dragging ----
function renderTimeline() {
  const dur = totalDuration();
  const totalWidth = Math.max(760, Math.ceil((dur + 4) * state.pxPerSec));

  const ruler = $("timeline-ruler");
  ruler.style.width = `${totalWidth}px`;
  const ticks = [];
  const step = state.pxPerSec >= 24 ? 2 : 5;
  for (let t = 0; t <= dur + 2; t += step) {
    const tick = el("span", "studio-ruler__tick", `${t}s`);
    tick.style.left = `${t * state.pxPerSec}px`;
    ticks.push(tick);
  }
  ruler.replaceChildren(...ticks);

  const tracksBox = $("timeline-tracks");
  const playheadEl = $("timeline-playhead");
  const rows = TRACK_DEFS.map((def) => {
    const row = el("div", "studio-track");
    const head = el("div", "studio-track__head");
    const muteBtn = el("button", "btn btn-secondary studio-btn-xs", state.mutedTracks[def.key] ? "Muted" : "On");
    muteBtn.type = "button";
    muteBtn.addEventListener("click", () => {
      state.mutedTracks[def.key] = !state.mutedTracks[def.key];
      renderTimeline();
      syncPreview();
    });
    head.append(el("span", "", def.label), muteBtn);

    const lane = el("div", "studio-track__lane");
    lane.style.width = `${totalWidth}px`;
    lane.addEventListener("click", (e) => {
      if (e.target !== lane) return;
      const rect = lane.getBoundingClientRect();
      state.playhead = Math.max(0, Number(((e.clientX - rect.left) / state.pxPerSec).toFixed(2)));
      syncPreview();
      updatePlayhead();
    });

    state.tracks[def.key].forEach((clip) => {
      const start = def.key === "text" || def.key === "subtitles" ? clip.start_sec : (clip.timeline_start || 0);
      const len = def.key === "text" || def.key === "subtitles"
        ? Math.max(0.5, clip.end_sec - clip.start_sec)
        : Math.max(0.5, ((clip.end_sec ?? clip.duration_sec ?? 5) - (clip.start_sec ?? 0)) / (clip.speed || 1));

      const block = el("div", `studio-clip studio-clip--${def.key}${state.selectedId === clip.id ? " is-selected" : ""}`, clip.name || clip.text || "Clip");
      block.style.left = `${start * state.pxPerSec}px`;
      block.style.width = `${Math.max(24, len * state.pxPerSec)}px`;

      if (def.key === "audio") {
        const wave = el("div", "studio-clip__wave");
        wave.style.backgroundImage = "repeating-linear-gradient(90deg, #fff 0 2px, transparent 2px 6px)";
        block.append(wave);
      }

      block.addEventListener("mousedown", (ev) => {
        ev.stopPropagation();
        if (ev.button !== 0) return;
        const before = snapshot();
        state.selectedId = clip.id;
        renderProperties();
        tracksBox.querySelectorAll(".studio-clip").forEach((node) => node.classList.toggle("is-selected", node === block));
        const startX = ev.clientX;
        const origStart = start;
        let moved = false;
        let currentX = startX;
        const onMove = (m) => {
          currentX = m.clientX;
          const dx = m.clientX - startX;
          if (Math.abs(dx) > 3) moved = true;
          const next = Math.max(0, Number((Math.round((origStart + dx / state.pxPerSec) * 10) / 10).toFixed(2)));
          if (def.key === "text" || def.key === "subtitles") {
            const span = clip.end_sec - clip.start_sec;
            clip.start_sec = next;
            clip.end_sec = Number((next + span).toFixed(2));
          } else {
            clip.timeline_start = next;
          }
          block.style.left = `${next * state.pxPerSec}px`;
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          if (moved) {
            if (def.key === "main_video") {
              const target = Math.max(0, origStart + (currentX - startX) / state.pxPerSec);
              state.tracks.main_video = reorderMainClips(state.tracks.main_video, clip.id, target);
            }
            pushHistory(before);
            renderAll();
          }
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      lane.append(block);
    });

    row.append(head, lane);
    return row;
  });

  tracksBox.replaceChildren(playheadEl, ...rows);
  updatePlayhead();
}

function updatePlayhead() {
  const dur = totalDuration();
  $("timeline-scrubber").max = String(dur);
  $("timeline-scrubber").value = String(Math.min(dur, state.playhead));
  $("timecode-display").textContent = `${fmtTime(state.playhead)} / ${fmtTime(dur)}`;
  const leftPx = state.playhead * state.pxPerSec;
  $("timeline-playhead").style.left = `calc(9.5rem + ${leftPx}px)`;
}

// ---- Real-Time Preview Sync ----
function syncPreview() {
  const t = state.playhead;
  const vEl = $("preview-video");
  const iEl = $("preview-image");
  const overlaysEl = $("preview-overlays");
  const txtEl = $("preview-text");
  const subEl = $("preview-subtitle");
  const emptyEl = $("preview-empty");

  const mainClip = state.tracks.main_video.find((c) => {
    const len = (c.end_sec - c.start_sec) / (c.speed || 1);
    return t >= c.timeline_start && t <= c.timeline_start + len;
  });

  if (!mainClip) {
    vEl.hidden = true;
    iEl.hidden = true;
    vEl.pause();
    emptyEl.hidden = false;
  } else {
    emptyEl.hidden = true;
    const filterCss = `${FILTER_CSS[mainClip.filter_preset] || ""}`;
    const rotCss = mainClip.rotate ? `rotate(${mainClip.rotate}deg)` : "";
    if (mainClip.kind === "image") {
      vEl.hidden = true;
      vEl.pause();
      iEl.hidden = false;
      if (iEl.dataset.src !== mainClip.url) {
        iEl.src = mainClip.url;
        iEl.dataset.src = mainClip.url;
      }
      iEl.style.filter = filterCss;
      iEl.style.transform = rotCss;
    } else {
      iEl.hidden = true;
      vEl.hidden = false;
      if (vEl.dataset.src !== mainClip.url) {
        vEl.src = mainClip.url;
        vEl.dataset.src = mainClip.url;
      }
      vEl.style.filter = filterCss;
      vEl.style.transform = rotCss;
      vEl.muted = Boolean(mainClip.mute || state.mutedTracks.main_video);
      vEl.volume = Math.min(1, mainClip.volume ?? 1);
      vEl.playbackRate = mainClip.speed || 1;
      const targetLocal = mainClip.start_sec + (t - mainClip.timeline_start) * (mainClip.speed || 1);
      if (Math.abs((vEl.currentTime || 0) - targetLocal) > 0.35) {
        vEl.currentTime = targetLocal;
      }
      if (state.playing && vEl.paused) vEl.play().catch(() => {});
      if (!state.playing && !vEl.paused) vEl.pause();
    }
  }

  const visibleOverlayIds = new Set();
  const overlayClipIds = new Set([...state.tracks.overlay, ...state.tracks.images].map((clip) => clip.id));
  [
    ...state.tracks.overlay.map((clip) => ({ clip, track: "overlay" })),
    ...state.tracks.images.map((clip) => ({ clip, track: "images" })),
  ].forEach(({ clip, track }) => {
    const active = !state.mutedTracks[track] && t >= clip.timeline_start && t <= clip.timeline_start + (clip.duration_sec || 5);
    let node = overlayPreviewElements.get(clip.id);
    if (!active) {
      if (node) { node.hidden = true; if (node instanceof HTMLVideoElement) node.pause(); }
      return;
    }
    visibleOverlayIds.add(clip.id);
    if (!node || (clip.kind === "video") !== (node instanceof HTMLVideoElement)) {
      node?.remove();
      node = document.createElement(clip.kind === "video" ? "video" : "img");
      node.className = "studio-stage__overlay-asset";
      if (node instanceof HTMLVideoElement) { node.muted = true; node.playsInline = true; }
      else node.alt = "";
      overlayPreviewElements.set(clip.id, node);
      overlaysEl.append(node);
    }
    node.hidden = false;
    if (node.dataset.src !== clip.url) { node.src = clip.url; node.dataset.src = clip.url; }
    node.style.width = `${Math.round((clip.scale || 0.4) * 100)}%`;
    node.style.left = `${Math.round((clip.x_pct ?? 0.55) * 100)}%`;
    node.style.top = `${Math.round((clip.y_pct ?? 0.1) * 100)}%`;
    node.style.opacity = String(clip.opacity ?? 1);
    if (node instanceof HTMLVideoElement) {
      const localTime = (clip.start_sec || 0) + t - clip.timeline_start;
      if (Math.abs((node.currentTime || 0) - localTime) > 0.4) node.currentTime = localTime;
      if (state.playing && node.paused) node.play().catch(() => {});
      if (!state.playing && !node.paused) node.pause();
    }
  });
  overlayPreviewElements.forEach((node, id) => {
    if (!overlayClipIds.has(id)) {
      node.pause?.();
      node.remove();
      overlayPreviewElements.delete(id);
      return;
    }
    if (visibleOverlayIds.has(id)) return;
    node.hidden = true;
    if (node instanceof HTMLVideoElement) node.pause();
  });

  const activeText = !state.mutedTracks.text && state.tracks.text.find((tx) => t >= tx.start_sec && t <= tx.end_sec);
  if (activeText) {
    txtEl.hidden = false;
    txtEl.textContent = activeText.text;
    txtEl.style.color = activeText.color || "#FFFFFF";
    txtEl.style.fontSize = `${Math.max(14, Math.round((activeText.font_size || 42) * 0.45))}px`;
    txtEl.style.top = activeText.position === "top" ? "10%" : (activeText.position === "center" ? "44%" : "72%");
  } else {
    txtEl.hidden = true;
  }

  const activeSub = !state.mutedTracks.subtitles && state.tracks.subtitles.find((sb) => t >= sb.start_sec && t <= sb.end_sec);
  if (activeSub) {
    subEl.hidden = false;
    subEl.textContent = activeSub.text;
  } else {
    subEl.hidden = true;
  }

  const activeAudioIds = new Set();
  state.tracks.audio.forEach((audioClip) => {
    const elapsed = t - audioClip.timeline_start;
    const active = !state.mutedTracks.audio && !audioClip.mute && elapsed >= 0 && elapsed <= (audioClip.duration_sec || 10);
    let audio = audioPreviewElements.get(audioClip.id);
    if (!audio) {
      audio = document.createElement("audio");
      audio.preload = "metadata";
      audioPreviewElements.set(audioClip.id, audio);
      $("preview-audios").append(audio);
    }
    if (!active) { audio.pause(); return; }
    activeAudioIds.add(audioClip.id);
    if (audio.dataset.src !== audioClip.url) { audio.src = audioClip.url; audio.dataset.src = audioClip.url; }
    const fadeIn = Math.max(0, Number(audioClip.fade_in || 0));
    const fadeOut = Math.max(0, Number(audioClip.fade_out || 0));
    const remaining = (audioClip.duration_sec || 10) - elapsed;
    const fadeInGain = fadeIn ? Math.min(1, elapsed / fadeIn) : 1;
    const fadeOutGain = fadeOut ? Math.min(1, remaining / fadeOut) : 1;
    audio.volume = Math.min(1, (audioClip.volume ?? 0.45) * fadeInGain * fadeOutGain);
    const targetTime = (audioClip.start_sec || 0) + elapsed;
    if (Math.abs((audio.currentTime || 0) - targetTime) > 0.4) audio.currentTime = targetTime;
    if (state.playing && audio.paused) audio.play().catch(() => {});
    if (!state.playing && !audio.paused) audio.pause();
  });
  const audioClipIds = new Set(state.tracks.audio.map((clip) => clip.id));
  audioPreviewElements.forEach((audio, id) => {
    if (!audioClipIds.has(id)) {
      audio.pause();
      audio.remove();
      audioPreviewElements.delete(id);
    } else if (!activeAudioIds.has(id)) audio.pause();
  });
}

function togglePlay() {
  state.playing = !state.playing;
  $("btn-play-pause").textContent = state.playing ? "Pause" : "Play";
  if (state.playing) {
    state.lastTick = performance.now();
    const step = (now) => {
      if (!state.playing) return;
      const dt = (now - state.lastTick) / 1000;
      state.lastTick = now;
      state.playhead += dt;
      if (state.playhead >= totalDuration()) {
        state.playhead = 0;
        state.playing = false;
        $("btn-play-pause").textContent = "Play";
        syncPreview();
        updatePlayhead();
        return;
      }
      updatePlayhead();
      syncPreview();
      state.rafId = requestAnimationFrame(step);
    };
    state.rafId = requestAnimationFrame(step);
  } else {
    if (state.rafId) cancelAnimationFrame(state.rafId);
    syncPreview();
  }
}

// ---- Properties Inspector ----
function fieldInput(label, type, value, onChange, attrs = {}) {
  const wrap = el("label", "studio-field", label);
  const input = document.createElement(type === "select" ? "select" : "input");
  if (type !== "select") input.type = type;
  if (type === "select" && attrs.options) {
    attrs.options.forEach(([v, txt]) => {
      const o = el("option", "", txt);
      o.value = v;
      input.append(o);
    });
  }
  Object.entries(attrs).forEach(([k, v]) => {
    if (k !== "options") input.setAttribute(k, String(v));
  });
  if (type === "checkbox") input.checked = Boolean(value);
  else input.value = String(value ?? "");
  input.addEventListener("change", () => onChange(type === "checkbox" ? input.checked : input.value));
  wrap.append(input);
  return wrap;
}

function renderProperties() {
  const pane = $("right-props-pane");
  if (!state.selectedId) {
    pane.replaceChildren(el("p", "studio-media-meta", "Select any clip on the timeline to edit its properties."));
    return;
  }
  const found = findClip(state.selectedId);
  if (!found) {
    pane.replaceChildren(el("p", "studio-media-meta", "Select any clip on the timeline to edit its properties."));
    return;
  }
  const { track, clip } = found;
  const form = el("div", "studio-form-grid");
  form.append(el("p", "studio-media-name", `${track.replace("_", " ").toUpperCase()}: ${clip.name || clip.text || "Clip"}`));

  if (track === "main_video") {
    form.append(
      fieldInput("Trim start (sec)", "number", clip.start_sec, (v) => { pushHistory(); clip.start_sec = Math.max(0, Number(v)); reflowMainTrack(); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("Trim end (sec)", "number", clip.end_sec, (v) => { pushHistory(); clip.end_sec = Math.max(clip.start_sec + 0.5, Number(v)); reflowMainTrack(); renderAll(); }, { min: 0.5, step: 0.2 }),
      fieldInput("Speed", "select", clip.speed || 1, (v) => { pushHistory(); clip.speed = Number(v); reflowMainTrack(); renderAll(); }, { options: [["0.5", "0.5x"], ["0.75", "0.75x"], ["1", "1.0x (Normal)"], ["1.25", "1.25x"], ["1.5", "1.5x"], ["2", "2.0x"]] }),
      fieldInput("Volume", "range", clip.volume ?? 1, (v) => { pushHistory(); clip.volume = Number(v); syncPreview(); }, { min: 0, max: 2, step: 0.05 }),
      fieldInput("Mute clip audio", "checkbox", clip.mute, (v) => { pushHistory(); clip.mute = v; syncPreview(); }),
      fieldInput("Rotate", "select", clip.rotate || 0, (v) => { pushHistory(); clip.rotate = Number(v); syncPreview(); }, { options: [["0", "0°"], ["90", "90°"], ["180", "180°"], ["270", "270°"]] }),
      fieldInput("Visual filter", "select", clip.filter_preset || "none", (v) => { pushHistory(); clip.filter_preset = v; syncPreview(); }, { options: [["none", "None"], ["warm", "Warm"], ["cool", "Cool"], ["bw", "Black & White"], ["vivid", "Vivid"]] }),
      fieldInput("Transition", "select", clip.transition || "none", (v) => { pushHistory(); clip.transition = v; }, { options: [["none", "Cut"], ["fade", "Fade in"]] }),
    );
  } else if (track === "overlay" || track === "images") {
    form.append(
      fieldInput("Timeline start (sec)", "number", clip.timeline_start, (v) => { pushHistory(); clip.timeline_start = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("Source start (sec)", "number", clip.start_sec ?? 0, (v) => { pushHistory(); clip.start_sec = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("Duration (sec)", "number", clip.duration_sec, (v) => { pushHistory(); clip.duration_sec = Math.max(0.5, Number(v)); renderAll(); }, { min: 0.5, step: 0.2 }),
      fieldInput("Scale", "range", clip.scale ?? 0.4, (v) => { pushHistory(); clip.scale = Number(v); syncPreview(); }, { min: 0.15, max: 1, step: 0.05 }),
      fieldInput("Opacity", "range", clip.opacity ?? 1, (v) => { pushHistory(); clip.opacity = Number(v); syncPreview(); }, { min: 0.1, max: 1, step: 0.05 }),
      fieldInput("Horizontal X (0-1)", "range", clip.x_pct ?? 0.55, (v) => { pushHistory(); clip.x_pct = Number(v); syncPreview(); }, { min: 0, max: 0.9, step: 0.02 }),
      fieldInput("Vertical Y (0-1)", "range", clip.y_pct ?? 0.1, (v) => { pushHistory(); clip.y_pct = Number(v); syncPreview(); }, { min: 0, max: 0.9, step: 0.02 }),
    );
  } else if (track === "audio") {
    form.append(
      fieldInput("Timeline start (sec)", "number", clip.timeline_start, (v) => { pushHistory(); clip.timeline_start = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("Source start (sec)", "number", clip.start_sec ?? 0, (v) => { pushHistory(); clip.start_sec = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("Duration (sec)", "number", clip.duration_sec, (v) => { pushHistory(); clip.duration_sec = Math.max(0.5, Number(v)); renderAll(); }, { min: 0.5, step: 0.5 }),
      fieldInput("Volume", "range", clip.volume ?? 0.45, (v) => { pushHistory(); clip.volume = Number(v); syncPreview(); }, { min: 0, max: 1.5, step: 0.05 }),
      fieldInput("Fade in (sec)", "number", clip.fade_in ?? 0.5, (v) => { pushHistory(); clip.fade_in = Math.max(0, Number(v)); syncPreview(); }, { min: 0, max: 10, step: 0.2 }),
      fieldInput("Fade out (sec)", "number", clip.fade_out ?? 1, (v) => { pushHistory(); clip.fade_out = Math.max(0, Number(v)); syncPreview(); }, { min: 0, max: 10, step: 0.2 }),
      fieldInput("Mute audio", "checkbox", clip.mute, (v) => { pushHistory(); clip.mute = v; syncPreview(); }),
    );
  } else if (track === "text") {
    form.append(
      fieldInput("Text content", "text", clip.text, (v) => { pushHistory(); clip.text = v; renderAll(); }),
      fieldInput("Start (sec)", "number", clip.start_sec, (v) => { pushHistory(); clip.start_sec = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("End (sec)", "number", clip.end_sec, (v) => { pushHistory(); clip.end_sec = Math.max(clip.start_sec + 0.4, Number(v)); renderAll(); }, { min: 0.5, step: 0.2 }),
      fieldInput("Font size", "number", clip.font_size || 42, (v) => { pushHistory(); clip.font_size = Number(v); syncPreview(); }, { min: 18, max: 96 }),
      fieldInput("Color", "color", clip.color || "#FFFFFF", (v) => { pushHistory(); clip.color = v; syncPreview(); }),
      fieldInput("Position", "select", clip.position || "top", (v) => { pushHistory(); clip.position = v; syncPreview(); }, { options: [["top", "Top"], ["center", "Center"], ["bottom", "Bottom"]] }),
    );
  } else if (track === "subtitles") {
    form.append(
      fieldInput("Subtitle text", "text", clip.text, (v) => { pushHistory(); clip.text = v; renderAll(); }),
      fieldInput("Start (sec)", "number", clip.start_sec, (v) => { pushHistory(); clip.start_sec = Math.max(0, Number(v)); renderAll(); }, { min: 0, step: 0.2 }),
      fieldInput("End (sec)", "number", clip.end_sec, (v) => { pushHistory(); clip.end_sec = Math.max(clip.start_sec + 0.4, Number(v)); renderAll(); }, { min: 0.5, step: 0.2 }),
    );
  }

  pane.replaceChildren(form);
}

// ---- AI Assistant Plan ----
function applyAiPlan(plan) {
  if (state.tracks.main_video.length || state.tracks.overlay.length || state.tracks.images.length || state.tracks.audio.length || state.tracks.text.length || state.tracks.subtitles.length) {
    if (!window.confirm("Applying this AI plan replaces the current timeline. Save the project first if you want to keep this edit. Continue?")) return;
  }
  pushHistory();
  const byId = Object.fromEntries(state.media.map((m) => [m.id, m]));
  state.title = plan.title || state.title;
  state.aspectRatio = plan.aspect_ratio || state.aspectRatio;
  if (RATIO_DIMS[state.aspectRatio]) {
    [state.width, state.height] = RATIO_DIMS[state.aspectRatio];
  }
  $("project-title").value = state.title;
  $("preview-ratio").value = state.aspectRatio;
  $("studio-stage").dataset.ratio = state.aspectRatio;

  state.tracks = { main_video: [], overlay: [], images: [], audio: [], text: [], subtitles: [] };

  (plan.clips || []).forEach((c) => {
    const m = byId[c.media_id];
    if (!m) return;
    if (c.track === "overlay" || (c.track === "images" && state.tracks.main_video.length > 0)) {
      state.tracks[c.track].push({
        id: uid(),
        media_id: m.id,
        name: m.name,
        kind: m.kind,
        url: m.url,
        timeline_start: 0,
        start_sec: c.start_sec || 0,
        end_sec: c.end_sec || 5,
        duration_sec: Math.max(1, (c.end_sec || 5) - (c.start_sec || 0)),
        scale: 0.4,
        opacity: 1,
        x_pct: 0.55,
        y_pct: 0.1,
      });
    } else {
      state.tracks.main_video.push({
        id: uid(),
        media_id: m.id,
        name: m.name,
        kind: m.kind,
        url: m.url,
        start_sec: c.start_sec || 0,
        end_sec: c.end_sec || 5,
        speed: c.speed || 1,
        volume: c.volume ?? 1,
        mute: false,
        rotate: 0,
        filter_preset: "none",
        transition: c.transition || "none",
        timeline_start: 0,
      });
    }
  });
  reflowMainTrack();

  (plan.audio_tracks || []).forEach((a) => {
    const m = byId[a.media_id];
    if (!m) return;
    state.tracks.audio.push({
      id: uid(),
      media_id: m.id,
      name: m.name,
      kind: "audio",
      url: m.url,
      timeline_start: 0,
      start_sec: 0,
      end_sec: plan.target_duration_sec || 30,
      duration_sec: plan.target_duration_sec || 30,
      volume: a.volume ?? 0.35,
      fade_in: a.fade_in ?? 0.5,
      fade_out: a.fade_out ?? 1,
      mute: false,
    });
  });

  (plan.text_overlays || []).forEach((t) => {
    state.tracks.text.push({ id: uid(), ...t });
  });
  (plan.subtitles || []).forEach((s) => {
    state.tracks.subtitles.push({ id: uid(), ...s });
  });

  state.playhead = 0;
  renderAll();
  showToast("AI timeline applied. You can now edit any clip manually or export.", "success");
}

function renderAll() {
  renderTimeline();
  renderProperties();
  syncPreview();
}

// ---- Projects & Jobs ----
function renderProjectSelect() {
  const sel = $("project-select");
  const opts = [el("option", "", "New unsaved project")];
  opts[0].value = "";
  state.projects.forEach((p) => {
    const o = el("option", "", `${p.title} (${p.aspect_ratio})`);
    o.value = String(p.id);
    opts.push(o);
  });
  sel.replaceChildren(...opts);
  sel.value = state.projectId ? String(state.projectId) : "";
}

function renderJobs(jobs) {
  const list = $("ve-jobs");
  if (!jobs.length) {
    list.replaceChildren(el("li", "row__meta", "No exports yet."));
    return;
  }
  list.replaceChildren(...jobs.map((job) => {
    const li = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${job.output_name} (${job.aspect_ratio})`),
      el("p", "row__meta", job.status === "retry_wait"
        ? `Retry scheduled (attempt ${job.attempts}/${job.max_retries + 1}). ${job.error_message || ""}`
        : `Status: ${job.status}${job.error_message ? ` | ${job.error_message}` : ""}`),
    );
    if (["queued", "processing", "retry_wait", "cancelling"].includes(job.status)) {
      const cancel = el("button", "btn btn-secondary studio-btn-xs", job.status === "cancelling" ? "Cancelling…" : "Cancel render");
      cancel.type = "button";
      cancel.disabled = job.status === "cancelling";
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try {
          await api.post(`/api/video/jobs/${job.id}/cancel`, {});
          renderJobs(await api.get("/api/video/jobs"));
        } catch (err) {
          showToast(err.message, "error");
          cancel.disabled = false;
        }
      });
      main.append(cancel);
    }
    if (["queued", "processing", "retry_wait"].includes(job.status)) {
      const progress = el("progress", "studio-render-progress");
      progress.max = 100;
      if (job.progress_percent === null || job.progress_percent === undefined) progress.removeAttribute("value");
      else progress.value = job.progress_percent;
      progress.setAttribute("aria-label", job.progress_percent == null ? "Render progress unavailable" : `Render progress ${job.progress_percent}%`);
      main.append(progress);
      if (job.progress_percent != null) main.append(el("span", "row__meta", `${job.progress_percent}%`));
    }
    if (job.status === "succeeded" && job.output_url) {
      const video = el("video", "media-card__preview");
      video.controls = true;
      video.preload = "metadata";
      video.src = job.output_url;
      video.style.maxWidth = "20rem";
      video.style.marginTop = "0.4rem";
      const dl = el("a", "btn btn-secondary studio-btn-xs", "Download");
      dl.href = job.output_url;
      dl.download = job.output_name;
      dl.style.marginTop = "0.4rem";
      main.append(video, dl);
    }
    li.append(main);
    return li;
  }));
}

async function pollJob(jobId) {
  const statusEl = $("exp-status");
  const cancelButton = $("btn-cancel-render");
  state.activeRenderJobId = jobId;
  cancelButton.hidden = false;
  cancelButton.disabled = false;
  cancelButton.textContent = "Cancel Render";
  for (let i = 0; i < 240; i += 1) {
    await new Promise((r) => setTimeout(r, 2500));
    const job = await api.get(`/api/video/jobs/${jobId}`);
    const attempt = `Attempt ${job.attempts}/${job.max_retries + 1}`;
    statusEl.textContent = job.status === "retry_wait"
      ? `Render #${job.id}: retry scheduled. ${attempt}. ${job.error_message || ""}`
      : `Render #${job.id}: ${job.status}${job.progress_percent == null ? "" : ` — ${job.progress_percent}%`}${job.render_duration_sec ? ` of ${job.render_duration_sec.toFixed(1)}s` : " (duration unknown)"}. ${attempt}`;
    cancelButton.hidden = !job.cancellable;
    cancelButton.disabled = job.status === "cancelling";
    cancelButton.textContent = job.status === "cancelling" ? "Cancelling…" : "Cancel Render";
    if (["succeeded", "failed", "cancelled"].includes(job.status)) {
      state.activeRenderJobId = null;
      renderJobs(await api.get("/api/video/jobs"));
      cancelButton.hidden = true;
      if (job.status === "succeeded") {
        statusEl.textContent = "Render complete! Saved to Media Library.";
        showToast("Video exported and saved to Media Library.", "success");
        state.media = await api.get("/api/media");
        renderMediaList();
      } else {
        statusEl.textContent = job.status === "cancelled" ? "Render cancelled." : (job.error_message || "Render failed.");
        showToast(statusEl.textContent, job.status === "cancelled" ? "info" : "error");
      }
      return;
    }
  }
  state.activeRenderJobId = null;
  cancelButton.hidden = true;
  statusEl.textContent = "Render is still running. You can monitor it in Recent Studio Exports.";
}

export async function initVideoEditor() {
  try {
    const [status, media, projects, jobs] = await Promise.all([
      api.get("/api/video/status"),
      api.get("/api/media"),
      api.get("/api/video/projects"),
      api.get("/api/video/jobs"),
    ]);
    state.ffmpegAvailable = status.ffmpeg_available;
    if (!status.ffmpeg_available) {
      $("ffmpeg-warning").hidden = false;
      $("btn-start-export").disabled = true;
    }
    state.media = media;
    state.projects = projects;
    renderMediaList();
    renderProjectSelect();
    renderJobs(jobs);
    renderAll();
  } catch (err) {
    showToast(err.message, "error");
  }

  void loadVeoWorkspace();
  $("veo-model")?.addEventListener("change", renderVeoPrice);
  $("veo-resolution")?.addEventListener("change", renderVeoPrice);
  $("veo-source-image")?.addEventListener("change", updateVeoDurationChoices);
  $("btn-veo-generate")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const prompt = $("veo-prompt").value.trim();
    const model = $("veo-model").value;
    const resolution = $("veo-resolution").value;
    const aspectRatio = $("veo-aspect-ratio").value;
    const duration = Number($("veo-duration").value);
    const price = selectedVeoPrice();
    const imageId = $("veo-source-image").value;
    if (!prompt) {
      showToast("Describe the video before generating.", "error");
      return;
    }
    if (!Number.isFinite(price) || !state.veoConfig?.available) {
      showToast("Google Veo generation is not available right now.", "error");
      return;
    }
    const inputMode = imageId ? "image-to-video" : "text-to-video";
    const approved = window.confirm(
      `Confirm one paid Google Veo 3.1 ${inputMode} generation?\n\n` +
      `${model}\n${resolution} · ${aspectRatio} · ${duration} seconds\n` +
      `Estimated provider list price: US$${price.toFixed(2)} for one video.\n\n` +
      "Actual project billing and access may differ. No automatic generation retry will be made."
    );
    if (!approved) return;
    if (!window.crypto?.randomUUID) {
      showToast("Secure request identification is unavailable in this browser. Reload in a secure context and try again.", "error");
      return;
    }
    button.disabled = true;
    button.textContent = "Queueing generation…";
    try {
      await api.post("/api/video/generations", {
        prompt, model, resolution, aspect_ratio: aspectRatio, duration_seconds: duration,
        input_media_id: imageId ? Number(imageId) : null,
        request_key: window.crypto.randomUUID(), confirm_cost: true,
      });
      showToast("Generation queued. Completion will be reported only after the video is verified and saved.", "success");
      await refreshVeoJobs();
    } catch (error) {
      showToast(error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = "Generate video · confirm cost";
      renderVeoPrice();
    }
  });

  // Media tabs & search
  $("media-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-kind]");
    if (!btn) return;
    document.querySelectorAll("#media-tabs .studio-tab").forEach((b) => b.classList.remove("is-active"));
    btn.classList.add("is-active");
    state.mediaFilter = btn.dataset.kind;
    renderMediaList();
  });
  $("media-search").addEventListener("input", (e) => { state.mediaSearch = e.target.value; renderMediaList(); });
  $("media-folder-filter").addEventListener("change", (e) => { state.folderFilter = e.target.value; renderMediaList(); });

  $("studio-import-input").addEventListener("change", async (e) => {
    const files = [...(e.target.files || [])];
    e.target.value = "";
    for (const file of files) await handleSelectedFile(file);
  });

  const dropzone = $("studio-dropzone");
  if (dropzone) {
    dropzone.addEventListener("click", (e) => {
      if (e.target.closest("#studio-upload-clear") || e.target.closest("#studio-upload-file")) return;
      $("studio-import-input").click();
    });
    dropzone.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && !e.target.closest("#studio-upload-clear")) {
        e.preventDefault();
        $("studio-import-input").click();
      }
    });
    ["dragenter", "dragover"].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.add("is-over");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.remove("is-over");
      });
    });
    dropzone.addEventListener("drop", async (e) => {
      const files = [...(e.dataTransfer?.files || [])];
      for (const file of files) await handleSelectedFile(file);
    });
  }

  $("studio-upload-clear")?.addEventListener("click", (e) => {
    e.stopPropagation();
    if (activeUploadXhr) {
      activeUploadXhr.abort();
      activeUploadXhr = null;
    }
    $("studio-import-input").value = "";
    setUploadUi({});
  });

  // Right tabs
  $("right-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rtab]");
    if (!btn) return;
    document.querySelectorAll("#right-tabs .studio-tab").forEach((b) => b.classList.remove("is-active"));
    btn.classList.add("is-active");
    const isAi = btn.dataset.rtab === "ai";
    $("right-props-pane").hidden = isAi;
    $("right-ai-pane").hidden = !isAi;
  });
  $("btn-open-ai").addEventListener("click", () => {
    document.querySelector('#right-tabs [data-rtab="ai"]').click();
  });

  // Preview controls
  $("btn-play-pause").addEventListener("click", togglePlay);
  $("btn-top-preview").addEventListener("click", togglePlay);
  $("timeline-scrubber").addEventListener("input", (e) => {
    state.playhead = Number(e.target.value);
    updatePlayhead();
    syncPreview();
  });
  $("preview-ratio").addEventListener("change", (e) => {
    state.aspectRatio = e.target.value;
    if (RATIO_DIMS[state.aspectRatio]) [state.width, state.height] = RATIO_DIMS[state.aspectRatio];
    $("studio-stage").dataset.ratio = state.aspectRatio;
  });
  $("btn-fullscreen").addEventListener("click", () => {
    $("studio-stage").requestFullscreen?.();
  });

  // Timeline tools
  $("btn-zoom-in").addEventListener("click", () => { state.pxPerSec = Math.min(80, state.pxPerSec + 8); renderTimeline(); });
  $("btn-zoom-out").addEventListener("click", () => { state.pxPerSec = Math.max(10, state.pxPerSec - 8); renderTimeline(); });
  $("btn-undo").addEventListener("click", undo);
  $("btn-redo").addEventListener("click", redo);

  $("btn-split-clip").addEventListener("click", () => {
    const found = findClip(state.selectedId);
    if (!found) {
      showToast("Select a timeline clip to split at the playhead.", "error");
      return;
    }
    const { track, index, clip } = found;
    const split = splitTimelineClip(track, clip, state.playhead, uid());
    if (!split) {
      showToast("Move the playhead inside the selected clip first.", "error");
      return;
    }
    pushHistory();
    state.tracks[track].splice(index, 1, split.left, split.right);
    if (track === "main_video") reflowMainTrack();
    state.selectedId = split.right.id;
    renderAll();
  });

  $("btn-delete-clip").addEventListener("click", () => {
    const found = findClip(state.selectedId);
    if (!found) return;
    pushHistory();
    state.tracks[found.track].splice(found.index, 1);
    if (found.track === "main_video") reflowMainTrack();
    state.selectedId = null;
    renderAll();
  });

  $("btn-duplicate-clip").addEventListener("click", () => {
    const found = findClip(state.selectedId);
    if (!found) {
      showToast("Select a clip on the timeline to duplicate it.", "error");
      return;
    }
    pushHistory();
    const { track, index, clip } = found;
    const copy = cloneTimelineClip(track, clip, uid());
    if (track === "main_video") {
      state.tracks[track].splice(index + 1, 0, copy);
      reflowMainTrack();
    } else {
      state.tracks[track].splice(index + 1, 0, copy);
    }
    state.selectedId = copy.id;
    renderAll();
  });

  $("btn-add-text").addEventListener("click", () => {
    pushHistory();
    const s = Number(state.playhead.toFixed(2));
    const item = { id: uid(), text: "Title text", start_sec: s, end_sec: Number((s + 3).toFixed(2)), font_size: 42, color: "#FFFFFF", position: "top" };
    state.tracks.text.push(item);
    state.selectedId = item.id;
    renderAll();
  });

  $("btn-add-sub").addEventListener("click", () => {
    pushHistory();
    const s = Number(state.playhead.toFixed(2));
    const item = { id: uid(), text: "Subtitle line", start_sec: s, end_sec: Number((s + 2.5).toFixed(2)) };
    state.tracks.subtitles.push(item);
    state.selectedId = item.id;
    renderAll();
  });

  $("btn-auto-subs").addEventListener("click", async () => {
    const firstClip = state.tracks.main_video[0];
    if (!firstClip) {
      showToast("Add a video clip to Main Video first.", "error");
      return;
    }
    const btn = $("btn-auto-subs");
    btn.disabled = true;
    btn.textContent = "Transcribing...";
    try {
      const res = await api.post("/api/video/subtitles/generate", { media_id: firstClip.media_id, language: "English" });
      if (!res.subtitles.length) {
        showToast("No spoken speech detected in this clip.", "error");
        return;
      }
      pushHistory();
      res.subtitles.forEach((s) => state.tracks.subtitles.push({ id: uid(), ...s }));
      renderAll();
      showToast(`Added ${res.subtitles.length} AI subtitle lines.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "AI Subtitles";
    }
  });

  // AI Assistant
  document.querySelectorAll("[data-chip]").forEach((chip) => {
    chip.addEventListener("click", () => { $("ai-prompt").value = chip.dataset.chip; });
  });

  async function refreshMusicLibrary(mood) {
    const sel = $("tpl-audio-select");
    if (!sel) return;
    try {
      const data = await api.get(`/api/video/music-library?mood=${encodeURIComponent(mood === "none" ? "" : mood)}`);
      sel.replaceChildren(new Option("None", ""));
      (data.tracks || []).forEach((t) => sel.append(new Option(`${t.name} (${t.license})`, String(t.id))));
      if ($("tpl-music-note") && data.notice) $("tpl-music-note").textContent = data.notice;
    } catch { /* ignore if unavailable */ }
  }

  async function loadManualTrendIdeas() {
    const list = $("trend-ideas-list");
    if (!list) return;
    try {
      const data = await api.get("/api/analytics/trends");
      list.replaceChildren();
      const items = data.items || [];
      if (!items.length) {
        list.append(el("li", "studio-media-meta", data.note || "No trend ideas available yet. Apply your own hooks manually."));
        return;
      }
      items.slice(0, 4).forEach((t) => {
        list.append(el("li", "studio-media-meta", `• ${t.title}`));
      });
    } catch {
      list.replaceChildren(el("li", "studio-media-meta", "Trend ideas unavailable right now."));
    }
  }

  if ($("tpl-mood")) {
    $("tpl-mood").addEventListener("change", (e) => refreshMusicLibrary(e.target.value));
    refreshMusicLibrary("none");
    loadManualTrendIdeas();
  }

  if ($("btn-template-edit")) {
    $("btn-template-edit").addEventListener("click", async () => {
      const videoIds = (state.tracks.main_video || []).map((c) => c.media_id).filter(Boolean);
      if (!videoIds.length) {
        showToast("Add at least one video clip to Main Video first.", "error");
        return;
      }
      const btn = $("btn-template-edit");
      btn.disabled = true;
      btn.textContent = "Queuing...";
      try {
        const audioId = $("tpl-audio-select")?.value;
        await api.post("/api/video/template-edit", {
          media_ids: videoIds.slice(0, 5),
          template: $("tpl-template").value,
          mood: $("tpl-mood").value,
          audio_media_id: audioId ? Number(audioId) : null,
          caption_text: $("tpl-caption")?.value.trim() || "",
          output_name: `${state.title || "template-edit"}.mp4`,
        });
        showToast("Template edit queued. Check Recent Studio Exports below.", "success");
        await loadJobs();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Run Template Edit";
      }
    });
  }

  $("btn-ai-plan").addEventListener("click", async () => {
    const prompt = $("ai-prompt").value.trim();
    if (prompt.length < 3) {
      showToast("Enter an editing instruction for the AI assistant.", "error");
      return;
    }
    const btn = $("btn-ai-plan");
    btn.disabled = true;
    btn.textContent = "Planning...";
    try {
      const plan = await api.post("/api/video/ai-plan", {
        instruction: prompt,
        aspect_ratio: state.aspectRatio === "custom" ? "9:16" : state.aspectRatio,
      });
      state.lastAiPlan = plan;
      const box = el("div", "studio-form-grid");
      box.append(
        el("p", "studio-media-name", `${plan.title} (${plan.aspect_ratio}, ~${plan.target_duration_sec}s)`),
        el("p", "studio-media-meta", plan.summary),
        el("p", "studio-media-meta", `Clips: ${plan.clips.length} | Audio: ${plan.audio_tracks.length} | Text: ${plan.text_overlays.length} | Subtitles: ${plan.subtitles.length}`),
      );
      if (plan.scene_analysis_truncated) box.append(el("p", "studio-media-meta", plan.scene_analysis_note));
      if (plan.scene_analysis?.length) {
        box.append(el("p", "studio-media-name", "Sampled scene analysis"));
        plan.scene_analysis.forEach((scene) => {
          box.append(el("p", "studio-media-meta", `${scene.timestamp_sec.toFixed(1)}s · ${scene.description}${scene.importance_reason ? ` — ${scene.importance_reason}` : ""}`));
        });
      }
      if (plan.highlight_suggestions?.length) {
        box.append(el("p", "studio-media-name", "Highlight suggestions (review before applying)"));
        plan.highlight_suggestions.forEach((highlight) => {
          box.append(el("p", "studio-media-meta", `Media ${highlight.media_id}: ${highlight.start_sec.toFixed(1)}–${highlight.end_sec.toFixed(1)}s · ${highlight.reason}`));
        });
      }
      const applyBtn = el("button", "btn btn-primary studio-btn-xs", "Apply Plan to Timeline");
      applyBtn.type = "button";
      applyBtn.addEventListener("click", () => applyAiPlan(plan));
      box.append(applyBtn);
      $("ai-plan-output").replaceChildren(box);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate AI Edit Plan";
    }
  });

  // Project save/load/duplicate/delete
  $("project-select").addEventListener("change", async (e) => {
    const id = e.target.value;
    if (!id) {
      state.projectId = null;
      return;
    }
    try {
      const proj = await api.get(`/api/video/projects/${id}`);
      state.projectId = proj.id;
      state.title = proj.title;
      state.aspectRatio = proj.aspect_ratio;
      state.width = proj.width;
      state.height = proj.height;
      state.fps = proj.fps;
      state.tracks = proj.timeline?.tracks || { main_video: [], overlay: [], images: [], audio: [], text: [], subtitles: [] };
      $("project-title").value = state.title;
      $("preview-ratio").value = state.aspectRatio;
      $("studio-stage").dataset.ratio = state.aspectRatio;
      renderAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btn-new-project").addEventListener("click", () => {
    state.projectId = null;
    state.title = "Untitled Project";
    state.tracks = { main_video: [], overlay: [], images: [], audio: [], text: [], subtitles: [] };
    state.selectedId = null;
    $("project-title").value = state.title;
    $("project-select").value = "";
    renderAll();
  });

  $("btn-save-project").addEventListener("click", async () => {
    state.title = $("project-title").value.trim() || "Untitled Project";
    const payload = {
      title: state.title,
      aspect_ratio: state.aspectRatio,
      width: state.width,
      height: state.height,
      fps: state.fps,
      timeline: { tracks: state.tracks },
    };
    try {
      const saved = state.projectId
        ? await api.patch(`/api/video/projects/${state.projectId}`, payload)
        : await api.post("/api/video/projects", payload);
      state.projectId = saved.id;
      state.projects = await api.get("/api/video/projects");
      renderProjectSelect();
      showToast("Project saved.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btn-dup-project").addEventListener("click", async () => {
    if (!state.projectId) { showToast("Save the project first before duplicating.", "error"); return; }
    try {
      const copy = await api.post(`/api/video/projects/${state.projectId}/duplicate`, {});
      state.projects = await api.get("/api/video/projects");
      state.projectId = copy.id;
      $("project-title").value = copy.title;
      renderProjectSelect();
      showToast("Project duplicated.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btn-del-project").addEventListener("click", async () => {
    if (!state.projectId) return;
    try {
      await api.delete(`/api/video/projects/${state.projectId}`);
      state.projects = await api.get("/api/video/projects");
      $("btn-new-project").click();
      renderProjectSelect();
      showToast("Project deleted.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Export Modal
  $("btn-cancel-render").addEventListener("click", async () => {
    if (!state.activeRenderJobId) return;
    const button = $("btn-cancel-render");
    button.disabled = true;
    button.textContent = "Cancelling…";
    try {
      await api.post(`/api/video/jobs/${state.activeRenderJobId}/cancel`, {});
      $("exp-status").textContent = "Cancellation requested. Waiting for FFmpeg to stop safely…";
    } catch (err) {
      showToast(err.message, "error");
      button.disabled = false;
      button.textContent = "Cancel Render";
    }
  });

  $("btn-open-export").addEventListener("click", () => {
    $("exp-ratio").value = state.aspectRatio;
    $("exp-custom-dims").hidden = state.aspectRatio !== "custom";
    $("exp-status").textContent = "";
    $("export-modal").hidden = false;
  });
  $("btn-close-export").addEventListener("click", () => { $("export-modal").hidden = true; });
  $("exp-ratio").addEventListener("change", (e) => {
    $("exp-custom-dims").hidden = e.target.value !== "custom";
  });

  $("export-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.tracks.main_video.length) {
      showToast("Add at least one video or image to Main Video before exporting.", "error");
      return;
    }
    const ratio = $("exp-ratio").value;
    const [w, h] = ratio === "custom"
      ? [Number($("exp-width").value) || 1080, Number($("exp-height").value) || 1920]
      : (RATIO_DIMS[ratio] || [1080, 1920]);

    const btn = $("btn-start-export");
    btn.disabled = true;
    $("exp-status").textContent = "Queueing render job...";
    try {
      const job = await api.post("/api/video/render", {
        aspect_ratio: ratio,
        width: w,
        height: h,
        fps: Number($("exp-fps").value),
        quality: $("exp-quality").value,
        output_format: $("exp-format").value,
        output_name: $("exp-name").value.trim() || "studio-export.mp4",
        main_clips: state.tracks.main_video.map(({ media_id, start_sec, end_sec, speed, volume, mute, rotate, filter_preset, transition }) => ({ media_id, start_sec, end_sec, speed, volume, mute, rotate, filter_preset, transition })),
        overlay_clips: [...state.tracks.overlay, ...state.tracks.images].map(({ media_id, start_sec, duration_sec, timeline_start, scale, opacity, x_pct, y_pct }) => ({ media_id, start_sec, duration_sec, timeline_start, scale, opacity, x_pct, y_pct })),
        audio_clips: state.tracks.audio.map(({ media_id, start_sec, duration_sec, timeline_start, mute, volume, fade_in, fade_out }) => ({ media_id, start_sec, duration_sec, timeline_start, mute, volume, fade_in, fade_out })),
        text_overlays: state.tracks.text.map(({ text, start_sec, end_sec, font_size, color, position }) => ({ text, start_sec, end_sec, font_size, color, position })),
        subtitles: state.tracks.subtitles.map(({ text, start_sec, end_sec }) => ({ text, start_sec, end_sec })),
      });
      renderJobs(await api.get("/api/video/jobs"));
      await pollJob(job.id);
    } catch (err) {
      showToast(err.message, "error");
      $("exp-status").textContent = "";
    } finally {
      btn.disabled = false;
    }
  });
}
