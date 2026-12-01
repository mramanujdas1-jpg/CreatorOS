// api.js: the only place that talks to the backend. Every other file uses api.get / api.post.
// Every request carries Clerk's session token in the Authorization header. The API checks it on every call.

import { API_BASE_URL } from "./config.js";
import { getToken } from "./clerk.js";

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status; // 0 means the server could not be reached
  }
}

function messageFrom(body, status) {
  if (body && typeof body.detail === "string") return body.detail;
  if (body && Array.isArray(body.detail)) return "Check the details you entered and try again.";
  if (status === 0) return "Cannot reach the server. Check your connection and try again.";
  return "Something went wrong. Try again.";
}

export async function apiRequest(path, { method = "GET", body } = {}) {
  const isFormData = typeof FormData !== "undefined" && body instanceof FormData;
  const headers = body && !isFormData ? { "Content-Type": "application/json" } : {};
  try {
    const token = await getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  } catch { /* not signed in or Clerk unavailable: the API will answer 401 */ }
  let response;
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  try {
    response = await fetch(`${API_BASE_URL}${normalizedPath}`, {
      method,
      headers,
      body: body ? (isFormData ? body : JSON.stringify(body)) : undefined,
    });
  } catch {
    throw new ApiError(messageFrom(null, 0), 0);
  }
  let data = null;
  if (response.status !== 204) {
    try { data = await response.json(); } catch { /* the response had no JSON body */ }
  }
  if (!response.ok) throw new ApiError(messageFrom(data, response.status), response.status);
  return data;
}

export const api = {
  get: (path) => apiRequest(path),
  post: (path, body) => apiRequest(path, { method: "POST", body }),
  patch: (path, body) => apiRequest(path, { method: "PATCH", body }),
  put: (path, body) => apiRequest(path, { method: "PUT", body }),
  delete: (path) => apiRequest(path, { method: "DELETE" }),
  upload: (path, formData) => apiRequest(path, { method: "POST", body: formData }),
};
