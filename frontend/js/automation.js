// automation.js: the Automation page. Daily upload reminders, notifications and the approval queue.
// Everything here talks to the real API. Notifications are checked every 30 seconds while the page is open.

import { api } from "./api.js";
import { showToast } from "./shared/toast.js";

const $ = (id) => document.getElementById(id);
const PLATFORM_LABEL = { instagram: "Instagram", facebook: "Facebook", youtube: "YouTube", tiktok: "TikTok" };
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
      el("p", "row__meta", `${plan.time_of_day} on ${plan.days.map((day) => DAY_LABEL[day]).join(", ")} (${plan.timezone})${plan.enabled ? "" : ", paused"}`));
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
      await api.post("/api/automation/plans", { title: $("plan-title").value.trim() || "Daily vlog", time_of_day: $("plan-time").value, days, timezone: select.value });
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
    if (draft.note) main.append(el("p", "row__meta", draft.note));
    row.append(main);
    if (draft.status === "pending_approval") {
      const actions = el("div", "toolbar");
      const decide = (decision) => async () => { await api.post(`/api/drafts/${draft.id}/decision`, { decision }); await Promise.all([loadDrafts(), loadNotifications()]); };
      actions.append(button("Approve", decide("approve")), button("Reject", decide("reject")));
      row.append(actions);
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
      await api.post("/api/drafts", { title, caption: $("draft-caption").value, platform: $("draft-platform").value });
      $("draft-form").reset();
      await Promise.all([loadDrafts(), loadNotifications()]);
    } catch (error) { fail(error); }
  });
}

export async function initAutomation() {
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
    await Promise.all([loadNotifications(), loadPlans(), loadDrafts()]);
  } catch (error) { fail(error); }
  setInterval(() => loadNotifications().catch(() => {}), 30000);
}
