// toast.js: small success, error and info messages shown in the corner of the screen.
// Usage: showToast("Saved.", "success");

let region = null;

const LABELS = { success: "Success: ", error: "Error: ", info: "Note: " };

function getRegion() {
  if (!region) {
    region = document.createElement("div");
    region.className = "toast-region";
    document.body.appendChild(region);
  }
  return region;
}

export function showToast(message, type = "info", duration = 6000) {
  const kind = LABELS[type] ? type : "info";

  const toast = document.createElement("div");
  toast.className = `toast toast--${kind}`;
  // Errors are announced immediately by screen readers, other messages politely.
  toast.setAttribute("role", kind === "error" ? "alert" : "status");

  const text = document.createElement("p");
  text.className = "toast__text";
  const label = document.createElement("span");
  label.className = "visually-hidden";
  label.textContent = LABELS[kind];
  text.append(label, document.createTextNode(message));

  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast__close";
  close.textContent = "Close";
  close.addEventListener("click", () => toast.remove());

  toast.append(text, close);
  getRegion().appendChild(toast);

  if (duration > 0) {
    setTimeout(() => toast.remove(), duration);
  }
  return toast;
}
