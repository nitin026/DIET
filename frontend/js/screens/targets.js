// The daily targets. Every number opens to show its formula, inputs, source and page.
// No number is calculated or rounded here.
import { api } from "../api.js";
import { el } from "../dom.js";
import { has, t } from "../i18n.js";

function name(key) {
  if (has(`nutrient.${key}`)) return t(`nutrient.${key}`);
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function value(title, target) {
  const shown = target.value === null ? t("targets.no_value") : `${target.value} ${target.unit}`;
  const inputs = Object.entries(target.inputs)
    .map(([key, v]) => `${key} = ${v === null ? "none" : v}`)
    .join(", ");
  const rows = [
    ["targets.formula", target.formula],
    ["targets.inputs", inputs],
    ["targets.source", target.source],
    ["targets.page", target.page ?? t("targets.no_page")],
  ];
  return el("details", {},
    el("summary", {}, `${title}: `, el("strong", {}, shown)),
    el("dl", {}, rows.filter(([, text]) => text)
      .map(([term, text]) => [el("dt", {}, t(term)), el("dd", {}, text)])));
}

const section = (title, children) =>
  (children.length ? [el("h2", {}, title), ...children] : []);

const line = (info) => (info
  ? [el("p", {}, info.text), ...info.values.map((v, i) =>
    value(t("targets.quoted", { number: i + 1 }), v))]
  : []);

export function banner(messages) {
  if (!messages.length) return null;
  return el("section", { class: "banner", "aria-label": t("targets.please_read") },
    el("h2", {}, t("targets.please_read")), messages.map((text) => el("p", {}, text)));
}

export function needsProfile(root) {
  root.append(el("p", {}, t("profile.needed")),
    el("a", { class: "button", href: "#/profile" }, t("profile.title")));
}

export async function render(root, context) {
  root.append(el("h1", {}, t("targets.title")));
  const { saved } = context.state;
  if (!saved) {
    needsProfile(root);
    return;
  }
  const status = el("p", { role: "status" }, t("targets.loading"));
  root.append(status);
  const data = await api("/api/targets",
    { method: "POST", body: saved.profile, signal: context.signal });
  status.remove();

  // The warnings already include referrals; add the block reason only if they do not hold it.
  const messages = [...data.warnings];
  const reason = data.plan_blocked_reason;
  if (reason && !data.warnings.some((w) => reason.includes(w))) messages.push(reason);

  const daily = ["energy", "protein", "fat", "carbohydrate", "fibre"]
    .filter((key) => data[key])
    .map((key) => value(name(key), data[key]));
  if (data.protein_percent_energy) {
    daily.push(value(t("targets.protein_share"), data.protein_percent_energy));
  }

  const plan = data.plan_allowed
    ? el("div", { class: "actions" },
      el("a", { class: "button", href: "#/plan" }, t("targets.make_plan")))
    : el("section", { class: "card" }, el("h2", {}, t("plan.none_title")), el("p", {}, reason));

  root.append(...[
    banner(messages),
    plan,
    section(t("targets.daily"), [
      ...daily,
      ...line(data.carbohydrate_aim),
      ...line(data.protein_information),
      ...line(data.sodium_information),
    ]),
    section(t("targets.body"), [
      value(`BMI (${data.bmi.category})`, data.bmi.bmi),
      value(t("targets.bmr"), data.bmr),
      el("p", {}, data.bmi.note),
      ...Object.entries(data.bmi.cutoffs).map(([key, v]) => value(name(key), v)),
    ]),
    section(t("targets.ckd"), [
      ...(data.ckd_information_note ? [el("p", {}, data.ckd_information_note)] : []),
      ...data.ckd_protein_information.flatMap((range) => [
        value(`${range.group}, ${t("targets.minimum")}`, range.minimum),
        value(`${range.group}, ${t("targets.maximum")}`, range.maximum),
      ]),
    ]),
    section(t("targets.micronutrients"),
      Object.entries(data.micronutrients).flatMap(([key, m]) => [
        value(`${name(key)}, RDA`, m.rda),
        value(`${name(key)}, EAR`, m.ear),
      ])),
    section(t("targets.limits"),
      Object.entries(data.upper_limits).map(([key, v]) => value(name(key), v))),
    el("p", { class: "hint" }, data.disclaimer),
  ].flat().filter(Boolean));
}
