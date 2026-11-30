// clerk.js: loads Clerk, the service that handles sign-up and sign-in (email, phone code, username, Google).
// The page only ever receives Clerk's public publishable key from our API. Passwords never reach our code.

import { API_BASE_URL } from "./config.js";

const JS_VERSION = "6";
const UI_VERSION = "1";
let clerkPromise = null;

function addScript(src, publishableKey) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.async = true;
    script.crossOrigin = "anonymous";
    if (publishableKey) script.dataset.clerkPublishableKey = publishableKey;
    script.src = src;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Could not load the sign-in service. Check your internet connection."));
    document.head.appendChild(script);
  });
}

export class ClerkNotConfigured extends Error {}

// A publishable key is "pk_test_" plus base64 of the Clerk domain. The Clerk script lives on that domain.
function clerkDomain(key) {
  try { return atob(key.split("_")[2]).replace(/\$$/, ""); } catch { return ""; }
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
      // Clerk's current setup (checked against their JavaScript quickstart): the UI bundle loads first, then the main script.
      // Old versions are refused by Clerk with "outdated version of Clerk", so recheck these numbers when Clerk releases a new major version.
      await addScript(`https://${domain}/npm/@clerk/ui@${UI_VERSION}/dist/ui.browser.js`);
      await addScript(`https://${domain}/npm/@clerk/clerk-js@${JS_VERSION}/dist/clerk.browser.js`, key);
      await window.Clerk.load({
        ui: { ClerkUI: window.__internal_ClerkUICtor },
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
