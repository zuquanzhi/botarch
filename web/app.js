import { $, el, t, icon, button, link, empty, language } from "./ui.js";
import { newGoal } from "./forms.js";
import { goalView, pending, notice, team, archive } from "./views.js";
import { overview, controls } from "./control.js";
import { room } from "./room.js";

let token = "";
let session = 0;
let request = 0;
let data = null;
let tab = "activity";
let loading = false;
let submitting = false;
let alerts = false;
let seen = new Set();

async function toggleAlerts() {
  const current = session;
  if (alerts) alerts = false;
  else {
    try {
      if (!("Notification" in window) || await Notification.requestPermission() !== "granted") throw new Error();
      if (current !== session) return;
      alerts = true;
    } catch {
      $("#alert").textContent = t("notificationsUnavailable");
    }
  }
  render();
}

function checkAlerts(entries) {
  const pending = new Set(entries.map(e => [e.kind, e.goal_id, e.item_id, e.attempt_id].join("/")));
  if (alerts && [...pending].some(key => !seen.has(key))) {
    try {
      const alert = new Notification("BotArch", { body: t("checkInbox"), tag: "botarch-inbox" });
      alert.onclick = () => { window.focus(); location.hash = "inbox"; alert.close(); };
    } catch { alerts = false; }
  }
  seen = pending;
}

async function api(path, body, method = body ? "POST" : "GET") {
  const headers = { Authorization: "Bearer " + token };
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch("/v1" + path, {
    method, headers, body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
    credentials: "omit", redirect: "error", cache: "no-store",
  });
  if (!response.ok) {
    const key = { 401: "authError", 403: "authError", 400: "invalid", 409: "conflict" }[response.status];
    throw new Error(key || "failed");
  }
  return response.status === 204 ? null : response.json();
}

function menu(open) {
  $("#sidebar").classList.toggle("visible", open);
  $("#shade").hidden = !open;
  $("#toggle").setAttribute("aria-expanded", open);
}

function logout(text = "") {
  session++;
  request++;
  loading = submitting = false;
  token = "";
  data = null;
  alerts = false;
  seen.clear();
  tab = "activity";
  menu(false);
  $("#dialog").close();
  $("#dialog").replaceChildren();
  $("#app").hidden = true;
  $("#login").hidden = false;
  $("#login-error").textContent = text;
  $("#alert").textContent = "";
  $("#token").value = "";
  for (const id of ["#crumbs", "#nav", "#goal-list", "#content"]) $(id).replaceChildren();
  $("#token").focus();
}

function errorMessage(error) {
  return t(["authError", "invalid", "conflict"].includes(error.message) ? error.message : "failed");
}

function connection(online) {
  $("#connection").classList.toggle("disconnected", !online);
  $("#connection").textContent = t(online ? "live" : "offline");
}

async function refresh(force = false) {
  if (!token) return;
  const current = ++request;
  loading = true;
  $("#refresh").disabled = true;
  try {
    const [goals, bots, inbox] = await Promise.all([api("/goals"), api("/bots"), api("/inbox")]);
    if (current !== request) return;
    const route = location.hash.slice(1);
    const selected = goals.find(goal => route === "goal/" + goal.id || route === "room/" + goal.id);
    const page = ["team", "inbox", "archive", "overview", "controls"].includes(route) ? route :
      selected && route.startsWith("room/") ? "room" : "goal";
    const goalID = selected?.id || goals.find(goal => goal.status !== "closed")?.id;
    const path = "/goals/" + goalID;
    const resources = { policy: "/policy" };
    if (["goal", "room"].includes(page) && goalID) resources.goal = path;
    if (page === "room") Object.assign(resources, { agenda: path + "/agenda", notes: path + "/knowledge", messages: path + "/thread" });
    if (page === "overview") resources.digest = "/overview";
    if (page === "controls") Object.assign(resources, { skills: "/skills", audit: "/audit", channels: "/channels" });
    const extra = Object.fromEntries(await Promise.all(Object.entries(resources).map(async ([k, p]) => [k, await api(p)])));
    const goal = extra.goal;
    if (current !== request) return;
    if (goal && !selected) history.replaceState(null, "", "#goal/" + goal.id);
    // Fetches can straddle a completion. Use the single goal snapshot for
    // both its feed and its decisions, even when the inbox is a poll behind.
    if (goal) {
      const proposals = new Map(goal.items.map(item => [item.id, item.result]));
      inbox.decisions = inbox.decisions.filter(d => d.goal_id !== goal.id);
      for (const d of goal.decisions) {
        if (d.status === "pending") inbox.decisions.push({
          ...d, goal_id: goal.id, title: goal.title, goal_status: goal.status,
          proposal: proposals.get(d.item_id),
        });
      }
    }
    const scopes = new Map(goals.map(g => [g.id, g.worker_ids]));
    const entries = pending(inbox).map(e => ({ ...e, worker_ids: scopes.get(e.goal_id) }));
    checkAlerts(entries);
    const next = { goals, bots, entries, ...extra, page };
    $("#login").hidden = true;
    $("#app").hidden = false;
    $("#login-error").textContent = "";
    connection(true);
    if (force || !data || JSON.stringify(data) !== JSON.stringify(next)) {
      data = next;
      render();
    }
  } catch (err) {
    if (current !== request) return;
    if (!data || err.message === "authError") logout(errorMessage(err));
    else {
      connection(false);
      $("#alert").textContent = errorMessage(err);
    }
  } finally {
    if (current === request) loading = false;
    $("#refresh").disabled = loading;
  }
}

// Form actions propagate errors so a user's draft remains editable. A failed
// write is never automatically retried, even if the response was interrupted.
async function send(path, body, method) {
  if (submitting || !token) throw new Error(t("conflict"));
  const current = session;
  submitting = true;
  request++;
  $("#alert").textContent = "";
  try {
    const result = await api(path, body, method);
    if (session !== current) return;
    if (path === "/goals") {
      history.pushState(null, "", "#goal/" + result.id);
      tab = "activity";
    }
    await refresh(true);
  } catch (err) {
    if (session !== current) return;
    if (err.message === "authError") logout(t("authError"));
    throw new Error(errorMessage(err));
  } finally {
    if (session === current) submitting = loading = false;
  }
}

async function act(...args) {
  try { await send(...args); }
  catch (err) { if (token) $("#alert").textContent = err.message; }
}

function createGoal() {
  menu(false);
  if (data) newGoal(data.bots, send);
}

function render() {
  if (!data) return;
  const { goals, bots, entries, page, goal } = data;
  const count = entries.length ? el("span", "count", String(entries.length)) : null;
  $("#nav").replaceChildren(...["overview", "inbox", "team", "controls", "archive"].map(key =>
    link(key, icon(key), t(key), key === "inbox" ? count : null)));
  const attention = new Set(entries.map(entry => entry.goal_id));
  $("#goal-list").replaceChildren(...goals.filter(g => g.status !== "closed").map(g =>
    link("goal/" + g.id, el("span", "dot " + g.status), el("span", "truncate", g.title),
      attention.has(g.id) ? el("span", "attention", "!") : null)));
  $("#crumbs").replaceChildren(t("workspace"), el("span", "sep", "/"),
    el("strong", "truncate", goal?.title || t(page === "goal" ? "goals" : page)));
  const content = $("#content");
  const expanded = [...content.querySelectorAll("details[open]")].map(node => node.dataset.item);
  const actions = { send, act, get: api, create: createGoal, alerts, toggleAlerts };
  if (page === "overview") content.replaceChildren(overview(data, actions));
  else if (page === "room") content.replaceChildren(room(data, actions));
  else if (page === "controls") content.replaceChildren(controls(data, actions));
  else if (page === "team") content.replaceChildren(team(bots));
  else if (page === "archive") content.replaceChildren(archive(goals));
  else if (page === "inbox") {
    content.replaceChildren(el("section", "collection", el("h1", "", t("inbox")),
      entries.length ? entries.map(entry => notice(entry, bots)) : empty("emptyInbox", "emptyInboxHint")));
  } else if (!goal) {
    content.replaceChildren(empty("emptyGoals", "emptyHint", button("newGoal", createGoal, "primary", "plus")));
  } else {
    content.replaceChildren(goalView(goal, bots, entries, actions, tab, key => {
      tab = key;
      render();
    }));
    for (const node of content.querySelectorAll("details[data-item]")) node.open = expanded.includes(node.dataset.item);
  }
  if (data.policy.stopped) content.prepend(el("div", "notice", link("controls", t("stopped") + " →")));
}

function translate(code) {
  language(code);
  for (const [id, name] of [["new-goal", "plus"], ["logout", "logout"], ["refresh", "refresh"], ["toggle", "menu"]]) {
    const node = $("#" + id);
    const label = t(id === "new-goal" ? "newGoal" : id === "toggle" ? "menu" : id);
    node.setAttribute("aria-label", label);
    node.replaceChildren(icon(name));
    if (id === "new-goal" || id === "logout") node.append(label);
  }
  connection(!$("#connection").classList.contains("disconnected"));
  render();
}

translate();
$("#signin").onsubmit = async event => {
  event.preventDefault();
  const submit = $("#signin button");
  if (submit.disabled) return;
  submit.disabled = true;
  token = $("#token").value.trim();
  $("#token").value = "";
  if (token) await refresh(true);
  else logout(t("authError"));
  submit.disabled = false;
};
$("#refresh").onclick = () => { $("#alert").textContent = ""; refresh(true); };
$("#logout").onclick = () => logout();
$("#new-goal").onclick = createGoal;
$("#toggle").onclick = () => menu($("#shade").hidden);
$("#shade").onclick = () => menu(false);
$("#sidebar").onclick = event => { if (event.target.closest("a")) menu(false); };
$("#language").onchange = event => translate(event.target.value);
window.addEventListener("keydown", event => { if (event.key === "Escape") menu(false); });
window.addEventListener("hashchange", () => {
  tab = "activity";
  $("#alert").textContent = "";
  window.scrollTo(0, 0);
  refresh(true);
});
window.addEventListener("pagehide", () => logout());
setInterval(() => {
  if (data && (!document.hidden || alerts) && !loading && !submitting && !$("#dialog").open &&
      !document.querySelector("main input:focus, main details[open]:not([data-item])")) refresh();
}, 5000);
