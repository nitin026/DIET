// Shows what POST /api/targets returns. No number is calculated or rounded here.
// Text goes in through textContent only, never innerHTML.
"use strict";

const form = document.getElementById("profile-form");
const statusLine = document.getElementById("status");
const results = document.getElementById("results");
const femaleOnly = document.getElementById("female-only");

const NUMBER_FIELDS = [
  "age", "height_cm", "weight_kg", "waist_cm", "pregnancy_trimester", "lactation_months",
];

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function label(key) {
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// One value, with its formula and source behind an expander.
function value(name, target) {
  const box = el("details");
  const shown = target.value === null
    ? "no value in the source documents"
    : `${target.value} ${target.unit}`;
  box.append(el("summary", `${name}: ${shown}`));
  const list = el("dl");
  const inputs = Object.entries(target.inputs)
    .map(([key, v]) => `${key} = ${v === null ? "none" : v}`)
    .join(", ");
  const rows = [
    ["Formula", target.formula],
    ["Inputs", inputs],
    ["Source", target.page === null ? target.source : `${target.source}, page ${target.page}`],
  ];
  for (const [term, text] of rows) {
    if (text) list.append(el("dt", term), el("dd", text));
  }
  box.append(list);
  return box;
}

function section(title, children) {
  if (children.length) results.append(el("h2", title), ...children);
}

function infoLine(line) {
  if (!line) return [];
  return [el("p", line.text), ...line.values.map((v, i) => value(`Quoted value ${i + 1}`, v))];
}

function render(data) {
  results.replaceChildren();

  // Safety messages first, always expanded.
  section("Please read", [
    ...data.warnings.map((text) => el("p", text, "warning")),
    ...(data.plan_blocked_reason ? [el("p", data.plan_blocked_reason, "warning")] : []),
  ]);

  const daily = ["energy", "protein", "fat", "carbohydrate", "fibre"]
    .filter((key) => data[key])
    .map((key) => value(label(key), data[key]));
  if (data.protein_percent_energy) {
    daily.push(value("Protein share of energy (information only)", data.protein_percent_energy));
  }
  section("Daily targets", [
    ...daily,
    ...infoLine(data.carbohydrate_aim),
    ...infoLine(data.protein_information),
    ...infoLine(data.sodium_information),
  ]);

  section("Body", [
    value(`BMI (${data.bmi.category})`, data.bmi.bmi),
    value("Basal metabolic rate", data.bmr),
    el("p", data.bmi.note),
    ...Object.entries(data.bmi.cutoffs).map(([key, v]) => value(label(key), v)),
  ]);

  section("Kidney disease protein ranges (information only)", [
    ...(data.ckd_information_note ? [el("p", data.ckd_information_note)] : []),
    ...data.ckd_protein_information.flatMap((range) => [
      value(`${range.group}, minimum`, range.minimum),
      value(`${range.group}, maximum`, range.maximum),
    ]),
  ]);

  section("Vitamins and minerals", Object.entries(data.micronutrients).flatMap(([key, m]) => [
    value(`${label(key)}, RDA`, m.rda),
    value(`${label(key)}, EAR`, m.ear),
  ]));

  section("Upper limits (do not exceed)",
    Object.entries(data.upper_limits).map(([key, v]) => value(label(key), v)));

  results.append(el("p", data.disclaimer, "disclaimer"));
}

// Empty optional fields are left out; the server does all validation of ranges and combinations.
function profileFrom(formData) {
  const profile = {};
  for (const [key, raw] of formData) {
    if (key === "conditions" || raw === "") continue;
    profile[key] = NUMBER_FIELDS.includes(key) ? Number(raw) : raw;
  }
  const conditions = formData.getAll("conditions");
  profile.conditions = conditions.length ? conditions : ["none"];
  return profile;
}

function errorText(body) {
  if (!Array.isArray(body.detail)) return "The server could not calculate targets.";
  return body.detail
    .map((e) => {
      const field = e.loc.filter((part) => part !== "body").join(" ");
      return field ? `${label(field)}: ${e.msg}` : e.msg;
    })
    .join(". ");
}

form.elements.sex.addEventListener("change", (event) => {
  const female = event.target.value === "female";
  femaleOnly.hidden = !female;
  femaleOnly.disabled = !female; // disabled fields are not submitted
});

// Old results must not stay on screen next to a changed profile.
form.addEventListener("input", () => {
  results.replaceChildren();
  statusLine.textContent = "";
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  const body = JSON.stringify(profileFrom(new FormData(form)));
  results.replaceChildren();
  statusLine.textContent = "Calculating…";
  button.disabled = true;
  try {
    const response = await fetch("/api/targets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
    const data = await response.json();
    // Ignore the answer if the form changed while we were waiting.
    if (body !== JSON.stringify(profileFrom(new FormData(form)))) return;
    if (!response.ok) {
      statusLine.textContent = errorText(data);
      return;
    }
    statusLine.textContent = "";
    render(data);
  } catch {
    statusLine.textContent = "Could not reach the server.";
  } finally {
    button.disabled = false;
  }
});

async function start() {
  try {
    const response = await fetch("/api/config");
    if (!response.ok) throw new Error("config request failed");
    const config = await response.json();
    if (config.auth_enabled) {
      statusLine.textContent = "Sign-in is switched on, but accounts are not built yet.";
      return;
    }
    statusLine.textContent = "";
    form.hidden = false;
  } catch {
    statusLine.textContent = "Could not reach the server.";
  }
}

start();
