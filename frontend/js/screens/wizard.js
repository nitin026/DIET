// The profile, in three steps, saved to the account. The server checks every value.
import { api } from "../api.js";
import { checkboxes, el, field, select } from "../dom.js";
import { t } from "../i18n.js";

const SEXES = ["female", "male"];
const ACTIVITIES = ["sedentary", "moderate", "heavy"];
const GOALS = ["lose", "maintain", "gain"];
const DIETS = ["vegetarian", "vegan", "jain", "eggetarian", "non_vegetarian"];
// A stricter way of eating within a diet type, as the server allows it.
const REFINEMENTS = {
  vegetarian: ["vegetarian", "sattvic"],
  non_vegetarian: ["non_vegetarian", "halal", "pescatarian"],
};
const CONDITIONS = ["t2dm", "hypertension", "pcos", "ckd", "anaemia"];
const ALLERGENS = ["milk", "egg", "gluten", "peanut", "tree_nuts", "sesame", "mustard", "soy",
  "fish", "crustacean", "mollusc"];
const FASTS = ["navratri", "ekadashi"];
const CUISINES = ["pan_india", "north", "south", "east", "west"];

const pairs = (group, values) => values.map((v) => [v, t(`${group}.${v}`)]);
const choose = (group, values) => [["", t("choose")], ...pairs(group, values)];

const number = (name, value, props = {}) =>
  el("input", { type: "number", name, step: "any", inputmode: "decimal",
    value: value ?? "", ...props });

export function render(root, context) {
  const saved = context.state.saved;
  const profile = saved?.profile ?? {};

  const female = el("fieldset", {}, el("legend", {}, t("profile.pregnancy_title")),
    field(t("profile.trimester"), number("pregnancy_trimester", profile.pregnancy_trimester,
      { step: 1 })),
    field(t("profile.lactation"), number("lactation_months", profile.lactation_months,
      { step: 1 })));
  const sex = select("sex", choose("sex", SEXES), profile.sex ?? "", { required: true });
  const showFemale = () => {
    female.hidden = female.disabled = sex.value !== "female";
  };
  sex.addEventListener("change", showFemale);
  showFemale();

  const refinement = el("div");
  const diet = select("diet_type", choose("diet", DIETS), profile.diet_type ?? "",
    { required: true });
  const showRefinements = (chosen) => {
    const options = REFINEMENTS[diet.value];
    refinement.hidden = !options;
    refinement.replaceChildren(...(options
      ? [field(t("profile.refinement"),
        select("diet", pairs("diet", options), chosen ?? options[0]))]
      : []));
  };
  diet.addEventListener("change", () => showRefinements());
  showRefinements(saved?.diet);

  const steps = [
    el("section", {},
      el("h2", {}, t("profile.step_about")),
      field(t("profile.age"), number("age", profile.age, { step: 1, required: true })),
      field(t("profile.sex"), sex),
      field(t("profile.height"), number("height_cm", profile.height_cm, { required: true })),
      field(t("profile.weight"), number("weight_kg", profile.weight_kg, { required: true }),
        t("profile.weight_hint")),
      field(t("profile.waist"), number("waist_cm", profile.waist_cm)),
      female),
    el("section", {},
      el("h2", {}, t("profile.step_health")),
      field(t("profile.activity"), select("activity", choose("activity", ACTIVITIES),
        profile.activity ?? "", { required: true })),
      field(t("profile.goal"), select("goal", choose("goal", GOALS), profile.goal ?? "",
        { required: true })),
      checkboxes(t("profile.conditions"), "conditions", pairs("condition", CONDITIONS),
        profile.conditions, t("profile.none_ticked"))),
    el("section", {},
      el("h2", {}, t("profile.step_food")),
      field(t("profile.diet"), diet),
      refinement,
      checkboxes(t("profile.allergens"), "allergens", pairs("allergen", ALLERGENS),
        saved?.allergens, t("profile.none_ticked")),
      checkboxes(t("profile.fasting"), "fasting", pairs("fast", FASTS), saved?.fasting,
        t("profile.none_ticked")),
      field(t("profile.cuisine"), select("cuisine", pairs("cuisine", CUISINES),
        saved?.cuisine ?? "pan_india"))),
  ];

  let step = 0;
  const progress = el("p", { class: "hint", "aria-live": "polite" });
  const error = el("p", { class: "error", role: "alert" });
  const back = el("button", { type: "button", class: "secondary" }, t("back"));
  const next = el("button", { type: "submit" });
  const form = el("form", { novalidate: true }, ...steps, error,
    el("div", { class: "actions" }, back, next));

  function showStep(to) {
    step = to;
    steps.forEach((section, i) => { section.hidden = i !== step; });
    progress.textContent = t("profile.step_of", { step: step + 1, total: steps.length });
    back.hidden = step === 0;
    next.textContent = t(step === steps.length - 1 ? "profile.save" : "next");
  }

  // The first control of a step that the browser finds invalid, if any.
  const invalid = (section) => [...section.querySelectorAll("input, select")]
    .find((control) => control.willValidate && !control.validity.valid);

  back.addEventListener("click", () => showStep(step - 1));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const bad = invalid(steps[step]);
    if (bad) {
      bad.reportValidity();
      return;
    }
    if (step < steps.length - 1) {
      showStep(step + 1);
      steps[step].querySelector("input, select").focus();
      return;
    }
    next.disabled = true;
    try {
      await api("/api/profile",
        { method: "PUT", body: bodyOf(form), headers: { "If-Match": context.state.savedKey } });
      context.go("targets");
    } catch (failure) {
      error.textContent = failure.message;
      // Go back to the step that holds the first rejected field.
      const name = failure.fields?.[0]?.split(" ").pop();
      const at = steps.findIndex((section) => name && section.querySelector(`[name="${name}"]`));
      if (at >= 0) showStep(at);
      next.disabled = false;
    }
  });

  showStep(0);
  root.append(el("h1", {}, t("profile.title")), progress, form);
}

// Empty optional fields are left out; disabled ones are not in the form data at all.
function bodyOf(form) {
  const data = new FormData(form);
  const profile = {
    sex: data.get("sex"),
    activity: data.get("activity"),
    goal: data.get("goal"),
    diet_type: data.get("diet_type"),
    conditions: data.getAll("conditions").length ? data.getAll("conditions") : ["none"],
  };
  for (const name of ["age", "height_cm", "weight_kg", "waist_cm", "pregnancy_trimester",
    "lactation_months"]) {
    const value = data.get(name);
    if (value !== null && value !== "") profile[name] = Number(value);
  }
  return {
    profile,
    diet: data.get("diet") || null,
    allergens: data.getAll("allergens"),
    fasting: data.getAll("fasting"),
    cuisine: data.get("cuisine"),
  };
}
