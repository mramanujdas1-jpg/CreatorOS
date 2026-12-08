import { api } from "./api.js";

export function extractHeyOsCommand(transcript) {
  const text = String(transcript || "").trim();
  const match = /\bhey[\s,.-]+os\b/i.exec(text);
  if (!match) return { wakeDetected: false, command: "" };
  const command = text.slice(match.index + match[0].length).replace(/^[\s,.:;!?-]+/, "").trim();
  return { wakeDetected: true, command };
}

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
  const voiceStart = document.getElementById("agent-voice-start");
  const voiceWake = document.getElementById("agent-voice-wake");
  const voiceStop = document.getElementById("agent-voice-stop");
  const voiceMute = document.getElementById("agent-voice-mute");
  const voiceLanguage = document.getElementById("agent-voice-language");
  const voiceState = document.querySelector(".agent-voice-state");
  const voiceTranscript = document.getElementById("agent-voice-transcript");
  if (!list || !thread || !form) return;

  let activeConversationId = null;
  let busy = false;
  let recognition = null;
  let handsFreeEnabled = false;
  let wakeAwaitingCommand = false;
  let voiceRequestInFlight = false;
  let speechMuted = false;
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const speechOutputAvailable = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
  const secureSpeechContext = window.isSecureContext || ["localhost", "127.0.0.1"].includes(window.location?.hostname);
  const speechInputAvailable = typeof SpeechRecognition === "function" && secureSpeechContext;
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

  function setVoiceState(state = "idle") {
    if (!voiceState) return;
    voiceState.dataset.state = state;
    voiceState.setAttribute("aria-label", `Voice ${state}`);
  }

  function showVoiceTranscript(text) {
    if (!voiceTranscript) return;
    voiceTranscript.textContent = text ? `Transcript: ${text}` : "";
    voiceTranscript.hidden = !text;
  }

  function setBusy(value) {
    busy = value;
    form.querySelector("button[type='submit']").disabled = value;
    input.disabled = value;
    voiceStart.disabled = value || !speechInputAvailable;
    voiceWake.disabled = value || !speechInputAvailable;
  }

  function speak(text) {
    if (!speechOutputAvailable || speechMuted || !String(text || "").trim()) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(String(text).slice(0, 1400));
    utterance.lang = voiceLanguage.value || "en-IN";
    const voices = window.speechSynthesis.getVoices();
    utterance.voice = voices.find((voice) => voice.lang.toLowerCase() === utterance.lang.toLowerCase())
      || voices.find((voice) => voice.lang.toLowerCase().startsWith(utterance.lang.slice(0, 2).toLowerCase()))
      || null;
    utterance.onstart = () => setVoiceState("speaking");
    utterance.onend = () => setVoiceState(handsFreeEnabled ? "listening" : "idle");
    utterance.onerror = () => {
      setVoiceState(handsFreeEnabled ? "listening" : "idle");
      setStatus("Speech playback failed. The response remains available as text.", true);
    };
    window.speechSynthesis.speak(utterance);
  }

  async function sendMessage(message, inputMode = "text") {
    const cleanMessage = String(message || "").trim();
    if (busy || !cleanMessage) return false;
    setBusy(true);
    setStatus(inputMode === "speech_transcript" ? "Understanding your spoken request and preparing a plan…" : "Understanding your request and preparing a plan…");
    try {
      const body = { message: cleanMessage, input_mode: inputMode };
      const conversation = activeConversationId
        ? await api.post(`/api/agent/conversations/${activeConversationId}/messages`, body)
        : await api.post("/api/agent/conversations", body);
      input.value = "";
      renderConversation(conversation);
      setStatus("Review the plan. Nothing runs until you approve a step.");
      const latestAssistantMessage = [...conversation.messages].reverse().find((row) => row.role === "assistant");
      if (latestAssistantMessage) speak(latestAssistantMessage.content);
      return true;
    } catch (error) {
      setStatus(error.message, true);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function startRecognition(mode) {
    if (!speechInputAvailable || busy || voiceRequestInFlight) return;
    if (recognition) {
      try { recognition.abort(); } catch { /* recognition may have stopped already */ }
      recognition = null;
    }
    const instance = new SpeechRecognition();
    recognition = instance;
    instance.lang = voiceLanguage.value || "en-IN";
    instance.continuous = mode === "wake";
    instance.interimResults = false;
    instance.onstart = () => {
      setVoiceState("listening");
      setStatus(mode === "wake" ? "Listening for “Hey OS”. Say the wake phrase, then your request." : "Listening. Speak your request, then wait for the transcript.");
    };
    instance.onresult = (event) => {
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (!result.isFinal) continue;
        const transcript = result[0]?.transcript?.trim();
        if (!transcript) continue;
        if (mode === "push") {
          showVoiceTranscript(transcript);
          instance.stop();
          voiceRequestInFlight = true;
          sendMessage(transcript, "speech_transcript").finally(() => {
            voiceRequestInFlight = false;
            setVoiceState(handsFreeEnabled ? "listening" : "idle");
            if (handsFreeEnabled) window.setTimeout(() => startRecognition("wake"), 300);
          });
          return;
        }
        if (wakeAwaitingCommand) {
          showVoiceTranscript(transcript);
          wakeAwaitingCommand = false;
          instance.stop();
          voiceRequestInFlight = true;
          sendMessage(transcript, "speech_transcript").finally(() => {
            voiceRequestInFlight = false;
            if (handsFreeEnabled) window.setTimeout(() => startRecognition("wake"), 300);
          });
          return;
        }
        const wake = extractHeyOsCommand(transcript);
        if (!wake.wakeDetected) continue;
        if (wake.command) {
          showVoiceTranscript(wake.command);
          instance.stop();
          voiceRequestInFlight = true;
          sendMessage(wake.command, "speech_transcript").finally(() => {
            voiceRequestInFlight = false;
            if (handsFreeEnabled) window.setTimeout(() => startRecognition("wake"), 300);
          });
          return;
        }
        wakeAwaitingCommand = true;
        showVoiceTranscript("Hey OS — waiting for your request.");
        setStatus("Wake phrase heard. Listening for your request…");
      }
    };
    instance.onerror = (event) => {
      if (event.error === "aborted") return;
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        handsFreeEnabled = false;
        wakeAwaitingCommand = false;
        voiceWake.setAttribute("aria-pressed", "false");
        voiceWake.textContent = "Enable “Hey OS”";
        setStatus("Microphone or browser speech permission was denied. You can still use text.", true);
      } else if (event.error === "network") {
        if (mode === "wake") {
          handsFreeEnabled = false;
          voiceWake.setAttribute("aria-pressed", "false");
          voiceWake.textContent = "Enable “Hey OS”";
        }
        setStatus("The browser speech service could not be reached. Use text or try voice again.", true);
      } else if (event.error !== "no-speech") {
        if (mode === "wake") {
          handsFreeEnabled = false;
          voiceWake.setAttribute("aria-pressed", "false");
          voiceWake.textContent = "Enable “Hey OS”";
        }
        setStatus("Voice input stopped unexpectedly. You can still use text.", true);
      }
      setVoiceState("idle");
    };
    instance.onend = () => {
      if (recognition === instance) recognition = null;
      if (mode === "wake" && handsFreeEnabled && !busy && !voiceRequestInFlight) {
        window.setTimeout(() => startRecognition("wake"), 350);
      } else if (!voiceRequestInFlight && !busy && !handsFreeEnabled) {
        setVoiceState("idle");
      }
    };
    try {
      instance.start();
    } catch {
      recognition = null;
      handsFreeEnabled = false;
      wakeAwaitingCommand = false;
      voiceWake.setAttribute("aria-pressed", "false");
      voiceWake.textContent = "Enable “Hey OS”";
      setVoiceState("idle");
      setStatus("The browser could not start voice input. Check microphone permission or use text.", true);
    }
  }

  voiceStart.disabled = !speechInputAvailable;
  voiceWake.disabled = !speechInputAvailable;
  voiceMute.disabled = !speechOutputAvailable;
  if (!speechInputAvailable) {
    const reason = !secureSpeechContext
      ? "Voice input requires HTTPS or localhost. Text input remains available."
      : "Speech recognition is not supported in this browser. Text input remains available.";
    voiceStart.title = reason;
    voiceWake.title = voiceStart.title;
    setStatus(reason, true);
  }
  if (!speechOutputAvailable) voiceMute.title = "Speech playback is not supported in this browser.";
  voiceStart.addEventListener("click", () => {
    if (!speechInputAvailable || busy) return;
    if (handsFreeEnabled) {
      handsFreeEnabled = false;
      wakeAwaitingCommand = false;
      voiceWake.setAttribute("aria-pressed", "false");
      voiceWake.textContent = "Enable “Hey OS”";
    }
    startRecognition("push");
  });
  voiceWake.addEventListener("click", () => {
    if (!speechInputAvailable || busy) return;
    handsFreeEnabled = !handsFreeEnabled;
    wakeAwaitingCommand = false;
    voiceWake.setAttribute("aria-pressed", String(handsFreeEnabled));
    voiceWake.textContent = handsFreeEnabled ? "Disable “Hey OS”" : "Enable “Hey OS”";
    if (handsFreeEnabled) startRecognition("wake");
    else {
      if (recognition) recognition.stop();
      setVoiceState("idle");
      setStatus("Wake phrase listening is off.");
    }
  });
  voiceStop.addEventListener("click", () => {
    handsFreeEnabled = false;
    wakeAwaitingCommand = false;
    voiceWake.setAttribute("aria-pressed", "false");
    voiceWake.textContent = "Enable “Hey OS”";
    if (recognition) {
      try { recognition.abort(); } catch { /* recognition may have stopped already */ }
      recognition = null;
    }
    if (speechOutputAvailable) window.speechSynthesis.cancel();
    setVoiceState("idle");
    setStatus("Voice input and speech stopped.");
  });
  voiceMute.addEventListener("click", () => {
    speechMuted = !speechMuted;
    voiceMute.setAttribute("aria-pressed", String(speechMuted));
    voiceMute.textContent = speechMuted ? "Unmute speech" : "Mute speech";
    if (speechMuted && speechOutputAvailable) window.speechSynthesis.cancel();
    setStatus(speechMuted ? "Spoken responses muted. Text remains available." : "Spoken responses unmuted.");
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && (handsFreeEnabled || recognition)) {
      const wasHandsFree = handsFreeEnabled;
      handsFreeEnabled = false;
      wakeAwaitingCommand = false;
      voiceWake.setAttribute("aria-pressed", "false");
      voiceWake.textContent = "Enable “Hey OS”";
      if (recognition) {
        try { recognition.abort(); } catch { /* recognition may have stopped already */ }
        recognition = null;
      }
      if (speechOutputAvailable) window.speechSynthesis.cancel();
      setVoiceState("idle");
      setStatus(wasHandsFree
        ? "Wake phrase listening stopped because this page is no longer visible."
        : "Voice input stopped because this page is no longer visible.");
    }
  });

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
    if (task.tool_name === "generate_video_with_veo") {
      const prices = {
        "veo-3.1-fast-generate-001": { "720p": 0.10, "1080p": 0.12 },
        "veo-3.1-generate-001": { "720p": 0.40, "1080p": 0.40, "4k": 0.60 },
      };
      const estimate = prices[task.arguments?.model]?.[task.arguments?.resolution];
      item.append(el("p", "agent-task__tool", Number.isFinite(estimate)
        ? `Paid Google Veo 3.1 generation · estimated provider list price US$${estimate.toFixed(2)} for one video. Check project billing before approval.`
        : "Paid Google Veo 3.1 generation. Verify the estimated cost before approval."));
    }
    if (task.retry_count > 0) item.append(el("p", "agent-task__tool", `Manual retries used: ${task.retry_count} of 3`));
    if (task.status === "pending_approval") {
      const actions = el("div", "agent-task__actions");
      const approve = el("button", "btn btn-primary btn-sm", "Approve and run");
      approve.type = "button";
      approve.addEventListener("click", async () => {
        const paidVeo = task.tool_name === "generate_video_with_veo";
        const prices = {
          "veo-3.1-fast-generate-001": { "720p": 0.10, "1080p": 0.12 },
          "veo-3.1-generate-001": { "720p": 0.40, "1080p": 0.40, "4k": 0.60 },
        };
        const estimate = prices[task.arguments?.model]?.[task.arguments?.resolution];
        const veoDetails = paidVeo
          ? `\n\n${task.arguments?.model} · ${task.arguments?.resolution} · ${task.arguments?.aspect_ratio} · ${task.arguments?.duration_seconds}s` +
            (Number.isFinite(estimate) ? `\nEstimated provider list price: US$${estimate.toFixed(2)} for one video.` : "\nReview the estimated price shown on the task card.")
          : "";
        const confirmation = paidVeo
          ? `This approval queues one paid Google Veo 3.1 generation. The listed price is an estimate; actual project billing may differ. No automatic paid retry will occur.${veoDetails}\n\n${task.title}`
          : `Approve this step?\n\n${task.title}`;
        if (!window.confirm(confirmation)) return;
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
      const task = conversation.plans.flatMap((plan) => plan.tasks).find((row) => row.id === taskId);
      if (approved && task?.status === "completed" && task.result) {
        if (task.result.record_type === "veo_generation" && task.result.status === "queued") {
          speak(`Video generation request queued. Check its actual status in the video editor.`);
        } else {
          speak(`Task completed. Verified ${task.result.record_type}${task.result.title ? `: ${task.result.title}` : ""}.`);
        }
      } else if (approved && task?.status === "failed") {
        speak(`Task failed. ${task.error || "The saved result could not be verified."}`);
      } else if (!approved) {
        speak("The proposed task was declined.");
      }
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
    await sendMessage(input.value, "text");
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
