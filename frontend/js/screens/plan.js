// The 7-day plan. Dishes, portions and totals are all the server's; here they are only shown.
import { api, apiOrNull } from "../api.js";
import { el } from "../dom.js";
import { t } from "../i18n.js";
import { banner, needsProfile } from "./targets.js";

const SUMMARY = ["energy_kcal", "protein_g", "fat_g", "carbohydrate_g", "fibre_g", "iron_mg",
  "calcium_mg", "sodium_mg"];

const shown = (amount) => amount.toLocaleString("en-IN", { maximumFractionDigits: 1 });

function total(key, entry) {
  const unit = key.split("_").pop();
  let text = t("plan.unknown");
  if (entry?.amount !== null && entry?.amount !== undefined) {
    text = `${shown(entry.amount)} ${unit}`;
    if (!entry.complete) text = t("plan.at_least", { amount: text });
  }
  return [el("dt", {}, t(`nutrient.${key}`)), el("dd", {}, text)];
}

function mealCard(meal) {
  const energy = meal.energy_kcal === null ? t("plan.unknown") : `${shown(meal.energy_kcal)} kcal`;
  return el("article", { class: "card" },
    el("h3", {}, `${t(`slot.${meal.slot}`)}: ${meal.dish_name}`),
    el("p", {}, t("plan.portion", { scale: meal.scale })),
    el("p", { class: "hint" }, `${energy} · ${t("nutrient.protein_g")} ${shown(meal.protein_g)} g`),
    meal.warnings.map((text) => el("p", { class: "hint" }, text)));
}

function dayPanel(day) {
  return [
    el("h2", {}, t("plan.day", { day: day.day }), " ",
      day.source === "template" ? el("span", { class: "badge" }, t("plan.template")) : null),
    day.source === "template" ? el("p", { class: "hint" }, t("plan.template_hint")) : null,
    ...day.meals.map(mealCard),
    el("section", { class: "card" },
      el("h3", {}, t("plan.summary")),
      el("dl", {}, SUMMARY.flatMap((key) => total(key, day.nutrition[key]))),
      day.warnings.map((text) => el("p", { class: "hint" }, text))),
  ].filter(Boolean);
}

function showPlan(box, plan) {
  const panel = el("div", { id: "day-panel", role: "tabpanel", tabindex: 0 });
  const tabs = plan.days.map((day, i) => el("button", {
    type: "button", role: "tab", id: `day-tab-${day.day}`, "aria-controls": "day-panel",
    "aria-label": t("plan.day", { day: day.day }),
    onclick: () => select(i),
  }, String(day.day)));

  function select(index) {
    tabs.forEach((tab, i) => {
      tab.setAttribute("aria-selected", String(i === index));
      tab.tabIndex = i === index ? 0 : -1;
    });
    panel.setAttribute("aria-labelledby", tabs[index].id);
    panel.replaceChildren(...dayPanel(plan.days[index]));
  }

  const list = el("div", { class: "tabs", role: "tablist", "aria-label": t("plan.days") }, tabs);
  list.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    const at = (tabs.indexOf(document.activeElement) + step + tabs.length) % tabs.length;
    select(at);
    tabs[at].focus();
  });

  box.replaceChildren(...[
    banner(plan.warnings),
    el("p", { class: "hint" }, t("plan.targets", {
      energy: shown(plan.energy_target_kcal), protein: shown(plan.protein_target_g),
    })),
    list,
    panel,
    plan.notes.map((text) => el("p", { class: "hint" }, text)),
    el("p", { class: "hint" }, plan.disclaimer),
  ].flat().filter(Boolean));
  select(0);
}

export async function render(root, context) {
  root.append(el("h1", {}, t("plan.title")));
  const { saved } = context.state;
  const { signal } = context;
  if (!saved) {
    needsProfile(root);
    return;
  }
  const status = el("p", { role: "status" }, t("plan.loading"));
  root.append(status);
  const targets = await api("/api/targets", { method: "POST", body: saved.profile, signal });
  if (!targets.plan_allowed) {
    // No plan button at all for this profile.
    status.remove();
    root.append(el("section", { class: "banner" },
      el("h2", {}, t("plan.none_title")), el("p", {}, targets.plan_blocked_reason)));
    return;
  }
  let plan = await apiOrNull("/api/plan", { signal });
  status.remove();

  const notice = el("div", { role: "alert" });
  const box = el("div");
  const button = el("button", { type: "button" });
  const label = () => { button.textContent = t(plan ? "plan.again" : "plan.make"); };
  label();
  button.addEventListener("click", async () => {
    button.disabled = true;
    notice.replaceChildren();
    button.textContent = t("plan.making");
    try {
      plan = await api("/api/plan", { method: "POST", body: saved, signal });
      showPlan(box, plan);
    } catch (error) {
      if (signal.aborted) return;
      notice.replaceChildren(el("section", { class: "banner" }, el("p", {}, error.message)));
    }
    button.disabled = false;
    label();
  });

  root.append(el("div", { class: "actions" }, button), notice, box);
  if (plan) showPlan(box, plan);
}
