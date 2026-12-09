import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { extractHeyOsCommand } from "../js/agent-workspace.js";

const aiPage = readFileSync(fileURLToPath(new URL("../pages/ai-agent.html", import.meta.url)), "utf8");
const mainScript = readFileSync(fileURLToPath(new URL("../js/main.js", import.meta.url)), "utf8");
const videoPage = readFileSync(fileURLToPath(new URL("../pages/video-editor.html", import.meta.url)), "utf8");
const videoScript = readFileSync(fileURLToPath(new URL("../js/video-editor.js", import.meta.url)), "utf8");

test("AI Workspace exposes Hey OS voice controls before the conversation content", () => {
  const voicePanelAt = aiPage.indexOf("id=\"agent-voice-heading\"");
  const emptyPanelAt = aiPage.indexOf("id=\"agent-empty\"");
  assert.ok(voicePanelAt >= 0 && voicePanelAt < emptyPanelAt);
  assert.match(aiPage, /id="agent-voice-start"[\s\S]*?agent-voice-mic/);
  assert.match(aiPage, /id="agent-voice-transcript"/);
  assert.match(aiPage, /Typed requests use Gemini\. Hey OS speech transcripts use Groq\./);
  assert.match(mainScript, /dataset\.page === "ai-agent"[\s\S]*?initAgentWorkspace\(user\)/);
});

test("extracts a command spoken after the Hey OS wake phrase", () => {
  assert.deepEqual(extractHeyOsCommand("Hey OS, create an Instagram draft"), {
    wakeDetected: true,
    command: "create an Instagram draft",
  });
});

test("recognizes a wake phrase without a command yet", () => {
  assert.deepEqual(extractHeyOsCommand("hey os"), { wakeDetected: true, command: "" });
});

test("does not treat an unrelated utterance as a wake command", () => {
  assert.deepEqual(extractHeyOsCommand("Please create an Instagram draft"), {
    wakeDetected: false,
    command: "",
  });
});

test("Video Editor exposes Veo text/image generation, cost and job controls in its AI tab", () => {
  assert.match(videoPage, /AI Assistant · Veo/);
  assert.match(videoPage, /id="veo-generator"[\s\S]*?id="veo-prompt"/);
  assert.match(videoPage, /id="veo-source-image"[\s\S]*?Text-to-video/);
  assert.match(videoPage, /veo-3\.1-fast-generate-001/);
  assert.match(videoPage, /veo-3\.1-generate-001/);
  assert.match(videoPage, /id="veo-price-estimate"/);
  assert.match(videoPage, /id="veo-generation-jobs"/);
  assert.match(videoScript, /Waiting for the background worker/);
  assert.match(videoScript, /Cancel queued request/);
  assert.match(videoScript, /Download MP4/);
  assert.match(videoScript, /Add to timeline/);
});
