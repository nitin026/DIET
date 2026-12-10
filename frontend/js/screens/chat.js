// The chat. Sentences are shown as the server sends them, each already checked there.
import { api, request } from "../api.js";
import { el, field } from "../dom.js";
import { t } from "../i18n.js";

// One server-sent event: an "event:" line and a "data:" line of JSON.
function parseEvent(block) {
  const [first, second] = block.split("\n");
  return { name: first.replace("event: ", ""), data: JSON.parse(second.replace("data: ", "")) };
}

async function readEvents(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) onEvent(parseEvent(block));
  }
}

// Turn each known [citation] in the finished answer into a button that shows its passage.
function addCitations(answer, passage, sources) {
  const parts = answer.textContent.split(/(\[[^[\]]+\])/);
  let open = null;
  answer.replaceChildren(...parts.map((part) => {
    const tag = part.slice(1, -1);
    if (!part.startsWith("[") || !Object.hasOwn(sources, tag)) return part;
    const button = el("button", { type: "button", class: "cite", "aria-expanded": "false" }, part);
    button.addEventListener("click", () => {
      const show = open !== button;
      open?.setAttribute("aria-expanded", "false");
      open = show ? button : null;
      button.setAttribute("aria-expanded", String(show));
      passage.hidden = !show;
      passage.replaceChildren(el("strong", {}, tag), el("p", { class: "hint" }, t("chat.quoted")),
        sources[tag]);
    });
    return button;
  }));
}

function exchange(log, question) {
  const answer = el("div", { class: "answer", hidden: true });
  const passage = el("div", { class: "passage", hidden: true, role: "region",
    "aria-label": t("chat.passage") });
  log.append(el("div", { class: "question" }, question), answer, passage);
  return { answer, passage };
}

function markEmergency(answer) {
  answer.classList.add("emergency");
  answer.setAttribute("role", "alert");
}

export async function render(root, context) {
  const { signal } = context;
  const older = el("div");
  const log = el("div", { "aria-live": "polite" });
  const status = el("p", { role: "status" });
  const input = el("textarea", { name: "message", rows: 3, maxlength: 1000, required: true });
  const send = el("button", { type: "submit" }, t("chat.send"));
  const form = el("form", {}, field(t("chat.question"), input),
    el("div", { class: "actions" }, send));
  const note = context.state.saved
    ? el("p", { class: "hint" }, t("chat.uses_profile"))
    : el("p", { class: "hint" }, t("chat.no_profile"), " ",
      el("a", { href: "#/profile" }, t("profile.title")));
  root.append(el("h1", {}, t("chat.title")), note, older, log, status, form);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = input.value.trim();
    if (!question || send.disabled) return;
    send.disabled = true;
    const { answer, passage } = exchange(log, question);
    // Stays until the first checked sentence arrives.
    status.textContent = t("chat.checking");
    let finished = false;
    try {
      const response = await request("/api/chat",
        { method: "POST", body: { message: question }, signal });
      input.value = "";
      await readEvents(response, ({ name, data }) => {
        if (name === "token") {
          status.textContent = "";
          if (data.kind === "emergency") markEmergency(answer);
          answer.hidden = false;
          answer.textContent += data.text;
        } else if (name === "done") {
          finished = true;
          status.textContent = "";
          addCitations(answer, passage, data.sources ?? {});
        } else {
          finished = true;
          status.textContent = data.message;
        }
      });
      if (!finished) status.textContent = t("chat.cut_off");
    } catch (error) {
      if (signal.aborted) return;
      status.textContent = answer.textContent ? t("chat.cut_off") : error.message;
    }
    send.disabled = false;
  });

  const past = await api("/api/chat/history", { signal });
  for (const item of past) {
    const { answer, passage } = exchange(older, item.question);
    answer.hidden = false;
    answer.textContent = item.answer;
    if (item.kind === "emergency") answer.classList.add("emergency");
    addCitations(answer, passage, item.sources);
  }
}
