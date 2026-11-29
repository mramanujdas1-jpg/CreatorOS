// clerk.js: loads Clerk, the service that handles sign-up and sign-in (email, phone code, username, Google).
// The page only ever receives Clerk's public publishable key from our API. Passwords never reach our code.

import { API_BASE_URL } from "./config.js";

let clerkPromise = null;

export class ClerkNotConfigured extends Error {}

// A publishable key is "pk_test_" plus base64 of the Clerk domain. The Clerk script lives on that domain.
function clerkDomain(key) {
  try { return atob(key.split("_")[2]).replace(/\$$/, ""); } catch { return ""; }
}

function loadScript(src, dataset = {}) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.async = true;
    script.crossOrigin = "anonymous";
    Object.assign(script.dataset, dataset);
    script.src = src;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Could not load the sign-in service. Check your internet connection."));
    document.head.appendChild(script);
  });
}

export function loadClerk() {
  if (!clerkPromise) {
    clerkPromise = (async () => {
      let key = "";
      try {
        const response = await fetch(`${API_BASE_URL}/api/config/public`);
        key = (await response.json()).clerkPublishableKey || "";
      } catch {
        throw new Error("Cannot reach the server. Check that the backend is running.");
      }
      const domain = clerkDomain(key);
      if (!domain) {
        throw new ClerkNotConfigured("Sign-in is not set up yet. Add CLERK_PUBLISHABLE_KEY to the .env file and restart the backend (see documentation/clerk_setup.md).");
      }
      await Promise.all([
        loadScript(`https://${domain}/npm/@clerk/clerk-js@6/dist/clerk.browser.js`, { clerkPublishableKey: key }),
        loadScript(`https://${domain}/npm/@clerk/ui@1/dist/ui.browser.js`),
      ]);
      await window.Clerk.load({
        ui: {
          ClerkUI: window.__internal_ClerkUICtor,
        },
        appearance: {
          variables: {
            colorPrimary: "#F26A2E", colorTextOnPrimaryBackground: "#16191F", colorText: "#16191F",
            colorBackground: "#FFFFFF", fontFamily: "Instrument Sans, system-ui, sans-serif", borderRadius: "0.5rem",
          },
        },
      });
      return window.Clerk;
    })();
  }
  return clerkPromise;
}

// The short-lived session token the API checks. Returns null when nobody is signed in.
export async function getToken() {
  const clerk = await loadClerk();
  return clerk.session ? clerk.session.getToken() : null;
}
