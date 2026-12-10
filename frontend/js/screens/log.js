// A simple typed food log. Nothing is calculated from it.
import { api } from "../api.js";
import { el, field, select } from "../dom.js";
import { t } from "../i18n.js";

const MEALS = ["breakfast", "lunch", "snack", "dinner", "other"];

// Today where the person is, as the date input wants it.
function today() {
  const now = new Date();
  return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export async function render(root, context) {
  const { signal } = context;
  const list = el("div");
  const error = el("p", { class: "error", role: "alert" });
  const text = el("input", { type: "text", name: "text", maxlength: 200, required: true });
  const add = el("button", { type: "submit" }, t("log.add"));
  const form = el("form", {},
    field(t("log.date"), el("input", { type: "date", name: "logged_on", value: today(),
      required: true })),
    field(t("log.meal"), select("meal", MEALS.map((m) => [m, t(`meal.${m}`)]), "breakfast")),
    field(t("log.text"), text),
    error,
    el("div", { class: "actions" }, add));

  async function refresh() {
    const entries = await api("/api/food-log", { signal });
    let date = null;
    const rows = entries.flatMap((entry) => {
      const heading = entry.logged_on === date ? null : el("h2", {}, entry.logged_on);
      date = entry.logged_on;
      const label = `${t(`meal.${entry.meal}`)}: ${entry.text}`;
      const remove = el("button", { type: "button", class: "small",
        "aria-label": t("log.delete_named", { entry: label }) }, t("log.delete"));
      remove.addEventListener("click", () => act(remove,
        () => api(`/api/food-log/${entry.id}`, { method: "DELETE", signal })));
      return [heading, el("div", { class: "entry" }, el("span", {}, label), remove)];
    });
    list.replaceChildren(...(rows.length ? rows.filter(Boolean) : [el("p", {}, t("log.empty"))]));
  }

  async function act(button, change) {
    button.disabled = true;
    error.textContent = "";
    try {
      await change();
      await refresh();
      return true;
    } catch (failure) {
      if (!signal.aborted) error.textContent = failure.message;
      return false;
    } finally {
      button.disabled = false;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    if (await act(add, () => api("/api/food-log", { method: "POST", body, signal }))) {
      text.value = "";
    }
  });

  root.append(el("h1", {}, t("log.title")), form, list);
  await refresh();
}
