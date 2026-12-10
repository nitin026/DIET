// Small DOM helpers. Text always goes in as text nodes, never as HTML.

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

let fields = 0;

// The label names the control; a hint describes it without becoming part of its name.
export function field(text, control, hint) {
  fields += 1;
  control.id = `field-${fields}`;
  if (hint) control.setAttribute("aria-describedby", `${control.id}-hint`);
  return el("div", { class: "field" },
    el("label", { for: control.id }, text),
    control,
    hint ? el("span", { class: "hint", id: `${control.id}-hint` }, hint) : null);
}

// options: [value, text] pairs
export function select(name, options, value, props = {}) {
  const node = el("select", { name, ...props },
    options.map(([v, text]) => el("option", { value: v }, text)));
  if (value !== undefined && value !== null) node.value = value;
  return node;
}

export function checkboxes(legend, name, options, chosen = [], hint) {
  return el("fieldset", {}, el("legend", {}, legend),
    hint ? el("p", { class: "hint" }, hint) : null,
    options.map(([value, text]) => el("label", { class: "check" },
      el("input", { type: "checkbox", name, value, checked: chosen.includes(value) }), text)));
}
