// config.js: values that differ between environments. Only non-secret values belong here.
// Never put API keys, OAuth secrets or database passwords in any frontend file.

// Contact details shown in the footer and on the legal pages.
// Leave a value empty to hide it. Both must be filled in before launch.
export const CONTACT = {
  email: "",
  phone: "",
};

// Address of the CreatorOS API. Uses localhost:8000 in local dev and Render in production.
const isLocalHost =
  typeof window !== "undefined" &&
  (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1");

export const API_BASE_URL = (
  isLocalHost ? "http://localhost:8000" : "https://creatoros-7wyv.onrender.com"
).replace(/\/+$/, "");
