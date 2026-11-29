// workflow-tabs.js: switches between the automation workflows on the home page.
// Markup: [data-flow-tabs] holds buttons with role="tab" and aria-controls pointing at panels.
export function initWorkflowTabs() {
  document.querySelectorAll("[data-flow-tabs]").forEach((root) => {
    const tabs = Array.from(root.querySelectorAll('[role="tab"]'));
    const panels = tabs.map((tab) => document.getElementById(tab.getAttribute("aria-controls")));

    function select(index, moveFocus) {
      tabs.forEach((tab, i) => {
        tab.setAttribute("aria-selected", String(i === index));
        tab.tabIndex = i === index ? 0 : -1;
        panels[i].hidden = i !== index;
      });
      if (moveFocus) tabs[index].focus();
    }

    tabs.forEach((tab, i) => {
      tab.addEventListener("click", () => select(i, false));
      tab.addEventListener("keydown", (event) => {
        if (event.key === "ArrowRight") select((i + 1) % tabs.length, true);
        if (event.key === "ArrowLeft") select((i - 1 + tabs.length) % tabs.length, true);
      });
    });
  });
}
