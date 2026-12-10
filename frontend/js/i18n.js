// UI strings. A key missing from the chosen language is shown in English.
import en from "./strings/en.js";
import hi from "./strings/hi.js";

const tables = { en, hi };
let language = localStorage.getItem("lang") === "hi" ? "hi" : "en";

export const getLanguage = () => language;

export function setLanguage(next) {
  language = next in tables ? next : "en";
  localStorage.setItem("lang", language);
  document.documentElement.lang = language;
}

export function has(key) {
  return key in en;
}

export function t(key, values = {}) {
  const text = tables[language][key] ?? en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (match, name) => values[name] ?? match);
}
