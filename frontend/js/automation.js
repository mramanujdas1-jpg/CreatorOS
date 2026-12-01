// automation.js: the Automation page. Daily upload reminders, notifications and the approval queue.
// Everything here talks to the real API. Notifications are checked every 30 seconds while the page is open.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);
const PLATFORM_LABEL = { instagram: "Instagram", facebook: "Facebook", youtube: "YouTube", linkedin: "LinkedIn", tiktok: "TikTok" };
const DAY_LABEL = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
const when = (iso) => new Date(`${iso}Z`).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }); // API times are UTC
const fail = (error) => showToast(error.message, "error");

function fillList(list, items, emptyText, build) {
  list.replaceChildren(...(items.length ? items.map(build) : [el("li", "row__meta", emptyText)]));
}

function button(label, handler) {
  const node = el("button", "btn btn-secondary btn-sm", label);
  node.type = "button";
  node.addEventListener("click", async () => { node.disabled = true; try { await handler(); } catch (error) { fail(error); node.disabled = false; } });
  return node;
}

// ---- Notifications
let lastSeenId = null;

async function loadNotifications() {
  const items = await api.get("/api/notifications");
  if (lastSeenId !== null && "Notification" in window && Notification.permission === "granted") {
    items.filter((item) => item.id > lastSeenId && !item.read_at).forEach((item) => new Notification(item.title, { body: item.body }));
  }
  lastSeenId = items.reduce((max, item) => Math.max(max, item.id), lastSeenId ?? 0);
  fillList($("notif-list"), items, "No notifications yet.", (item) => {
    const row = el("li", `row${item.read_at ? "" : " row--unread"}`);
    const main = el("div", "row__main");
    main.append(el("p", "row__title", item.title), el("p", "row__meta", item.body), el("p", "row__meta", when(item.created_at)));
    row.append(main);
    return row;
  });
}

// ---- Reminder plans
async function loadPlans() {
  const plans = await api.get("/api/automation/plans");
  fillList($("plan-list"), plans, "No reminders yet. Add one above.", (plan) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(el("p", "row__title", plan.title),
      el("p", "row__meta", `${plan.time_of_day} on ${plan.days.map((day) => DAY_LABEL[day]).join(", ")} (${plan.timezone}) | ${PLATFORM_LABEL[plan.platform] || plan.platform}${plan.auto_prepare ? " | Auto-prepare on" : ""}${plan.enabled ? "" : ", paused"}`));
    const actions = el("div", "toolbar");
    actions.append(
      button(plan.enabled ? "Pause" : "Resume", async () => { await api.patch(`/api/automation/plans/${plan.id}`, { enabled: !plan.enabled }); await loadPlans(); }),
      button("Delete", async () => { await api.delete(`/api/automation/plans/${plan.id}`); await loadPlans(); }));
    row.append(main, actions);
    return row;
  });
}

function setupPlanForm() {
  const select = $("plan-tz");
  const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const zones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  if (!zones.includes(detected)) zones.unshift(detected);
  zones.forEach((zone) => select.append(new Option(zone, zone, false, zone === detected)));

  $("plan-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const days = Array.from(document.querySelectorAll("#plan-form input[name=day]:checked")).map((box) => box.value);
    if (!days.length) { showToast("Choose at least one day.", "error"); return; }
    try {
      await api.post("/api/automation/plans", {
        title: $("plan-title").value.trim() || "Daily vlog",
        time_of_day: $("plan-time").value,
        days,
        timezone: select.value,
        platform: $("plan-platform").value,
        template: $("plan-template").value,
        preferred_tags: $("plan-tags").value.trim(),
        auto_prepare: $("plan-auto").checked,
      });
      showToast("Reminder saved.", "success");
      await loadPlans();
    } catch (error) { fail(error); }
  });
}

// ---- Review queue
async function loadDrafts() {
  const drafts = await api.get("/api/drafts");
  fillList($("draft-list"), drafts, "Nothing to review.", (draft) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(el("p", "row__title", draft.title), el("p", "row__meta", `${PLATFORM_LABEL[draft.platform] || draft.platform} | ${draft.status.replace("_", " ")} | ${when(draft.created_at)}`));
    if (draft.caption) main.append(el("p", "row__meta", draft.caption));
    if (draft.hashtags) main.append(el("p", "row__meta", draft.hashtags));
    if (draft.article_url) main.append(el("p", "row__meta", `Link: ${draft.article_url}`));
    if (draft.trend_note) main.append(el("p", "row__meta", `Trends: ${draft.trend_note}`));
    if (draft.note) main.append(el("p", "row__meta", draft.note));
    if (draft.publish_status === "unknown") {
      main.append(el("p", "row__meta", "Publishing result is uncertain. Check the post on LinkedIn before retrying; CreatorOS will not resubmit it automatically."));
    }
    if (draft.publish_status === "publishing") {
      main.append(el("p", "row__meta", "This post is being sent to LinkedIn. Refresh this page to check the result."));
    }
    if (draft.video_url) {
      const video = el("video", "media-card__preview");
      video.controls = true; video.preload = "metadata"; video.src = draft.video_url;
      video.style.maxWidth = "20rem"; video.style.marginTop = "0.5rem";
      main.append(video);
    }
    row.append(main);
    const history = el("details", "draft-history");
    history.append(el("summary", "", "Version history"));
    history.addEventListener("toggle", async () => {
      if (!history.open || history.dataset.loaded === "true") return;
      const entries = el("div", "draft-history__entries");
      try {
        const versions = await api.get(`/api/drafts/${draft.id}/versions`);
        if (!versions.length) entries.append(el("p", "row__meta", "Edits will be saved here as versions."));
        versions.forEach((version) => {
          const entry = el("div", "draft-history__entry");
          entry.append(el("p", "row__title", `Version ${version.version_number}: ${version.title}`));
          entry.append(el("p", "row__meta", `${when(version.saved_at)} · ${version.caption || "No caption"}`));
          if (version.hashtags) entry.append(el("p", "row__meta", version.hashtags));
          if (version.article_url) entry.append(el("p", "row__meta", version.article_url));
          if (draft.status === "pending_approval") {
            entry.append(button("Restore version", async () => {
              if (!window.confirm(`Restore version ${version.version_number}? The current draft will also be saved in history.`)) { await loadDrafts(); return; }
              await api.post(`/api/drafts/${draft.id}/versions/${version.id}/restore`, {});
              showToast("Draft version restored.", "success");
              await loadDrafts();
            }));
          }
          entries.append(entry);
        });
        history.append(entries);
        history.dataset.loaded = "true";
      } catch (error) {
        entries.append(el("p", "row__meta", error.message));
        history.append(entries);
      }
    });
    row.append(history);
    if (draft.status === "pending_approval") {
      const actions = el("div", "toolbar");
      const decide = (decision) => async () => { await api.post(`/api/drafts/${draft.id}/decision`, { decision }); await Promise.all([loadDrafts(), loadNotifications()]); };
      const reEdit = el("a", "btn btn-secondary btn-sm", "Re-edit");
      reEdit.href = "/pages/video-editor.html";
      actions.append(
        button("Approve", decide("approve")),
        button("Edit caption", async () => {
          const next = window.prompt("Edit caption", draft.caption || "");
          if (next === null) { await loadDrafts(); return; }
          await api.patch(`/api/drafts/${draft.id}`, { caption: next });
          showToast("Caption updated.", "success");
          await loadDrafts();
        }),
        reEdit,
        button("Reject", decide("reject")),
      );
      row.append(actions);
    } else if (draft.status === "approved") {
      const actions = el("div", "toolbar");
      if (draft.video_url) {
        const dl = el("a", "btn btn-secondary btn-sm", "Download video");
        dl.href = draft.video_url;
        dl.setAttribute("download", "");
        actions.append(dl);
      }
      if (draft.platform === "linkedin" && !["published", "publishing", "unknown"].includes(draft.publish_status)) {
        const pubBtn = el("button", "btn btn-primary btn-sm", "Publish to LinkedIn");
        pubBtn.type = "button";
        pubBtn.addEventListener("click", async () => {
          pubBtn.disabled = true;
          pubBtn.textContent = "Publishing...";
          try {
            const updated = await api.post(`/api/drafts/${draft.id}/publish`, {});
            showToast(`Published to LinkedIn (${updated.external_post_id || "ok"})`, "success");
            await Promise.all([loadDrafts(), loadNotifications()]);
          } catch (error) {
            fail(error);
            await loadDrafts();
          }
        });
        const schedInput = el("input", "input");
        schedInput.type = "datetime-local";
        schedInput.style.width = "auto";
        const schedBtn = button("Schedule", async () => {
          if (!schedInput.value) { showToast("Pick a date and time first.", "error"); await loadDrafts(); return; }
          await api.post(`/api/drafts/${draft.id}/schedule`, { scheduled_for: new Date(schedInput.value).toISOString() });
          showToast("LinkedIn post scheduled.", "success");
          await loadDrafts();
        });
        actions.append(pubBtn, schedInput, schedBtn);
      }
      if (actions.children.length) row.append(actions);
    }
    return row;
  });
}

function setupDraftForm() {
  $("draft-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const title = $("draft-title").value.trim();
    if (!title) { showToast("Enter a title.", "error"); return; }
    try {
      await api.post("/api/drafts", {
        title,
        caption: $("draft-caption").value,
        platform: $("draft-platform").value,
        article_url: $("draft-article-url")?.value.trim() || "",
      });
      $("draft-form").reset();
      await Promise.all([loadDrafts(), loadNotifications()]);
    } catch (error) { fail(error); }
  });
}

const ACTION_LABEL = {
  upload_reminder: "Upload reminders",
  prepare_draft: "Auto-prepare draft (requires approval)",
  publish_scheduled_approved: "Publish explicitly approved scheduled posts",
};

let autopilotPausedAll = false;

async function loadAutopilotHistory() {
  const logs = await api.get("/api/automation/autopilot/history");
  fillList($("autopilot-history-list"), logs, "No Autopilot actions recorded yet.", (item) => {
    const row = el("li", "row");
    const main = el("div", "row__main");
    main.append(
      el("p", "row__title", `${PLATFORM_LABEL[item.platform] || item.platform} · ${item.action} (${item.status})`),
      el("p", "row__meta", item.detail || ""),
      el("p", "row__meta", `${item.mode} mode · ${when(item.created_at)}`)
    );
    row.append(main);
    return row;
  });
}

async function loadAutopilot() {
  const data = await api.get("/api/automation/autopilot");
  autopilotPausedAll = Boolean(data.paused_all);
  $("autopilot-safety-note").textContent = data.safety_note;

  const pauseBtn = $("autopilot-pause-btn");
  pauseBtn.textContent = autopilotPausedAll ? "Resume automation" : "Pause all automation";
  pauseBtn.className = `btn ${autopilotPausedAll ? "btn-primary" : "btn-secondary"} btn-sm`;
  $("autopilot-pause-status").textContent = autopilotPausedAll
    ? "All automated actions are currently paused."
    : "Autopilot is active according to each platform's mode below.";

  const container = $("autopilot-platforms");
  container.replaceChildren();

  data.platforms.forEach((p) => {
    const card = el("div", "row");
    card.style.flexDirection = "column";
    card.style.alignItems = "stretch";
    card.style.gap = "0.6rem";

    const head = el("div", "toolbar");
    head.style.justifyContent = "space-between";
    head.append(el("strong", "", p.label), el("span", "row__meta", p.unavailable_note));

    const form = el("form", "form-grid");
    const modeField = el("div", "field");
    const modeLabel = el("label", "", "Mode");
    const modeSel = el("select", "input");
    [
      ["manual", "Manual (do nothing automatically)"],
      ["copilot", "Copilot (suggest, you approve)"],
      ["controlled", "Controlled (only allowed actions)"],
    ].forEach(([val, text]) => modeSel.append(new Option(text, val, false, val === p.mode)));
    modeField.append(modeLabel, modeSel);

    const actionsField = el("div", "field");
    actionsField.append(el("span", "row__meta", "Allowed actions"));
    const checkboxes = [];
    p.supported_actions.forEach((act) => {
      const lbl = el("label", "choice");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = act;
      box.checked = p.allowed_actions.includes(act);
      lbl.append(box, el("span", "", ACTION_LABEL[act] || act));
      actionsField.append(lbl);
      checkboxes.push(box);
    });

    const saveBtn = el("button", "btn btn-primary btn-sm", `Save ${p.label}`);
    saveBtn.type = "submit";
    const saveWrap = el("div", "field");
    saveWrap.style.alignSelf = "end";
    saveWrap.append(saveBtn);

    form.append(modeField, actionsField, saveWrap);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      saveBtn.disabled = true;
      try {
        const allowed_actions = checkboxes.filter((b) => b.checked).map((b) => b.value);
        await api.put(`/api/automation/autopilot/${p.platform}`, { mode: modeSel.value, allowed_actions });
        showToast(`${p.label} Autopilot updated.`, "success");
        await loadAutopilotHistory();
      } catch (err) {
        fail(err);
      } finally {
        saveBtn.disabled = false;
      }
    });

    card.append(head, form);
    container.append(card);
  });
}

function setupAutopilotPause() {
  const btn = $("autopilot-pause-btn");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      await api.put("/api/automation/autopilot/pause-all", { paused: !autopilotPausedAll });
      showToast(!autopilotPausedAll ? "All automation paused." : "Automation resumed.", "success");
      await Promise.all([loadAutopilot(), loadAutopilotHistory()]);
    } catch (err) {
      fail(err);
    } finally {
      btn.disabled = false;
    }
  });
}

export async function initAutomation() {
  setupAutopilotPause();
  setupPlanForm();
  setupDraftForm();
  $("notif-read-all").addEventListener("click", async () => { try { await api.post("/api/notifications/read-all"); await loadNotifications(); } catch (error) { fail(error); } });
  const enable = $("notif-enable");
  if (!("Notification" in window)) enable.hidden = true;
  enable.addEventListener("click", async () => {
    const result = await Notification.requestPermission();
    showToast(result === "granted" ? "Desktop alerts are on while this page is open." : "Desktop alerts stay off.", result === "granted" ? "success" : "info");
  });
  try {
    await Promise.all([loadAutopilot(), loadAutopilotHistory(), loadNotifications(), loadPlans(), loadDrafts()]);
  } catch (error) { fail(error); }
  setInterval(() => loadNotifications().catch(() => {}), 30000);
}
