// Calls to the server. The session is an httpOnly cookie, so no token is handled here.
import { t } from "./i18n.js";

export class ApiError extends Error {
  constructor(status, message, fields = []) {
    super(message);
    this.status = status;
    this.fields = fields; // names of the fields the server rejected
  }
}

// Sent with every request, so that the server refuses a page showing another person's data.
let accountId = null;
export function setAccount(id) {
  accountId = id;
}

let onSignedOut = () => {};
export function whenSignedOut(handler) {
  onSignedOut = handler;
}

async function failure(response) {
  let detail;
  try {
    detail = (await response.json()).detail;
  } catch {
    detail = undefined;
  }
  if (Array.isArray(detail)) {
    const fields = detail.map((e) => e.loc.filter((part) => part !== "body").join(" "));
    const text = detail
      .map((e, i) => (fields[i] ? `${fields[i].replaceAll("_", " ")}: ${e.msg}` : e.msg))
      .join(". ");
    return new ApiError(response.status, text, fields);
  }
  return new ApiError(response.status, detail || t("error.server"));
}

// A raw response, for the streamed chat. Throws ApiError when the server refuses.
export async function request(path, { method = "GET", body, signal, headers = {} } = {}) {
  const sent = { ...headers };
  if (body !== undefined) sent["Content-Type"] = "application/json";
  if (accountId !== null) sent["X-Account"] = String(accountId);
  let response;
  try {
    response = await fetch(path, {
      method,
      signal,
      headers: sent,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0, t("error.network"));
  }
  if (response.ok) return response;
  // A 401 from the sign-in form itself is a wrong password, not an ended session.
  if (response.status === 401 && !path.startsWith("/api/auth/")) onSignedOut();
  throw await failure(response);
}

export async function api(path, options) {
  const response = await request(path, options);
  return response.status === 204 ? null : response.json();
}

// null instead of an error when there is nothing saved yet.
export async function apiOrNull(path, options) {
  try {
    return await api(path, options);
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }
}
