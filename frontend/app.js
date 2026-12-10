// Shows what POST /api/targets and POST /api/chat return. No number is calculated or rounded here.
// Text goes in through textContent only, never innerHTML.
"use strict";

const form = document.getElementById("profile-form");
const statusLine = document.getElementById("status");
const results = document.getElementById("results");
const femaleOnly = document.getElementById("female-only");
const chat = document.getElementById("chat");
const chatForm = document.getElementById("chat-form");
const chatStatus = document.getElementById("chat-status");
const chatAnswer = document.getElementById("chat-answer");
let chatRequest = null; // AbortController of the question being answered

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

function errorText(body, fallback = "The server could not calculate targets.") {
  if (typeof body.message === "string") return body.message;
  if (!Array.isArray(body.detail)) return fallback;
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

// An answer must not stay on screen next to a changed profile, allergy list or question.
function clearChat() {
  if (chatRequest) chatRequest.abort();
  chatRequest = null;
  chatForm.querySelector("button").disabled = false;
  chatStatus.textContent = "";
  chatAnswer.textContent = "";
}

// The request for one question, or null with the reason on screen.
function chatBody() {
  const data = new FormData(chatForm);
  const body = {
    message: data.get("message"),
    allergens: data.getAll("allergens"),
    fasting: data.getAll("fasting"),
  };
  const profileData = new FormData(form);
  if (form.checkValidity()) {
    body.profile = profileFrom(profileData);
  } else if (profileData.getAll("conditions").length) {
    // Without the whole profile the server cannot take conditions into account.
    chatStatus.textContent = "Fill in the whole form above, or untick the health conditions.";
    return null;
  } else if (form.elements.diet_type.value) {
    body.diet = form.elements.diet_type.value;
  }
  return body;
}

// One server-sent event: an "event:" line and a "data:" line of JSON.
function parseEvent(block) {
  const [first, second] = block.split("\n");
  return {
    name: first.replace("event: ", ""),
    data: JSON.parse(second.replace("data: ", "")),
  };
}

// Calls onEvent for each event as it arrives.
async function readEvents(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value: piece, done } = await reader.read();
    if (done) return;
    buffer += piece;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) onEvent(parseEvent(block));
  }
}

chatForm.addEventListener("input", clearChat);
form.addEventListener("input", clearChat);

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearChat();
  const body = chatBody();
  if (!body) return;
  const controller = new AbortController();
  chatRequest = controller;
  const button = chatForm.querySelector("button");
  button.disabled = true;
  // Stays until the first checked sentence arrives.
  chatStatus.textContent = "Checking the answer…";
  let finished = false;
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    if (!response.ok) {
      const error = await response.json();
      if (chatRequest === controller) {
        chatStatus.textContent = errorText(error, "The server could not answer.");
      }
      return;
    }
    await readEvents(response, ({ name, data }) => {
      if (chatRequest !== controller) return;
      if (name === "token") {
        chatStatus.textContent = "";
        chatAnswer.textContent += data.text;
      } else {
        finished = true;
        chatStatus.textContent = name === "error" ? data.message : "";
      }
    });
    if (!finished && chatRequest === controller) {
      chatStatus.textContent = "The answer was cut off. Please ask again.";
    }
  } catch {
    if (chatRequest === controller) {
      chatStatus.textContent = chatAnswer.textContent
        ? "The answer was cut off. Please ask again."
        : "Could not reach the server.";
    }
  } finally {
    if (chatRequest === controller) button.disabled = false;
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
    chat.hidden = false;
  } catch {
    statusLine.textContent = "Could not reach the server.";
  }
}

start();
