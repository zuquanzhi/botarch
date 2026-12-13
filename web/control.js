import { $, el, t, button, icon, date, pill, link, avatar, empty } from "./ui.js";
import { modal, field, number, text, choice } from "./forms.js";

// Use the device-only API when present. Never install a language pack,
// transmit speech, or submit the transcript automatically.
function dictation(input) {
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Speech?.available || !("processLocally" in Speech.prototype)) return null;
  const error = el("span", "small error");
  const start = button("dictate", async () => {
    const lang = { en: "en-US", "zh-CN": "zh-CN", ja: "ja-JP" }[document.documentElement.lang];
    const fail = () => { start.disabled = false; error.textContent = t("voiceUnavailable"); };
    try {
      start.disabled = true;
      if (await Speech.available({ langs: [lang], processLocally: true }) !== "available") return fail();
      if (!input.isConnected) return;
      const recognition = new Speech();
      recognition.lang = lang;
      recognition.processLocally = true;
      recognition.onerror = fail;
      recognition.onend = () => { start.disabled = false; };
      recognition.onresult = event => {
        if (input.isConnected) input.value += event.results[0][0].transcript;
      };
      $("#dialog").addEventListener("close", () => recognition.abort(), { once: true });
      recognition.start();
    } catch { fail(); }
  }, "plain");
  return el("div", "row", start, error);
}

export function requestForm(goals, send, selected) {
  const eligible = goals.filter(g => g.coordinator_id && g.status !== "closed");
  const target = choice(eligible.map(g => [g.id, "#" + g.id + " " + g.title]));
  if (selected) target.value = selected;
  const body = text("message", 4096, true);
  const key = crypto.randomUUID();
  modal("queue", "send", [field("destination", target), field("message", body), dictation(body),
    el("p", "muted", t("queueHint"))],
    () => send("/goals/" + target.value + "/events", { event_key: key, message: body.value.trim() }));
}

function metric(label, value) {
  return el("div", "panel metric", el("span", "small muted", t(label)), el("strong", "", String(value)));
}

export function overview(data, actions) {
  const { digest, entries } = data;
  const open = digest.filter(g => g.status !== "closed");
  const sum = key => digest.reduce((n,g) => n + g[key], 0);
  const header = el("div", "heading", el("h1", "grow", t("overview")));
  if (open.some(g => g.coordinator_id)) header.append(button("queue", () =>
    requestForm(open, actions.send), "primary", "reply"));
  const page = el("section", "", header, el("div", "metrics",
    metric("active", open.filter(g => g.status === "active").length), metric("inbox", entries.length),
    metric("today", sum("today")), metric("week", sum("week"))));
  if (!open.length) return el("section", "", page, empty("allClear", "emptyHint", button("newGoal", actions.create, "primary", "plus")));
  for (const goal of open) {
    const waiting = entries.filter(e => e.goal_id === goal.id);
    const line = el("div", "row", pill(goal.status), el("span", "small muted", t("priority") + " " + goal.priority),
      el("span", "small muted", t("results") + " " + goal.work_completed));
    if (waiting.length) line.append(el("strong", "attention-text", t("inbox") + " " + waiting.length));
    if (goal.pending_events) line.append(el("span", "small", t("pendingEvents") + " " + goal.pending_events));
    if (goal.next_review) line.append(el("span", "small", t("upNext") + " ", date(goal.next_review)));
    const block = el("article", "panel summary", line, link("goal/" + goal.id, el("h2", "", goal.title)));
    if (goal.report) block.append(el("p", "pre", el("strong", "", t("latest") + " · "), goal.report));
    if (goal.unfinished) block.append(el("p", "", t("inProgress") + " · " + goal.unfinished + " · ",
      goal.last_capability || "", " ", goal.latest_instruction || ""));
    if (goal.plan?.length) block.append(el("ol", "", goal.plan.map(step => el("li", "", step))));
    block.append(el("div", "row", link("goal/" + goal.id, t("open") + " →"), link("room/" + goal.id, t("room"))));
    page.append(block);
  }
  return page;
}

function confirm(title, prompt, save) {
  modal(title, title, [el("p", "pre", prompt)], save, true);
}

function policyForm(policy, send) {
  const limit = number(policy.daily_limit_units, 0, 1e12);
  const review = text("review");
  review.required = false;
  review.value = policy.review_capabilities.join(", ");
  modal("limits", "save", [field("dayLimit", limit), field("guarded", review), el("p", "muted", t("unitHelp"))],
    () => send("/policy", { daily_limit_units: limit.valueAsNumber,
      review_capabilities: [...new Set(review.value.split(",").map(s => s.trim()).filter(Boolean))] }, "PATCH"));
}

export function controls(data, actions) {
  const { policy, bots, skills, audit, channels } = data;
  const { send, act } = actions;
  const stop = button(policy.stopped ? "resume" : "stop", () => {
    const change = () => send("/policy", { stopped: !policy.stopped }, "PATCH");
    if (policy.stopped) return act("/policy", { stopped: false }, "PATCH");
    confirm("stop", t("stopHelp"), change);
  }, policy.stopped ? "primary" : "danger", policy.stopped ? "resume" : "pause");
  const limits = el("div", "panel summary", el("div", "row",
    el("h3", "grow", t("limits")), button("edit", () => policyForm(policy, send), "plain", "edit")),
    el("strong", "", t("spent") + " · " + policy.today_units + " / " + policy.daily_limit_units),
    el("p", "", t("unitHelp")), el("div", "caps", policy.review_capabilities.map(c => el("code", "", c))));
  const alerts = el("div", "panel summary", el("div", "row", button(actions.alerts ? "mute" : "notify", actions.toggleAlerts)),
    el("p", "", t("alertsHint")));
  const page = el("section", "collection",
    el("div", "heading", el("h1", "grow", t("controls")), stop), limits, alerts, el("h2", "sub", t("team")));
  for (const bot of bots) {
    const path = "/bots/" + bot.id;
    const row = el("div", "row", avatar(bot), el("strong", "grow", bot.name + " #" + bot.id),
      pill(bot.revoked_at ? "revoked" : bot.status));
    const body = el("article", "panel summary", row, el("p", "", bot.capabilities.join(" · ")),
      el("p", "", t("units") + " · " + bot.cost_units));
    if (!bot.revoked_at) {
      const edit = () => {
        const cost = number(bot.cost_units, 0, 2147483647);
        modal("units", "save", [el("strong", "", bot.name), field("units", cost), el("p", "muted", t("unitHelp"))],
          () => send(path, { cost_units: cost.valueAsNumber }, "PATCH"));
      };
      const disable = () => confirm("disable", bot.name + " · " + t("disableHelp"),
        () => send(path, { status: "offline" }, "PATCH"));
      body.append(el("div", "actions", button("edit", edit, "", "edit"),
        bot.status === "ready" ? button("disable", disable) : button("enable", () => act(path, { status: "ready" }, "PATCH")),
        button("revoke", () => confirm("revoke", bot.name + "\n" + t("revokeHelp"),
          () => send(path, { revoke: true }, "PATCH")), "plain")));
    }
    const stats = skills.filter(s => s.bot_id === bot.id);
    if (stats.length) body.append(el("details", "", el("summary", "", t("stats")),
      stats.map(s => el("p", "", s.capability + " · " + t("completed") + " " + s.successes + "/" + s.attempts +
        " · ★ " + (s.avg_rating ?? "—") + " · " + (s.avg_seconds ?? "—") + " s"))));
    page.append(body);
  }
  if (channels.length) page.append(el("h2", "sub", t("channels")));
  for (const channel of channels) {
    const row = el("div", "row", el("strong", "grow", channel.name + " #" + channel.id));
    if (channel.revoked_at) row.append(pill("revoked"));
    else if (Date.parse(channel.expires_at) <= Date.now()) row.append(pill("channelExpired"));
    else row.append(button("revoke", () => confirm("revoke", channel.name + "\n" + t("channelWarning"),
      () => send("/channels/" + channel.id, undefined, "DELETE")), "plain"));
    page.append(el("article", "panel summary", row,
      el("p", "", t("goals") + " · " + channel.goal_ids.map(id => "#" + id).join(", ")),
      el("p", "", t("requestsUsed") + " · " + channel.events_used + " / " + channel.event_limit +
        " · " + t("channelExpires") + " ", date(channel.expires_at))));
  }
  page.append(el("h2", "sub", t("ledger")), el("div", "panel summary",
    audit.length ? audit.map(entry => el("details", "", el("summary", "", date(entry.created_at),
      " · " + entry.event + (entry.subject_id ? " #" + entry.subject_id : "")),
    el("pre", "result", JSON.stringify(entry.detail, null, 2)))) : t("noData")));
  return page;
}
