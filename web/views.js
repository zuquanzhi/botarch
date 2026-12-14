import { el, t, icon, button, link, avatar, date, pill, empty } from "./ui.js";
import { addWork, closeGoal, editAutomation, editPriority, messageForm, replaceBot, reviewItem } from "./forms.js";

function instructionView(capability, instruction) {
  if (capability?.startsWith("local.")) {
    try {
      const data = JSON.parse(instruction);
      let text = data.text;
      if (capability === "local.write" && typeof data.summary === "string" && Array.isArray(data.lines)) {
        text = [data.summary, ...data.lines].join("\n");
      }
      if (typeof text === "string") return el("div", "", el("p", "pre", text),
        el("details", "", el("summary", "", t("rawInput")), el("pre", "result", instruction)));
    } catch { /* A custom executor can still use plain text. */ }
  }
  return el("p", "pre", instruction);
}

function resultView(result) {
  const full = el("pre", "result", typeof result === "string" ? result : JSON.stringify(result, null, 2));
  if (typeof result?.summary !== "string") return full;
  const lines = Array.isArray(result.lines) && result.lines.every(s => typeof s === "string") ? result.lines : [];
  return el("div", "", el("p", "result pre", [result.summary, ...lines].join("\n")),
    el("details", "", el("summary", "", t("rawResult")), full));
}

function reviewReason(entry) {
  if (entry.reason === "Automatic step limit reached") return t("limit");
  if (entry.reason === "Capability outside the goal allowlist") return t("outside");
  if (entry.reason === "Approval required by workspace policy") return t("policyReview");
  return t("risk") + " · " + t(entry.proposal.risk || entry.reason.split(": ").at(-1));
}

export function pending(inbox) {
  return [
    ...inbox.decisions,
    ...(inbox.holds || []).map(entry => ({ ...entry, kind: "hold", goal_status: "active" })),
    ...inbox.stalled.map(entry => ({ ...entry, kind: "stalled" })),
    ...(inbox.waiting || []).map(entry => ({ ...entry, kind: "waiting" })),
    ...inbox.unmatched.map(entry => ({ ...entry, kind: "unmatched" })),
  ];
}

export function notice(entry, bots, actions) {
  const standalone = !actions;
  const { proposal, kind, item_id, goal_id, goal_status } = entry;
  const capability = proposal?.capability || entry.capability;
  const instruction = proposal?.instruction || entry.instruction || proposal?.message;
  const url = "/decisions/" + entry.id;
  const buttons = el("div", "actions");
  const card = el("section", "notice",
    el("div", "row", icon("notice"), el("strong", "", t(kind)),
      capability ? el("code", "", capability) : null,
      goal_status === "paused" ? pill("paused") : null),
    standalone ? link("goal/" + goal_id, entry.title) : null,
    instruction ? instructionView(capability, instruction) : null);
  if (kind === "approval") {
    const matching = cap => bots.filter(bot => bot.status === "ready" && bot.authenticated &&
      (entry.worker_ids?.length ? entry.worker_ids.includes(bot.id) : !bot.connector) && bot.capabilities.includes(cap))
      .map(bot => bot.name + " #" + bot.id).join(", ") || t("none");
    card.append(el("p", "muted pre", proposal.reason), el("div", "review", reviewReason(entry)),
      el("p", "muted small", t(proposal.tasks ? "batchHint" : "approvalScope")));
    for (const task of proposal.tasks || [proposal]) {
      if (proposal.tasks) card.append(el("p", "pre", el("code", "", task.capability), " · ", t(task.risk), " · ", task.instruction),
        el("p", "muted pre", task.reason));
      card.append(el("p", "muted small matching", t("eligible"), " · ", matching(task.capability)));
    }
    buttons.append(
      button(proposal.tasks ? "batchApprove" : "approve", () => actions.act(url, { action: "approve" }), "primary", "check"),
      button("reject", () => messageForm("reject", "feedback", instruction || proposal.reason,
        message => actions.send(url, { action: "reject", message }))));
  } else if (kind === "question") {
    buttons.append(button("reply", () => messageForm("reply", "reply", instruction,
      message => actions.send(url, { action: "answer", message })), "primary", "reply"));
  } else if (kind === "stalled") {
    card.append(el("p", "muted", t("stalledHint")));
    for (const action of ["retry", "skip"]) {
      buttons.append(button(action, () => messageForm(action, "reason", t("stalledHint") + "\n" + instruction,
        message => actions.send("/items/" + item_id + "/recovery",
          { attempt_id: entry.attempt_id, action, message }))));
    }
  } else if (kind === "hold") {
    card.append(el("p", "review", t(entry.reason === "approval" ? "policyReview" : entry.reason)));
    if (entry.reason === "approval") buttons.append(button("approve", () =>
      actions.act("/items/" + item_id + "/authorize", { action: "approve" }), "primary", "check"));
  } else if (kind === "waiting") {
    card.append(el("p", "muted", t("waitingHint")), date(entry.waiting_since));
  } else {
    card.append(el("p", "muted", t("unmatchedHint")));
  }
  if (standalone) card.append(link("goal/" + goal_id, t("open") + " →"));
  else if (goal_status === "active" && buttons.children.length) card.append(buttons);
  return card;
}

function botRow(bot, detailed = false) {
  const status = bot.busy ? "busy" : !bot.authenticated || bot.status !== "ready" ?
    "offline" : bot.recent ? "polling" : "quiet";
  return el("div", "row bot", avatar(bot),
    el("div", "grow", el("strong", "", bot.name),
      el("div", "small muted", bot.connector ? t("connector") + " · " : "", bot.capabilities.join(" · ")),
      detailed && bot.last_poll_at ? el("div", "small muted", t("lastPoll") + " · ", date(bot.last_poll_at)) : null),
    pill(status));
}

export function team(bots) {
  return el("section", "collection", el("h1", "", t("team")), el("p", "muted", t("teamHelp")),
    bots.length ? el("div", "panel", bots.map(bot => botRow(bot, true))) : empty("teamEmpty"));
}

export function archive(goals) {
  const closed = goals.filter(goal => goal.status === "closed");
  return el("section", "collection", el("h1", "", t("archive")),
    closed.length ? el("div", "panel", closed.map(goal =>
      link("goal/" + goal.id, el("div", "row bot", icon("archive"), el("strong", "grow", goal.title),
        el("span", "muted", t("results") + " · " + goal.work_completed))))) : empty("emptyArchive"));
}

function replacements(goal, bots, send) {
  if (goal.status === "closed") return [];
  const assigned = [goal.coordinator_id, goal.backup_coordinator_id, ...goal.worker_ids];
  return bots.filter(old => old.revoked_at && assigned.includes(old.id)).map(old => {
    const roles = new Set(old.capabilities);
    const eligible = bots.filter(b => b.status === "ready" && b.authenticated &&
      b.cost_units <= old.cost_units && b.capabilities.every(cap => roles.has(cap)) &&
      [...roles].every(cap => b.capabilities.includes(cap)) &&
      !(old.id === goal.backup_coordinator_id && b.id === goal.coordinator_id));
    const card = el("div", "panel summary", el("div", "row", pill("revoked"),
      el("strong", "", old.name + " #" + old.id)), el("p", "muted", old.capabilities.join(" · ")));
    if (!eligible.length) card.append(el("p", "", t("noReplacement")));
    else if (goal.status !== "paused") card.append(el("p", "", t("pauseToReplace")));
    else card.append(button("replaceBot", () => replaceBot(goal, old, eligible, send)));
    return card;
  });
}

function context(goal, bots, send) {
  const lead = bots.find(bot => bot.id === goal.coordinator_id);
  const backup = bots.find(bot => bot.id === goal.backup_coordinator_id);
  const priority = el("div", "row", String(goal.priority));
  if (goal.status !== "closed") {
    const edit = button("priority", () => editPriority(goal, bots, send), "plain edit", "edit");
    edit.setAttribute("aria-label", t("priority"));
    edit.replaceChildren(icon("edit"));
    priority.append(edit);
  }
  const facts = el("dl", "",
    el("dt", "", t("priority")), el("dd", "", priority),
    el("dt", "", t("lead")), el("dd", "", lead?.name || t("manual")),
    el("dt", "", t("results")), el("dd", "", String(goal.work_completed)));
  const panel = el("div", "panel", el("h3", "", t("details")), facts);
  if (goal.blocked) facts.append(el("dt", "", t("blocked")), el("dd", "", String(goal.blocked)));
  if (lead) {
    if (backup) facts.append(el("dt", "", t("backup")), el("dd", "", backup.name));
    const quota = goal.auto_capabilities.length ? goal.auto_used + " / " + goal.auto_limit : t("reviews");
    facts.append(el("dt", "", t("quota")), el("dd", "", quota));
    if (goal.auto_capabilities.length) {
      panel.append(el("div", "caps", goal.auto_capabilities.map(cap => el("code", "", cap))));
    }
    if (goal.status !== "closed") panel.append(button("futureGrants", () => editAutomation(goal, bots, send), "plain", "edit"));
  }
  if (goal.constraints) {
    panel.append(el("h4", "", t("constraints")), el("p", "pre", goal.constraints));
  }
  if (goal.target_at) facts.append(el("dt", "", t("target")), el("dd", "", date(goal.target_at)));
  if (goal.artifact_readers.length) panel.append(el("h4", "", t("futureReaders")),
    el("p", "", bots.filter(b => goal.artifact_readers.includes(b.id)).map(b => b.name + " #" + b.id).join(", ")));
  if (goal.budget_units || goal.spent_units) facts.append(el("dt", "", t("units")),
    el("dd", "", goal.spent_units + " / " + goal.budget_units));
  if (goal.success_criteria) panel.append(el("h4", "", t("criteria")), el("p", "pre", goal.success_criteria));
  const plan = goal.items.findLast(i => i.kind === "coordination" && i.result?.plan)?.result.plan;
  if (plan) panel.append(el("h4", "", t("plan")), el("ol", "", plan.map(step => el("li", "", step))));
  const involved = new Set(goal.items.flatMap(item => item.attempts.map(attempt => attempt.bot_id)));
  if (lead) involved.add(lead.id);
  const members = bots.filter(bot => involved.has(bot.id));
  return el("div", "context", replacements(goal, bots, send), panel,
    members.length ? el("div", "panel", el("h3", "", t("participants")), members.map(bot => botRow(bot))) : null,
    goal.status !== "closed" ? button("close", () => closeGoal(goal, send), "plain close", "archive") : null);
}

function attemptDetails(item, bots, state) {
  const details = el("details", "", el("summary", "", t("attempts") + " · " + item.attempts.length));
  details.dataset.item = item.id;
  if (item.source_item_id) details.append(el("p", "muted", t("from") + " #" + item.source_item_id));
  if (item.kind === "coordination") details.append(el("p", "pre", item.instruction));
  if (item.reason) details.append(el("p", "muted pre", item.reason));
  for (const a of item.attempts) {
    const status = a.completed_at ? item.state : a.id === item.attempts.at(-1).id ? state : "expired";
    details.append(el("div", "attempt",
      el("div", "row", "#" + a.id, el("strong", "", bots.get(a.bot_id)?.name), date(a.claimed_at), pill(status)),
      a.updates.map(update => el("p", "pre", date(update.created_at), "  ", update.message)),
      a.recovery ? el("p", "pre", t(a.recovery.action) + " · " + a.recovery.message) : null));
  }
  return details;
}

function timelineItem(item, bots, decision) {
  const bot = bots.get(item.bot_id);
  const turn = item.kind === "coordination";
  const result = item.result;
  const last = item.attempts.at(-1);
  const state = item.state === "leased" && Date.parse(item.expires_at) <= Date.now() ? "expired" : item.state;
  const status = decision ? decision.status : turn && result ? result.action : state;
  const block = el("article", "event",
    bot ? avatar(bot) : el("span", "avatar", icon("goal")),
    el("div", "row event-title", el("strong", "", bot?.name || (turn ? t("lead") : item.capability)),
      bot && !turn ? el("code", "", item.capability) : null, pill(status),
      date(last?.completed_at || last?.claimed_at || item.created_at)));
  if (turn && result) {
    if (result.action === "delegate") {
      block.append(el("code", "", result.capability), instructionView(result.capability, result.instruction),
        el("p", "muted pre", result.reason));
    } else if (result.action === "parallel") {
      block.append(el("p", "muted pre", result.reason),
        el("ol", "", result.tasks.map(task => el("li", "", task.capability + " · " + task.instruction))));
    } else {
      block.append(el("p", "pre", result.message));
    }
  } else {
    block.append(instructionView(item.capability, item.instruction));
    if (state === "completed") {
      block.append(resultView(result));
    } else if (state === "blocked") {
      block.append(el("p", "banner pre", result.message));
    } else if (last?.updates.length) {
      block.append(el("p", "result pre", last.updates.at(-1).message));
    }
  }
  if (decision?.message) block.append(el("p", "result pre", decision.message));
  if (item.review) block.append(el("p", "pre", "★ " + item.review.rating + " · " + item.review.comment));
  block.append(attemptDetails(item, bots, state));
  return block;
}

export function goalView(goal, bots, entries, actions, tab, setTab) {
  const url = "/goals/" + goal.id;
  const last = goal.items.at(-1);
  const buttons = el("div", "actions", link("room/" + goal.id, t("room")));
  if (goal.status !== "closed") {
    const paused = goal.status === "paused";
    const key = paused ? "resume" : "pause";
    buttons.append(button(key, () => actions.act(url, { status: paused ? "active" : "paused" }, "PATCH"), "", key));
    if (!goal.coordinator_id) {
      buttons.append(button("addItem", () => addWork(goal, actions.send), "primary", "plus"));
    } else if (!paused && last?.kind === "coordination" && last.result?.action === "report") {
      buttons.append(button("follow", () => messageForm("follow", "message", last.result.message,
        message => actions.send(url + "/messages", { report_id: last.id, message })), "primary", "reply"));
    }
  }
  const header = el("div", "heading",
    el("div", "grow", el("div", "row eyebrow", t(goal.kind), " / ", "#" + goal.id, pill(goal.status)),
      el("h1", "", goal.title)), buttons);
  const tabs = el("div", "tabs");
  for (const key of ["activity", "results"]) {
    const node = button(key, () => setTab(key), "plain", key);
    node.setAttribute("aria-pressed", key === tab);
    if (key === "results") node.append(el("span", "count", String(goal.work_completed)));
    tabs.append(node);
  }
  const mine = entries.filter(entry => entry.goal_id === goal.id);
  const waiting = new Set(mine.filter(entry => entry.proposal).map(entry => entry.item_id));
  const items = goal.items.filter(item => tab === "results" ?
    item.kind === "work" && item.state === "completed" : !waiting.has(item.id));
  const botByID = new Map(bots.map(bot => [bot.id, bot]));
  const decisions = new Map(goal.decisions.map(d => [d.item_id, d]));
  const events = items.reverse().map(item => {
    const event = timelineItem(item, botByID, decisions.get(item.id));
    if (tab === "results" && !item.review) {
      const report = goal.status === "active" && last?.kind === "coordination" && last.result?.action === "report" ? last : null;
      event.append(button("review", () => reviewItem(item, report, actions.send), "plain", "edit"));
    }
    return event;
  });
  const feed = el("div", "feed",
    goal.status === "paused" ? el("p", "banner", t("pauseHelp")) : null,
    mine.map(entry => notice(entry, bots, actions)), tabs,
    events.length ? el("div", "timeline", events) :
      el("p", "muted", t(tab === "activity" ? "noActivity" : "noResults")));
  return el("section", "", header, el("div", "columns", feed, context(goal, bots, actions.send)));
}
