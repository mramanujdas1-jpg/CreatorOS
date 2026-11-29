// mobile-menu.js: opens and closes menus on small screens.
// A button with data-menu-toggle="some-id" controls the element with id="some-id".
// Used by the public header (#site-nav) and the app sidebar (#sidebar).

export function initMobileMenus() {
  const toggles = document.querySelectorAll("[data-menu-toggle]");

  toggles.forEach((toggle) => {
    const target = document.getElementById(toggle.dataset.menuToggle);
    if (!target) return;

    function setOpen(open) {
      target.classList.toggle("is-open", open);
      toggle.setAttribute("aria-expanded", String(open));
      document.body.classList.toggle("has-open-menu", open);
    }

    toggle.addEventListener("click", () => {
      setOpen(!target.classList.contains("is-open"));
    });

    // Close after choosing a link.
    target.addEventListener("click", (event) => {
      if (event.target.closest("a")) setOpen(false);
    });

    // Close with the Escape key and return focus to the button.
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && target.classList.contains("is-open")) {
        setOpen(false);
        toggle.focus();
      }
    });

    // Close when the dark backdrop is clicked (app pages only).
    document.querySelectorAll("[data-menu-scrim]").forEach((scrim) => {
      scrim.addEventListener("click", () => setOpen(false));
    });
  });
}
