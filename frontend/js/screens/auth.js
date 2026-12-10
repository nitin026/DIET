// Sign in, or create an account after reading what is stored and where it goes.
import { api } from "../api.js";
import { el, field } from "../dom.js";
import { t } from "../i18n.js";

let creating = false;

export function render(root, context) {
  root.replaceChildren();
  const error = el("p", { class: "error", role: "alert" });
  const submit = el("button", { type: "submit" }, t(creating ? "auth.create" : "auth.signin"));
  const consent = el("section", { class: "card" },
    el("h2", {}, t("consent.title")),
    el("ul", {},
      ["consent.info", "consent.stored", "consent.groq", "consent.emergency"]
        .map((key) => el("li", {}, t(key)))),
    el("label", { class: "check" },
      el("input", { type: "checkbox", name: "consent", required: true }), t("consent.agree")));

  const form = el("form", {},
    field(t("auth.email"),
      el("input", { type: "email", name: "email", autocomplete: "email", required: true,
        maxlength: 254 })),
    field(t("auth.password"),
      el("input", { type: "password", name: "password", required: true, maxlength: 128,
        minlength: creating ? 8 : null,
        autocomplete: creating ? "new-password" : "current-password" }),
      creating ? t("auth.password_hint") : null),
    creating ? consent : null,
    error,
    el("div", { class: "actions" }, submit));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const body = { email: data.get("email"), password: data.get("password") };
    if (creating) body.consent = data.get("consent") === "on";
    error.textContent = "";
    submit.disabled = true;
    try {
      const account = await api(creating ? "/api/auth/signup" : "/api/auth/login",
        { method: "POST", body });
      creating = false;
      await context.signedIn(account);
    } catch (failure) {
      error.textContent = failure.message;
      submit.disabled = false;
    }
  });

  const other = el("button", { type: "button", class: "secondary", onclick: () => {
    creating = !creating;
    render(root, context);
  } }, t(creating ? "auth.have_account" : "auth.need_account"));

  root.append(el("h1", {}, t(creating ? "auth.create" : "auth.signin")), form,
    el("div", { class: "actions" }, other));
}
