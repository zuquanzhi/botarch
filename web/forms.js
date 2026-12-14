import { $, el, t, button } from "./ui.js";

export function field(label, input) {
  return el("label", "", t(label), input);
}

export function text(name, maxLength = 4096, multiline = false) {
  const node = el(multiline ? "textarea" : "input");
  Object.assign(node, { name, maxLength, required: true });
  return node;
}

export function number(value, min = -2147483648, max = 2147483647) {
  return Object.assign(el("input"), { type: "number", required: true, min, max, value });
}

export function choice(options) {
  const node = el("select");
  for (const [value, label] of options) node.add(new Option(label, value));
  return node;
}

export function modal(title, submit, controls, save, danger = false) {
  const dialog = $("#dialog");
  const error = el("p", "error");
  error.setAttribute("role", "alert");
  const accept = el("button", danger ? "danger" : "primary", t(submit));
  const heading = el("h2", "", t(title));
  heading.id = "dialog-title";
  const cancel = button("cancel", () => dialog.close(), "plain");
  const form = el("form", "", heading, controls, error, el("div", "actions", cancel, accept));
  form.onsubmit = async event => {
    event.preventDefault();
    if (accept.disabled) return;
    cancel.disabled = accept.disabled = true;
    try {
      await save();
      dialog.close();
    } catch (err) {
      error.textContent = err.message;
      cancel.disabled = accept.disabled = false;
    }
  };
  dialog.oncancel = event => { if (accept.disabled) event.preventDefault(); };
  dialog.onclose = () => form.remove();
  dialog.replaceChildren(form);
  dialog.showModal();
}

function artifactReaders(bots, selected = []) {
  const boxes = bots.map(bot => Object.assign(el("input"), {
    type: "checkbox", checked: selected.includes(bot.id), value: bot.id,
  }));
  const node = el("fieldset", "", el("legend", "", t("futureReaders")), el("p", "muted", t("readerHelp")),
    el("div", "checks", boxes.map((box, i) =>
      el("label", "check", box, bots[i].name + " #" + box.value))));
  return { node, boxes, values: () => boxes.filter(b => b.checked).map(b => Number(b.value)) };
}

export function newGoal(bots, send) {
  const ready = bots.filter(bot => bot.status === "ready" && bot.authenticated);
  const leads = ready.filter(bot => bot.capabilities.includes("coordinate"));
  const caps = [...new Set(ready.flatMap(bot => bot.capabilities))].filter(cap => cap !== "coordinate").sort();
  const title = text("title");
  const request = text("initial_request", 4096, true);
  request.required = false;
  const first = el("div", "", field("initialRequest", request), el("p", "muted small", t("requestHint")));
  const criteria = text("success_criteria", 2048);
  criteria.required = false;
  const budget = number(0, 0, 1e12);
  const adaptive = Object.assign(el("input"), { type: "checkbox" });
  const due = Object.assign(el("input"), { type: "datetime-local" });
  const specialists = ready.filter(bot => bot.capabilities.some(c => c !== "coordinate"));
  const workers = specialists.map(bot => Object.assign(el("input"), { type: "checkbox", value: bot.id }));
  const external = specialists.some(bot => bot.connector);
  const readers = artifactReaders(specialists.filter(bot => !bot.connector));
  const updateReaders = () => {
    const allowed = new Set(workers.filter(box => box.checked).map(box => box.value));
    readers.boxes.forEach(box => {
      box.disabled = !allowed.has(box.value);
      if (box.disabled) box.checked = false;
    });
    readers.node.hidden = !readers.boxes.some(box => !box.disabled);
  };
  updateReaders();
  const roster = el("div", "checks", workers.map((box,i) => {
    const bot = specialists[i];
    return el("label", "check", box, bot.name + " #" + box.value,
      bot.connector ? " · " + t("connector") + " · " + bot.capabilities.join(", ") : null);
  }));
  const access = external ? el("fieldset", "", el("legend", "", t("allowedWorkers")),
    el("p", "muted", t("connectorScope")), roster) : null;
  const advanced = el("details", "settings", el("summary", "", t("settings")), field("criteria", criteria),
    field("goalLimit", budget), field("target", due), el("label", "check", adaptive, t("adaptive")),
    external ? null : [el("p", "muted", t("scope")), roster], readers.node);
  const kind = choice(["work", "life"].map(key => [key, t(key)]));
  const priority = number(0);
  const constraints = text("constraints", 4096, true);
  constraints.required = false;
  const lead = choice([["", t("manual")], ...leads.map(bot => [bot.id, bot.name + " · #" + bot.id])]);
  if (leads.length === 1) lead.value = leads[0].id;
  // Examples only fill the two text fields. No grants or dispatch happen
  // until the owner chooses settings and submits the goal.
  const examples = ["Feedback", "Tasks", "Expenses", "Python"]
    .filter(key => caps.includes("local." + key.toLowerCase()));
  const sample = choice([["", t("chooseExample")], ...examples.map(key => [key, t("sample" + key)])]);
  const example = field("tryExample", sample);
  sample.onchange = () => {
    const key = sample.value;
    title.value = key ? t("sample" + key) : "";
    request.value = key ? t("data" + key) : "";
    kind.value = ["Tasks", "Expenses"].includes(key) ? "life" : "work";
  };
  title.oninput = request.oninput = () => {
    sample.value = "";
    sample.disabled = !!(title.value || request.value);
  };
  const backup = choice([["", t("none")], ...leads.map(bot => [bot.id, bot.name + " · #" + bot.id])]);
  const standby = el("div", "", field("backup", backup), el("p", "muted small", t("backupHelp")));
  const limit = number(1, 1, 100);
  const boxes = caps.map(cap => Object.assign(el("input"), { type: "checkbox", value: cap }));
  const selected = () => boxes.filter(box => box.checked).map(box => box.value);
  const policy = el("fieldset", "", el("legend", "", t("auto")), el("p", "muted", t("autoHelp")),
    el("div", "checks", boxes.map(box => el("label", "check", box, box.value))), field("autoLimit", limit));
  policy.onchange = () => {
    const restricted = workers.some(box => box.checked);
    const available = new Set(specialists.filter((bot, i) => restricted ? workers[i].checked : !bot.connector)
      .flatMap(bot => bot.capabilities));
    for (const box of boxes) {
      box.parentElement.hidden = box.disabled = !available.has(box.value);
      if (box.disabled) box.checked = false;
    }
    policy.hidden = policy.disabled = !lead.value || !boxes.some(box => !box.disabled);
    limit.disabled = !selected().length;
  };
  workers.forEach(box => { box.onchange = () => { updateReaders(); policy.onchange(); }; });
  lead.onchange = () => {
    example.hidden = !examples.length || !leads.some(b => b.name === "desk-lead" && String(b.id) === lead.value);
    first.hidden = !lead.value;
    backup.value = "";
    standby.hidden = !lead.value || leads.length < 2;
    for (const option of backup.options) option.disabled = !!lead.value && option.value === lead.value;
    policy.onchange();
  };
  lead.onchange();
  modal("newGoal", "create", [
    example, field("title", title),
    el("div", "pair", field("kind", kind), field("priority", priority)),
    field("constraints", constraints), field("lead", lead), first, standby, access, policy, advanced,
  ], () => {
    const goal = { title: title.value.trim(), kind: kind.value, priority: priority.valueAsNumber,
      constraints: constraints.value.trim(), success_criteria: criteria.value.trim(), budget_units: budget.valueAsNumber,
      adaptive: adaptive.checked, worker_ids: workers.filter(box => box.checked).map(box => Number(box.value)),
      artifact_readers: readers.values() };
    if (due.value) goal.target_at = new Date(due.value).toISOString();
    if (lead.value) {
      goal.coordinator_id = Number(lead.value);
      if (request.value.trim()) goal.initial_request = request.value;
      if (backup.value) goal.backup_coordinator_id = Number(backup.value);
      goal.auto_capabilities = selected();
      goal.auto_limit = goal.auto_capabilities.length ? limit.valueAsNumber : 0;
    }
    return send("/goals", goal);
  });
}

export function editPriority(goal, bots, send) {
  const readers = artifactReaders(bots.filter(b => goal.worker_ids.includes(b.id) && !b.revoked_at && !b.connector), goal.artifact_readers);
  const priority = number(goal.priority);
  const budget = number(goal.budget_units, 0, 1e12);
  const adaptive = Object.assign(el("input"), { type: "checkbox", checked: goal.adaptive });
  const due = Object.assign(el("input"), { type: "datetime-local" });
  if (goal.target_at) {
    const local = new Date(goal.target_at);
    due.value = new Date(local - local.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }
  const initial = due.value;
  modal("settings", "save", [field("priority", priority), field("goalLimit", budget), field("target", due),
    el("label", "check", adaptive, t("adaptive")), readers.boxes.length ? readers.node : null], () => {
    const update = { priority: priority.valueAsNumber, budget_units: budget.valueAsNumber, adaptive: adaptive.checked };
    if (due.value !== initial) update.target_at = due.value ? new Date(due.value).toISOString() : "";
    const chosen = readers.values();
    if (chosen.length !== goal.artifact_readers.length || chosen.some(id => !goal.artifact_readers.includes(id))) {
      update.artifact_readers = chosen;
    }
    return send("/goals/" + goal.id, update, "PATCH");
  });
}

export function editAutomation(goal, bots, send) {
  const eligible = bots.filter(b => b.authenticated && b.status === "ready" &&
    (goal.worker_ids.length ? goal.worker_ids.includes(b.id) : !b.connector));
  const caps = [...new Set([...goal.auto_capabilities, ...eligible.flatMap(b => b.capabilities)])]
    .filter(cap => cap !== "coordinate").sort();
  const fields = caps.map(cap => Object.assign(el("input"), {
    type: "checkbox", value: cap, checked: goal.auto_capabilities.includes(cap),
  }));
  const total = number(goal.auto_limit, goal.auto_used, 100);
  const remaining = el("strong");
  const update = () => {
    remaining.textContent = t("remainingGrants") + " · " + (fields.some(b => b.checked) ?
      Math.max(0, total.valueAsNumber - goal.auto_used || 0) : 0);
    total.min = fields.some(b => b.checked) ? Math.max(1, goal.auto_used) : goal.auto_used;
  };
  for (const field of fields) field.onchange = update;
  total.oninput = update;
  update();
  modal("futureGrants", "save", [
    el("strong", "", goal.title),
    el("p", "", t("quota") + " · " + goal.auto_used + " / " + goal.auto_limit),
    el("fieldset", "", el("legend", "", t("auto")), el("div", "checks",
      fields.map(box => el("label", "check", box, box.value)))),
    field("autoLimit", total), remaining, el("p", "muted", t("grantHelp")),
  ], () => send("/goals/" + goal.id + "/automation", {
    auto_used: goal.auto_used,
    previous: { auto_limit: goal.auto_limit, auto_capabilities: goal.auto_capabilities },
    next: { auto_limit: total.valueAsNumber, auto_capabilities: fields.filter(b => b.checked).map(b => b.value) },
  }, "PUT"));
}

export function replaceBot(goal, previous, candidates, send) {
  const target = choice([["", t("chooseReplacement")], ...candidates.map(bot =>
    [bot.id, bot.name + " #" + bot.id + " · " + t("units") + " " + bot.cost_units])]);
  target.required = true;
  const pending = goal.items.filter(i => ["queued", "leased"].includes(i.state));
  const review = pending.map(i => el("li", "pre", "#" + i.id + " · " + i.capability + " · " + i.instruction));
  modal("replaceBot", "replaceBot", [
    el("strong", "", goal.title + " · " + previous.name + " #" + previous.id),
    el("p", "muted", t("replacementScope")), field("replacement", target),
    el("h3", "", t("pendingTransfer") + " · " + pending.length),
    pending.length ? el("ul", "", review) : null,
  ], () => send("/goals/" + goal.id + "/replace-bot", {
    from_bot_id: previous.id, to_bot_id: Number(target.value), unfinished_items: pending.map(i => i.id),
  }));
}

export function reviewItem(item, report, send) {
  const rating = number(4, 1, 5);
  const feedback = text("comment", 2048, true);
  const revise = Object.assign(el("input"), { type: "checkbox" });
  modal("review", "save", [el("p", "pre", item.instruction), field("rating", rating), field("comment", feedback),
    report ? el("label", "check", revise, t("revise")) : null], () => send("/items/" + item.id + "/reviews", {
    rating: rating.valueAsNumber, comment: feedback.value.trim(), report_id: revise.checked ? report.id : 0,
  }));
}

export function closeGoal(goal, send) {
  modal("close", "close", [el("strong", "", goal.title), el("p", "", t("closeHelp"))],
    () => send("/goals/" + goal.id, { status: "closed" }, "PATCH"), true);
}

export function addWork(goal, send) {
  const capability = text("capability", 128);
  const instruction = text("instruction", 16384, true);
  modal("addItem", "addItem", [field("capability", capability), field("instruction", instruction)],
    () => send("/goals/" + goal.id + "/items", {
      capability: capability.value.trim(), instruction: instruction.value.trim(),
    }));
}

export function messageForm(action, label, context, send) {
  const message = text("message", 4096, true);
  modal(action, action, [el("p", "pre", context), field(label, message)], () => send(message.value.trim()));
}
