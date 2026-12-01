// ai-assistant.js: Phase G Voice Assistant — command layer that calls safe backend actions and ALWAYS asks for confirmation.
// Uses Web Speech API (SpeechRecognition + speechSynthesis), /api/ai/voice-command, and /api/ai/voice-execute.

import { api } from "./api.js";

export function initAIAssistant(user) {
  if (!user || document.getElementById("ai-voice-launcher")) return;

  const style = document.createElement("style");
  style.textContent = `
    .ai-fab { position: fixed; right: 1.25rem; bottom: 1.25rem; z-index: 900; border-radius: 999px; padding: 0.7rem 1.1rem; box-shadow: 0 10px 28px rgba(20,24,31,0.22); display: inline-flex; align-items: center; gap: 0.45rem; }
    .ai-drawer { position: fixed; right: 1.25rem; bottom: 4.75rem; width: min(23rem, calc(100vw - 2rem)); max-height: 70vh; background: var(--surface, #fff); border: 1px solid var(--border, #e2d9cd); border-radius: 14px; box-shadow: 0 18px 42px rgba(20,24,31,0.2); z-index: 901; display: flex; flex-direction: column; overflow: hidden; }
    .ai-drawer[hidden] { display: none; }
    .ai-drawer__head { padding: 0.85rem 1rem; border-bottom: 1px solid var(--border, #e2d9cd); display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; background: #14181F; color: #fff; }
    .ai-drawer__title { font-weight: 700; font-size: 0.95rem; margin: 0; }
    .ai-drawer__msgs { padding: 0.85rem; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 0.6rem; min-height: 12rem; max-height: 22rem; }
    .ai-msg { padding: 0.6rem 0.8rem; border-radius: 10px; font-size: 0.88rem; line-height: 1.4; max-width: 90%; }
    .ai-msg--ai { background: #F4EDE3; color: #14181F; align-self: flex-start; }
    .ai-msg--user { background: #14181F; color: #fff; align-self: flex-end; }
    .ai-confirm-box { background: #fff7ed; border: 1px solid #f26a2e; border-radius: 10px; padding: 0.65rem; display: grid; gap: 0.45rem; font-size: 0.84rem; }
    .ai-drawer__foot { padding: 0.7rem; border-top: 1px solid var(--border, #e2d9cd); display: flex; gap: 0.4rem; align-items: center; }
    .ai-drawer__foot input { flex: 1; min-width: 0; }
  `;
  document.head.appendChild(style);

  const fab = document.createElement("button");
  fab.id = "ai-voice-launcher";
  fab.type = "button";
  fab.className = "btn btn-primary ai-fab";
  fab.textContent = "Talk to AI";

  const drawer = document.createElement("section");
  drawer.className = "ai-drawer";
  drawer.hidden = true;
  drawer.setAttribute("aria-label", "CreatorOS Voice Assistant");
  drawer.innerHTML = `
    <div class="ai-drawer__head">
      <p class="ai-drawer__title">Voice Assistant (${user.role === "seller" ? "Brand" : "Creator"})</p>
      <div class="toolbar">
        <button type="button" class="btn btn-secondary btn-sm" id="ai-speak-toggle" title="Toggle spoken replies">Voice: ON</button>
        <button type="button" class="btn btn-secondary btn-sm" id="ai-close-btn" aria-label="Close AI">×</button>
      </div>
    </div>
    <div class="ai-drawer__msgs" id="ai-chat-msgs"></div>
    <form class="ai-drawer__foot" id="ai-chat-form">
      <button type="button" class="btn btn-secondary btn-sm" id="ai-mic-btn" title="Speak to AI">Mic</button>
      <input class="input" id="ai-chat-input" type="text" placeholder="Ask or give a command..." autocomplete="off">
      <button type="submit" class="btn btn-primary btn-sm">Send</button>
    </form>
  `;

  document.body.append(fab, drawer);

  const msgs = drawer.querySelector("#ai-chat-msgs");
  const input = drawer.querySelector("#ai-chat-input");
  const micBtn = drawer.querySelector("#ai-mic-btn");
  const speakToggle = drawer.querySelector("#ai-speak-toggle");
  let speakReplies = true;

  function appendMsg(text, who) {
    const div = document.createElement("div");
    div.className = `ai-msg ai-msg--${who}`;
    div.textContent = text;
    msgs.appendChild(div);
    msgs.scrollTop = msgs.scrollHeight;
  }

  function speakText(text) {
    if (!speakReplies || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 1.02;
    window.speechSynthesis.speak(utter);
  }

  function appendConfirmation(action) {
    const box = document.createElement("div");
    box.className = "ai-confirm-box";
    const title = document.createElement("strong");
    title.textContent = `Confirm action: ${action.label}`;
    const bar = document.createElement("div");
    bar.className = "toolbar";
    const confirmBtn = document.createElement("button");
    confirmBtn.type = "button";
    confirmBtn.className = "btn btn-primary btn-sm";
    confirmBtn.textContent = "Confirm & Execute";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-secondary btn-sm";
    cancelBtn.textContent = "Cancel";

    confirmBtn.addEventListener("click", async () => {
      confirmBtn.disabled = true;
      cancelBtn.disabled = true;
      try {
        await api.post("/api/ai/voice-execute", {
          confirmed: true,
          action_type: action.action_type,
          params: action.params || {},
        });
        box.remove();
        const doneMsg = `Done: ${action.label}.`;
        appendMsg(doneMsg, "ai");
        speakText(doneMsg);
      } catch (err) {
        box.remove();
        appendMsg(err.message || "Action failed.", "ai");
      }
    });

    cancelBtn.addEventListener("click", () => {
      box.remove();
      appendMsg("Cancelled. No changes were made.", "ai");
    });

    bar.append(confirmBtn, cancelBtn);
    box.append(title, bar);
    msgs.appendChild(box);
    msgs.scrollTop = msgs.scrollHeight;
  }

  appendMsg(
    user.role === "seller"
      ? "Hi! I'm your Brand Voice Assistant. Ask me to generate content ideas or create a campaign — I always ask for confirmation first."
      : "Hi! I'm your Creator Voice Assistant. Ask me to pause automation, switch an Autopilot mode, or create a draft — I always ask for confirmation first.",
    "ai"
  );

  fab.addEventListener("click", () => {
    drawer.hidden = !drawer.hidden;
    if (!drawer.hidden) input.focus();
  });
  drawer.querySelector("#ai-close-btn").addEventListener("click", () => { drawer.hidden = true; });
  speakToggle.addEventListener("click", () => {
    speakReplies = !speakReplies;
    speakToggle.textContent = speakReplies ? "Voice: ON" : "Voice: OFF";
    if (!speakReplies && "speechSynthesis" in window) window.speechSynthesis.cancel();
  });

  async function sendMessage(text) {
    const trimmed = text.trim();
    if (!trimmed) return;
    appendMsg(trimmed, "user");
    input.value = "";
    try {
      const res = await api.post("/api/ai/voice-command", {
        message: trimmed,
        context_page: document.body.dataset.page || "workspace",
      });
      appendMsg(res.reply, "ai");
      speakText(res.reply);
      if (res.proposed_action && res.proposed_action.requires_confirmation) {
        appendConfirmation(res.proposed_action);
      }
    } catch (err) {
      appendMsg(err.message || "Could not reach AI right now.", "ai");
    }
  }

  drawer.querySelector("#ai-chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendMessage(input.value);
  });

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    micBtn.disabled = true;
    micBtn.title = "Voice input not supported in this browser";
  } else {
    const rec = new SpeechRec();
    rec.lang = "en-US";
    rec.interimResults = false;
    rec.onresult = (event) => {
      const transcript = event.results?.[0]?.[0]?.transcript || "";
      if (transcript) sendMessage(transcript);
    };
    rec.onend = () => { micBtn.textContent = "Mic"; micBtn.disabled = false; };
    rec.onerror = () => { micBtn.textContent = "Mic"; micBtn.disabled = false; };
    micBtn.addEventListener("click", () => {
      micBtn.textContent = "Listening...";
      micBtn.disabled = true;
      rec.start();
    });
  }
}
