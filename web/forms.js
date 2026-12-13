import { $, el, t, button } from "./ui.js";

function field(label, input) {
  return el("label", "", t(label), input);
}

function text(name, maxLength = 4096, multiline = false) {
  const node = el(multiline ? "textarea" : "input");
  Object.assign(node, { name, maxLength, required: true });
  return node;
}

function number(value, min = -2147483648, max = 2147483647) {
  return Object.assign(el("input"), { type: "number", required: true, min, max, value });
}

function choice(options) {
  const node = el("select");
  for (const [value, label] of options) node.add(new Option(label, value));
  return node;
}

function modal(title, submit, controls, save, danger = false) {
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

export function newGoal(bots, send) {
  const ready = bots.filter(bot => bot.status === "ready" && bot.authenticated);
  const leads = ready.filter(bot => bot.capabilities.includes("coordinate"));
  const caps = [...new Set(ready.flatMap(bot => bot.capabilities))].filter(cap => cap !== "coordinate").sort();
  const title = text("title");
  const kind = choice(["work", "life"].map(key => [key, t(key)]));
  const priority = number(0);
  const constraints = text("constraints", 4096, true);
  constraints.required = false;
  const lead = choice([["", t("manual")], ...leads.map(bot => [bot.id, bot.name + " · #" + bot.id])]);
  if (leads.length === 1) lead.value = leads[0].id;
  const backup = choice([["", t("none")], ...leads.map(bot => [bot.id, bot.name + " · #" + bot.id])]);
  const standby = el("div", "", field("backup", backup), el("p", "muted small", t("backupHelp")));
  const limit = number(1, 1, 100);
  const boxes = caps.map(cap => Object.assign(el("input"), { type: "checkbox", value: cap }));
  const selected = () => boxes.filter(box => box.checked).map(box => box.value);
  const policy = el("fieldset", "", el("legend", "", t("auto")), el("p", "muted", t("autoHelp")),
    el("div", "checks", boxes.map(box => el("label", "check", box, box.value))), field("autoLimit", limit));
  policy.onchange = () => {
    policy.hidden = policy.disabled = !lead.value || !caps.length;
    limit.disabled = !selected().length;
  };
  lead.onchange = () => {
    backup.value = "";
    standby.hidden = !lead.value || leads.length < 2;
    for (const option of backup.options) option.disabled = !!lead.value && option.value === lead.value;
    policy.onchange();
  };
  lead.onchange();
  modal("newGoal", "create", [
    field("title", title),
    el("div", "pair", field("kind", kind), field("priority", priority)),
    field("constraints", constraints), field("lead", lead), standby, policy,
  ], () => {
    const goal = { title: title.value.trim(), kind: kind.value, priority: priority.valueAsNumber,
      constraints: constraints.value.trim() };
    if (lead.value) {
      goal.coordinator_id = Number(lead.value);
      if (backup.value) goal.backup_coordinator_id = Number(backup.value);
      goal.auto_capabilities = selected();
      goal.auto_limit = goal.auto_capabilities.length ? limit.valueAsNumber : 0;
    }
    return send("/goals", goal);
  });
}

export function editPriority(goal, send) {
  const priority = number(goal.priority);
  modal("priority", "save", [field("priority", priority)],
    () => send("/goals/" + goal.id, { priority: priority.valueAsNumber }, "PATCH"));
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
