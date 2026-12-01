import { api } from "./api.js";

export function initAgentWorkspace(user) {
  const list = document.getElementById("agent-conversation-list");
  const thread = document.getElementById("agent-thread");
  const empty = document.getElementById("agent-empty");
  const form = document.getElementById("agent-message-form");
  const input = document.getElementById("agent-message");
  const status = document.getElementById("agent-status");
  const prefForm = document.getElementById("agent-preference-form");
  const prefList = document.getElementById("agent-preferences");
  const toolList = document.getElementById("agent-tool-list");
  if (!list || !thread || !form) return;

  let activeConversationId = null;
  let busy = false;
  document.querySelectorAll("[data-role]").forEach((node) => {
    if (node.dataset.role !== user.role) node.hidden = true;
  });

  function el(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  }

  function setStatus(message, error = false) {
    status.textContent = message || "";
    status.classList.toggle("is-error", error);
  }

  function setBusy(value) {
    busy = value;
    form.querySelector("button[type='submit']").disabled = value;
    input.disabled = value;
  }

  async function refreshConversationList() {
    const rows = await api.get("/api/agent/conversations");
    list.replaceChildren();
    if (!rows.length) {
      list.append(el("p", "row__meta", "Your plans and conversation history will appear here."));
      return;
    }
    rows.forEach((row) => {
      const button = el("button", "agent-conversation", row.title);
      button.type = "button";
      button.setAttribute("aria-current", String(row.id === activeConversationId));
      button.addEventListener("click", () => openConversation(row.id));
      list.append(button);
    });
  }

  function appendMessage(message) {
    const wrap = el("article", `agent-message agent-message--${message.role}`);
    wrap.append(el("span", "agent-message__role", message.role === "user" ? "You" : "CreatorOS"));
    wrap.append(el("p", "agent-message__body", message.content));
    thread.append(wrap);
  }

  function renderTask(task) {
    const item = el("li", `agent-task agent-task--${task.status}`);
    const head = el("div", "agent-task__head");
    head.append(el("span", "agent-task__number", String(task.position + 1).padStart(2, "0")));
    head.append(el("strong", "agent-task__title", task.title));
    head.append(el("span", `agent-badge agent-badge--${task.status.replaceAll("_", "-")}`, task.status.replaceAll("_", " ")));
    item.append(head);
    item.append(el("p", "agent-task__tool", task.tool_name.replaceAll("_", " ")));
    const args = el("pre", "agent-task__args", JSON.stringify(task.arguments, null, 2));
    item.append(args);
    if (task.retry_count > 0) item.append(el("p", "agent-task__tool", `Manual retries used: ${task.retry_count} of 3`));
    if (task.status === "pending_approval") {
      const actions = el("div", "agent-task__actions");
      const approve = el("button", "btn btn-primary btn-sm", "Approve and run");
      approve.type = "button";
      approve.addEventListener("click", async () => {
        if (!window.confirm(`Approve this step?\n\n${task.title}`)) return;
        await decideTask(task.id, true, approve);
      });
      actions.append(approve);
      item.append(actions);
    }
    if (task.status === "failed") {
      const retry = el("button", "btn btn-secondary btn-sm", "Retry with approval");
      retry.type = "button";
      retry.addEventListener("click", async () => {
        if (!window.confirm(`Queue this failed step for another approval? It will not run until you approve it again.\n\n${task.title}`)) return;
        retry.disabled = true;
        setStatus("Queueing step for fresh approval…");
        try {
          const conversation = await api.post(`/api/agent/tasks/${task.id}/retry`, {});
          renderConversation(conversation);
          setStatus("The task is waiting for your approval before it runs again.");
        } catch (error) {
          retry.disabled = false;
          setStatus(error.message, true);
        }
      });
      item.append(retry);
    }
    if (task.status === "completed" && task.result) {
      item.append(el("p", "agent-task__result", `Verified result: ${task.result.record_type} #${task.result.id} · ${task.result.status}`));
    }
    if (task.error) item.append(el("p", "agent-task__error", task.error));
    return item;
  }

  function renderPlan(plan) {
    const card = el("section", "agent-plan");
    const head = el("div", "agent-plan__head");
    const titleWrap = el("div");
    titleWrap.append(el("p", "agent-kicker", "EXECUTION PLAN"));
    titleWrap.append(el("h3", "agent-plan__understood", plan.understood));
    head.append(titleWrap);
    head.append(el("span", `agent-badge agent-badge--${plan.status.replaceAll("_", "-")}`, plan.status.replaceAll("_", " ")));
    card.append(head);
    if (plan.clarification) card.append(el("p", "agent-clarification", plan.clarification));
    if (plan.tasks.length) {
      const steps = el("ol", "agent-task-list");
      plan.tasks.forEach((task) => steps.append(renderTask(task)));
      card.append(steps);
    }
    if (["awaiting_approval", "needs_clarification"].includes(plan.status)) {
      const cancel = el("button", "btn btn-secondary btn-sm agent-cancel-plan", "Cancel pending plan");
      cancel.type = "button";
      cancel.addEventListener("click", async () => {
        if (!window.confirm("Cancel this plan and its remaining steps?")) return;
        cancel.disabled = true;
        try {
          const updated = await api.post(`/api/agent/plans/${plan.id}/cancel`, {});
          renderConversation(updated);
          setStatus("Pending plan cancelled.");
        } catch (error) {
          cancel.disabled = false;
          setStatus(error.message, true);
        }
      });
      card.append(cancel);
    }
    return card;
  }

  function renderConversation(conversation) {
    activeConversationId = conversation.id;
    empty.hidden = true;
    thread.hidden = false;
    thread.replaceChildren();
    conversation.messages.forEach(appendMessage);
    conversation.plans.forEach((plan) => thread.append(renderPlan(plan)));
    thread.scrollTop = thread.scrollHeight;
    refreshConversationList().catch((error) => setStatus(error.message, true));
  }

  async function openConversation(id) {
    try {
      setStatus("Loading conversation…");
      const conversation = await api.get(`/api/agent/conversations/${id}`);
      renderConversation(conversation);
      setStatus("");
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function decideTask(taskId, approved, button) {
    button.disabled = true;
    setStatus(approved ? "Running approved step…" : "Declining plan…");
    try {
      const conversation = await api.post(`/api/agent/tasks/${taskId}/decision`, { approved });
      renderConversation(conversation);
      setStatus("The task status below reflects the saved result.");
    } catch (error) {
      button.disabled = false;
      setStatus(error.message, true);
    }
  }

  async function loadPreferences() {
    const rows = await api.get("/api/agent/preferences");
    prefList.replaceChildren();
    if (!rows.length) {
      prefList.append(el("p", "row__meta", "No saved preferences yet."));
      return;
    }
    rows.forEach((row) => {
      const item = el("div", "agent-pref");
      const copy = el("div", "agent-pref__copy");
      copy.append(el("strong", "", row.key.replaceAll("_", " ")));
      copy.append(el("p", "", row.value));
      const remove = el("button", "btn btn-secondary btn-sm", "Remove");
      remove.type = "button";
      remove.setAttribute("aria-label", `Remove preference ${row.key}`);
      remove.addEventListener("click", async () => {
        remove.disabled = true;
        try {
          await api.delete(`/api/agent/preferences/${encodeURIComponent(row.key)}`);
          await loadPreferences();
          setStatus("Saved preference removed.");
        } catch (error) {
          remove.disabled = false;
          setStatus(error.message, true);
        }
      });
      item.append(copy, remove);
      prefList.append(item);
    });
  }

  document.getElementById("agent-new-chat").addEventListener("click", () => {
    activeConversationId = null;
    thread.replaceChildren();
    thread.hidden = true;
    empty.hidden = false;
    setStatus("");
    input.focus();
    refreshConversationList().catch((error) => setStatus(error.message, true));
  });

  document.querySelectorAll(".agent-example").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.dataset.role && button.dataset.role !== user.role) return;
      input.value = button.dataset.prompt;
      input.focus();
    });
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !input.value.trim()) return;
    setBusy(true);
    setStatus("Understanding your request and preparing a plan…");
    try {
      const body = { message: input.value.trim() };
      const conversation = activeConversationId
        ? await api.post(`/api/agent/conversations/${activeConversationId}/messages`, body)
        : await api.post("/api/agent/conversations", body);
      input.value = "";
      renderConversation(conversation);
      setStatus("Review the plan. Nothing runs until you approve a step.");
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      setBusy(false);
    }
  });

  prefForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(prefForm);
    const button = prefForm.querySelector("button[type='submit']");
    button.disabled = true;
    try {
      await api.put("/api/agent/preferences", { key: data.get("key"), value: data.get("value") });
      prefForm.reset();
      await loadPreferences();
      setStatus("Preference saved. It can be reviewed or removed here.");
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      button.disabled = false;
    }
  });

  Promise.all([refreshConversationList(), loadPreferences(), api.get("/api/agent/tools")])
    .then(([, , registry]) => {
      toolList.replaceChildren();
      registry.tools.forEach((tool) => {
        const item = el("div", "agent-tool");
        item.append(el("strong", "", tool.label));
        item.append(el("p", "", tool.description));
        item.append(el("span", "agent-tool__approval", "Approval required"));
        toolList.append(item);
      });
    })
    .catch((error) => setStatus(error.message, true));
}
