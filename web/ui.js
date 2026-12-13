import { translate } from "./labels.js";

export const $ = selector => document.querySelector(selector);
let lang = navigator.language.split("-")[0];
export const t = key => translate(lang, key);

export function language(code = lang) {
  lang = ["en", "zh", "ja"].includes(code) ? code : "en";
  document.documentElement.lang = lang === "zh" ? "zh-CN" : lang;
  $("#language").value = lang;
  for (const node of document.querySelectorAll("[data-label]")) {
    node.textContent = t(node.dataset.label);
  }
}

// Only local code chooses element names, attributes and icons. Goal names,
// results and messages are always text, including HTML and Markdown.
export function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const child of children.flat()) {
    if (child != null) node.append(child);
  }
  return node;
}

const paths = {
  overview: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  controls: "M4 6h6m4 0h6M4 12h10m4 0h2M4 18h2m4 0h10M10 4h4v4h-4zM14 10h4v4h-4zM6 16h4v4H6z",
  plus: "M12 5v14M5 12h14",
  inbox: "M3 13l3-9h12l3 9v7H3zM3 13h5a4 4 0 0 0 8 0h5",
  team: "M3 20a6 6 0 0 1 12 0M9 4a4 4 0 1 1 0 8 4 4 0 1 1 0-8M16 4a4 4 0 0 1 0 8M17 15a6 6 0 0 1 4 5",
  archive: "M3 4h18v4H3zM5 8v12h14V8M10 12h4",
  logout: "M10 4H4v16h6M9 12h12m-5-5 5 5-5 5",
  refresh: "M20 11a8 8 0 1 0-2 6M20 5v6h-6",
  menu: "M4 6h16M4 12h16M4 18h16",
  goal: "M12 3a9 9 0 1 0 9 9M12 8a4 4 0 1 0 4 4M12 12l6-6M17 7V4l4-2-1 3 2 1-3 2z",
  pause: "M8 5v14M16 5v14",
  resume: "M6 4v16l13-8z",
  check: "M4 12l5 5L20 6",
  notice: "M12 3a9 9 0 1 0 .01 0M12 8v5m0 3v.2",
  edit: "M5 15 16 4l4 4L9 19l-5 1zM14 6l4 4",
  reply: "M10 5 3 12l7 7v-4c5 0 8 0 11 4-1-8-4-10-11-10z",
  activity: "M2 12h5l3-8 4 16 3-8h5",
  results: "M4 5h7l2 3h7v12H4z",
};

export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

export function button(label, click, cls = "", symbol) {
  const node = el("button", cls, symbol ? icon(symbol) : null, t(label));
  node.type = "button";
  node.onclick = click;
  return node;
}

export function link(hash, ...children) {
  const a = el("a", "", ...children);
  a.href = "#" + hash;
  if (location.hash === a.hash) a.setAttribute("aria-current", "page");
  return a;
}

export function pill(status) {
  return el("span", "pill " + status, t(status));
}

export function avatar(bot) {
  const initial = Array.from(bot.name.trim())[0]?.toUpperCase() || "#";
  return el("span", "avatar hue" + ((bot.id - 1) % 5), initial);
}

export function date(value) {
  if (!value) return null;
  const time = new Date(value);
  const node = el("time", "", time.toLocaleString(lang, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  }));
  node.dateTime = time.toISOString();
  node.title = time.toLocaleString(lang);
  return node;
}

export function empty(title, hint, action) {
  return el("div", "empty", icon("goal"), el("h2", "", t(title)),
    hint ? el("p", "muted", t(hint)) : null, action);
}
