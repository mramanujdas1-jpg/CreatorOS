// tour-demo.js: small interactive demos on the home page (sample data only) and gentle scroll reveals.

const MODE_TEXT = {
  manual: "Manual: CreatorOS only sorts and summarizes. You write and send every reply.",
  copilot: "Copilot: CreatorOS suggests replies in your style. Nothing is sent until you approve it.",
  controlled: "Controlled automation: only the categories you allow can be answered automatically. Personal and sensitive chats always stay manual.",
};

function initReveal() {
  const items = document.querySelectorAll(".reveal");
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!items.length || reduce || !("IntersectionObserver" in window)) {
    items.forEach((item) => item.classList.add("is-visible"));
    return;
  }
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) { entry.target.classList.add("is-visible"); observer.unobserve(entry.target); }
    });
  }, { threshold: 0.12 });
  items.forEach((item) => observer.observe(item));
}

function initStudioDemo() {
  const timeline = document.querySelector("[data-timeline]");
  if (!timeline) return;
  const label = document.querySelector("[data-time]");
  const DURATION = 48; // seconds in the sample clip

  function setPosition(fraction) {
    const t = Math.min(1, Math.max(0, fraction));
    const seconds = Math.round(t * DURATION);
    timeline.style.setProperty("--t", String(t));
    timeline.setAttribute("aria-valuenow", String(seconds));
    label.textContent = `00:${String(seconds).padStart(2, "0")} / 00:${DURATION}`;
  }
  const fromPointer = (event) => {
    const box = timeline.getBoundingClientRect();
    setPosition((event.clientX - box.left) / box.width);
  };
  timeline.addEventListener("pointerdown", (event) => { timeline.setPointerCapture(event.pointerId); fromPointer(event); });
  timeline.addEventListener("pointermove", (event) => { if (timeline.hasPointerCapture(event.pointerId)) fromPointer(event); });
  timeline.addEventListener("keydown", (event) => {
    const now = Number(timeline.getAttribute("aria-valuenow"));
    if (event.key === "ArrowRight") setPosition((now + 1) / DURATION);
    if (event.key === "ArrowLeft") setPosition((now - 1) / DURATION);
  });

  const preview = document.querySelector("[data-preview]");
  const buttons = document.querySelectorAll("[data-ratio-btn]");
  buttons.forEach((button) => button.addEventListener("click", () => {
    preview.dataset.ratio = button.dataset.ratioBtn;
    buttons.forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
  }));
}

function initInboxDemo() {
  const buttons = document.querySelectorAll("[data-mode]");
  const text = document.querySelector("[data-mode-text]");
  const suggest = document.querySelector("[data-suggest]");
  if (!buttons.length) return;
  function select(mode) {
    buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.mode === mode)));
    text.textContent = MODE_TEXT[mode];
    suggest.hidden = mode === "manual";
  }
  buttons.forEach((button) => button.addEventListener("click", () => select(button.dataset.mode)));
  select("copilot");
}

export function initTourDemos() {
  document.documentElement.classList.add("js");
  initReveal();
  initStudioDemo();
  initInboxDemo();
}
