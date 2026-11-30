// analytics.js: YouTube channel performance, Gemini content analyzer, and user-chosen regional YouTube trends.
import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (selector, root = document) => root.querySelector(selector);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Missing counts always display "Not available", never 0.
const fmt = (value) => (value === null || value === undefined ? "Not available" : Number(value).toLocaleString());
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString([], { dateStyle: "medium" }) : "Date not available");

function statBox(label, value) {
  const box = el("div", "stat");
  box.append(el("p", "stat__value", fmt(value)), el("p", "row__meta", label));
  return box;
}

function renderPerformance(data) {
  const subtitle = $("#channel-subtitle");
  const body = $("#performance-body");
  if (!data.connected || !data.channel) {
    subtitle.textContent = "YouTube is not connected.";
    const empty = el("div", "empty");
    empty.append(
      el("p", "empty__title", "No YouTube channel connected"),
      el("p", "empty__text", "Connect your YouTube account to see real channel metrics, recent video performance, and content analysis."),
    );
    const link = el("a", "btn btn-secondary", "Go to social accounts");
    link.href = "/pages/social-accounts.html";
    empty.append(link);
    body.replaceChildren(empty);
    return;
  }

  subtitle.textContent = `Connected channel: ${data.channel.title}`;
  const stats = el("div", "stats");
  stats.append(
    statBox("Subscribers", data.channel.subscribers),
    statBox("Total views", data.channel.views),
    statBox("Videos", data.channel.videos),
  );

  const list = el("ul", "list");
  if (!data.videos.length) {
    body.replaceChildren(stats, el("p", "row__meta", "No recent videos returned for this channel."));
    return;
  }

  data.videos.forEach((video) => {
    const row = el("li", "row");
    if (video.thumbnail) {
      const img = el("img", "thumb");
      img.src = video.thumbnail;
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      row.append(img);
    }
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", video.title),
      el("p", "row__meta", `${fmtDate(video.published_at)} | Views ${fmt(video.views)} | Likes ${fmt(video.likes)} | Comments ${fmt(video.comments)}`),
    );
    row.append(main);
    list.append(row);
  });

  body.replaceChildren(stats, list);
}

function renderAnalysis(data) {
  const body = $("#analyzer-body");
  const box = el("div", "list");

  const addSection = (title, itemsOrText) => {
    const row = el("div", "row");
    const main = el("div", "row__main");
    main.append(el("p", "row__title", title));
    if (Array.isArray(itemsOrText)) {
      if (!itemsOrText.length) {
        main.append(el("p", "row__meta", "Not available"));
      } else {
        itemsOrText.forEach((entry) => main.append(el("p", "row__meta", `• ${entry}`)));
      }
    } else {
      main.append(el("p", "row__meta", itemsOrText || "Not available"));
    }
    row.append(main);
    box.append(row);
  };

  addSection("Niche / Content type", data.niche);
  addSection("Best-performing videos", data.top_performers);
  addSection("Common patterns", data.patterns);
  addSection("Suggested next topics", data.suggested_topics);

  const note = el("p", "row__meta", `${data.ai_label} (${data.videos_analyzed} recent videos analyzed via ${data.model}).`);
  body.replaceChildren(note, box);
}

function renderTrendList(title, items, emptyMessage) {
  const section = el("div", "stack");
  section.append(el("h3", "row__title", title));
  if (!items || !items.length) {
    section.append(el("p", "row__meta", emptyMessage));
    return section;
  }
  const list = el("ul", "list");
  items.forEach((video, idx) => {
    const row = el("li", "row");
    if (video.thumbnail) {
      const img = el("img", "thumb");
      img.src = video.thumbnail;
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      row.append(img);
    }
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `#${idx + 1} ${video.title}`),
      el("p", "row__meta", `${video.channel_title || "Channel unavailable"} | Views ${fmt(video.views)} | Likes ${fmt(video.likes)}`),
    );
    row.append(main);
    list.append(row);
  });
  section.append(list);
  return section;
}

function renderTrends(data) {
  const body = $("#trends-body");
  if (!data.region) {
    body.replaceChildren(el("p", "row__meta", data.note || "Choose and save a region above to view YouTube popular charts."));
    return;
  }
  if (!data.connected) {
    body.replaceChildren(el("p", "row__meta", data.note || "Connect YouTube to load regional popular charts."));
    return;
  }

  const parts = [
    el("p", "row__meta", `${data.chart_label} Region: ${data.region}.`),
    renderTrendList(`Most popular in ${data.region}`, data.general, `No general popular videos returned for ${data.region}.`),
    renderTrendList(
      `Music category in ${data.region}`,
      data.music,
      data.music_note || `Music category is not available for ${data.region}.`,
    ),
  ];
  body.replaceChildren(...parts);
}

async function loadRegions() {
  const select = $("#trend-region-select");
  const data = await api.get("/api/analytics/regions");
  const options = [el("option", "", "-- Choose a region --")];
  options[0].value = "";
  data.regions.forEach((r) => {
    const opt = el("option", "", `${r.name} (${r.code})`);
    opt.value = r.code;
    options.push(opt);
  });
  select.replaceChildren(...options);
  if (data.saved_region) {
    select.value = data.saved_region;
  }
}

async function loadTrends() {
  const data = await api.get("/api/analytics/trends");
  renderTrends(data);
}

export async function initAnalytics() {
  try {
    const [overview] = await Promise.all([api.get("/api/analytics/overview"), loadRegions()]);
    renderPerformance(overview);
    await loadTrends();
  } catch (error) {
    showToast(error.message, "error");
  }

  $("#analyze-btn")?.addEventListener("click", async () => {
    const btn = $("#analyze-btn");
    btn.disabled = true;
    const prev = btn.textContent;
    btn.textContent = "Analyzing…";
    try {
      const result = await api.post("/api/analytics/content-analyzer", {});
      renderAnalysis(result);
    } catch (error) {
      showToast(error.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  });

  $("#region-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const regionCode = $("#trend-region-select").value;
    if (!regionCode) {
      showToast("Please choose a region first.", "error");
      return;
    }
    const btn = $("#save-region-btn");
    btn.disabled = true;
    try {
      await api.patch("/api/analytics/region", { region_code: regionCode });
      showToast(`Trend region saved: ${regionCode}`, "success");
      await loadTrends();
    } catch (error) {
      showToast(error.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}
