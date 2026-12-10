// Which screen is shown, and who is signed in. Nothing about the person is kept in the browser.
import { api, request, setAccount, whenSignedOut } from "./api.js";
import { el } from "./dom.js";
import { getLanguage, setLanguage, t } from "./i18n.js";
import * as auth from "./screens/auth.js";
import * as chat from "./screens/chat.js";
import * as log from "./screens/log.js";
import * as plan from "./screens/plan.js";
import * as targets from "./screens/targets.js";
import * as wizard from "./screens/wizard.js";

const main = document.getElementById("main");
const nav = document.getElementById("nav");
const logout = document.getElementById("logout");
const langButton = document.getElementById("lang");

const SCREENS = { targets, plan, chat, log, profile: wizard };
// saved: the profile kept on the server, read again for every screen; savedKey: its version
const state = { account: null, saved: null, savedKey: "" };
let leaving = new AbortController();
// Tells this site's other tabs that someone signed in or out.
const tabs = new BroadcastChannel("account");
tabs.onmessage = () => location.reload();

function use(account) {
  state.account = account;
  setAccount(account?.id ?? null);
}

async function loadProfile() {
  try {
    const response = await request("/api/profile");
    state.savedKey = response.headers.get("ETag") ?? "";
    state.saved = await response.json();
  } catch (error) {
    if (error.status !== 404) throw error;
    state.saved = null;
    state.savedKey = "";
  }
}

function route() {
  const name = location.hash.replace("#/", "");
  return Object.hasOwn(SCREENS, name) ? name : null;
}

function go(name) {
  if (route() === name) show();
  else location.hash = `#/${name}`;
}

function chrome() {
  for (const node of document.querySelectorAll("[data-i18n]")) {
    node.textContent = t(node.dataset.i18n);
  }
  langButton.textContent = getLanguage() === "en" ? "हिन्दी" : "English";
  langButton.setAttribute("lang", getLanguage() === "en" ? "hi" : "en");
  nav.hidden = logout.hidden = !state.account;
  nav.setAttribute("aria-label", t("nav.label"));
  nav.replaceChildren(...Object.keys(SCREENS).map((name) => el("a", {
    href: `#/${name}`,
    "aria-current": route() === name ? "page" : null,
  }, t(`nav.${name}`))));
}

async function show() {
  leaving.abort(); // stop whatever the old screen was waiting for
  leaving = new AbortController();
  const { signal } = leaving;
  const name = route();
  chrome();
  const root = el("div");
  main.replaceChildren(root);
  if (getLanguage() === "hi") root.append(el("p", { class: "hint" }, t("lang.pending")));
  const screen = state.account ? SCREENS[name] : auth;
  try {
    if (state.account) {
      await loadProfile();
      if (signal.aborted) return;
      if (!name) {
        go(state.saved ? "targets" : "profile");
        return;
      }
    }
    await screen.render(root, { state, go, signal, signedIn });
  } catch (error) {
    if (signal.aborted) return;
    root.append(el("p", { class: "error", role: "alert" }, error.message));
  }
}

function signedIn(account) {
  use(account);
  tabs.postMessage("changed");
  history.replaceState(null, "", location.pathname);
  show();
}

function signedOut() {
  use(null);
  state.saved = null;
  state.savedKey = "";
  history.replaceState(null, "", location.pathname);
  show();
}

whenSignedOut(signedOut);
window.addEventListener("hashchange", () => {
  main.focus();
  show();
});
// Coming back to a tab: check it still shows the signed-in person.
document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible" || !state.account) return;
  try {
    await api("/api/auth/me");
  } catch (error) {
    if (error.status === 401) signedOut(); // /api/auth paths do not do this by themselves
  }
});
// The skip link must not change the route.
document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});
langButton.addEventListener("click", () => {
  setLanguage(getLanguage() === "en" ? "hi" : "en");
  show();
});
logout.addEventListener("click", async () => {
  logout.disabled = true;
  try {
    await api("/api/auth/logout", { method: "POST" });
    tabs.postMessage("changed");
    signedOut();
  } catch (error) {
    main.prepend(el("p", { class: "error", role: "alert" }, error.message));
  } finally {
    logout.disabled = false;
  }
});

async function start() {
  setLanguage(getLanguage());
  try {
    use(await api("/api/auth/me"));
  } catch (error) {
    if (error.status !== 401) {
      main.replaceChildren(el("p", { class: "error", role: "alert" }, error.message));
      return;
    }
  }
  show();
}

start();
