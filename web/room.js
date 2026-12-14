import { el, t, button, pill, date, link } from "./ui.js";
import { modal, field, number, text, choice } from "./forms.js";
import { requestForm } from "./control.js";

function checklist(title, options, selected = []) {
  const boxes = options.map(([id]) => Object.assign(el("input"), { type: "checkbox", value: id, checked: selected.includes(id) }));
  const node = el("fieldset", "", el("legend", "", t(title)), el("div", "checks",
    boxes.map((box, i) => el("label", "check", box, options[i][1]))));
  return { node, values: () => boxes.filter(b => b.checked).map(b => Number(b.value)) };
}

function sendForm(goal, recipients, send) {
  const target = choice([["", t("group")], ...recipients]);
  const body = text("body", 2048, true);
  const key = crypto.randomUUID();
  modal("updates", "send", [field("to", target), field("content", body), el("p", "muted", t("mailHint"))],
    () => send("/goals/" + goal.id + "/thread", {
      kind: "note", body: body.value.trim(), client_id: key,
      to: target.value ? [Number(target.value)] : [], broadcast: !target.value,
    }));
}

function noteForm(data, kind, send, note) {
  const { goal, goals, bots } = data;
  const title = text("title", 160);
  const source = text("source", 512);
  const content = text("content", kind === "artifact" ? 32768 : 4096, true);
  const readers = checklist("readers", bots.filter(b => !b.revoked_at && b.authenticated && !b.connector)
    .map(b => [b.id, b.name + " #" + b.id]), note?.visible_to);
  const share = checklist("shareGoals", goals.filter(g => g.id !== goal.id && g.status !== "closed")
    .map(g => [g.id, g.title]), note?.shared_goals);
  const fields = [];
  if (note) {
    content.value = note.content;
    fields.push(el("strong", "", note.title + " · v" + note.version));
  } else {
    fields.push(field("subject", title), field("source", source));
    if (kind === "artifact") {
      const file = Object.assign(el("input"), { type: "file", accept: ".txt,.md,.csv,.json,text/plain" });
      file.onchange = async () => {
        const selected = file.files[0];
        if (!selected) return;
        file.setCustomValidity("");
        try {
          if (selected.size > 32768) throw new Error();
          const value = new TextDecoder("utf-8", { fatal: true }).decode(await selected.arrayBuffer());
          if (value.includes("\0")) throw new Error();
          content.value = value;
          if (!title.value) title.value = selected.name.slice(0, 150);
        } catch {
          file.setCustomValidity(t("attachmentError"));
          file.reportValidity();
        }
      };
      fields.push(field("artifact", file));
    }
  }
  fields.push(field("content", content), el("p", "muted", t("privateNote")), readers.node, share.node);
  modal(note ? "edit" : kind === "memory" ? "addNote" : "addFile", "save", fields, () => {
    const body = { content: content.value, visible_to: readers.values(), shared_goals: share.values() };
    return note ? send("/knowledge/" + note.id, { ...body, version: note.version }, "PATCH") :
      send("/goals/" + goal.id + "/knowledge", { ...body, kind, title: title.value.trim(), source: source.value.trim() });
  });
}

function download(note) {
  const url = URL.createObjectURL(new Blob([note.content], { type: "text/plain;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  const extension = note.title.toLowerCase().endsWith(".md") ? ".md" : ".txt";
  a.download = "botarch-" + note.id + "-v" + note.version + extension;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function noteView(data, actions, note) {
  const buttons = el("div", "actions");
  const path = "/knowledge/" + note.id;
  if (note.goal_id === data.goal.id) {
    buttons.append(button("edit", () => noteForm(data, note.kind, actions.send, note), "", "edit"),
      button("revoke", () => modal("revoke", "revoke", [el("strong", "", note.title), el("p", "", t("privateNote"))],
        () => actions.send(path, { version: note.version, revoke: true }, "PATCH"), true), "plain"));
  }
  buttons.append(button("download", () => download(note), "plain"));
  const revisions = el("div");
  buttons.append(button("history", async () => {
    try {
      const versions = await actions.get(path + "/versions");
      if (buttons.isConnected) revisions.replaceChildren(...versions.map(v =>
        el("details", "", el("summary", "", "v" + v.version + " · ", date(v.created_at)), el("pre", "result", v.content))));
    } catch { revisions.textContent = t("failed"); }
  }, "plain"));
  return el("article", "panel summary",
    el("div", "row", el("strong", "grow", note.title), pill(note.kind), "v" + note.version),
    el("p", "", t("source") + " · " + note.source + " · #" + note.goal_id +
      (note.source_item_id ? " / #" + note.source_item_id : "")),
    el("p", "", t("readers") + " · " + (note.visible_to.map(id => "#" + id).join(", ") || t("none"))),
    el("pre", "result preview", note.content), buttons, revisions);
}

function scheduleForm(goal, previous, send) {
  const next = Object.assign(el("input"), { type: "datetime-local", required: true });
  const start = previous?.remaining ? new Date(previous.next_at) : new Date(Date.now() + 3600000);
  next.value = new Date(start - start.getTimezoneOffset()*60000).toISOString().slice(0,16);
  const interval = number(previous?.every_seconds ? Math.ceil(previous.every_seconds/60) : 1440, 1, 525600);
  const runs = number(previous?.remaining || 1, 1, 100);
  const prompt = text("instruction", 4096, true);
  prompt.value = previous?.instruction || "";
  modal("setReview", "save", [field("when", next),
    el("div", "pair", field("remaining", runs), field("interval", interval)), field("instruction", prompt),
    el("p", "muted", t("reviewHint"))],
    () => send("/goals/" + goal.id + "/schedule", { next_at: new Date(next.value).toISOString(),
      remaining: runs.valueAsNumber, every_seconds: runs.valueAsNumber === 1 ? 0 : interval.valueAsNumber*60,
      instruction: prompt.value.trim() }, "PUT"));
}

export function room(data, actions) {
  const { goal, bots, messages, notes, agenda } = data;
  const open = goal.status !== "closed";
  const members = new Set([goal.coordinator_id, goal.backup_coordinator_id, ...goal.worker_ids,
    ...goal.items.flatMap(i => i.attempts.map(a => a.bot_id))]);
  const targets = bots.filter(b => members.has(b.id) && b.status === "ready" && b.authenticated && !b.connector)
    .map(b => [b.id, b.name + " #" + b.id]);
  const header = el("div", "heading", el("div", "grow", link("goal/" + goal.id, "← " + t("open")),
    el("h1", "", goal.title)), pill(goal.status));
  const feed = el("div", "feed", el("div", "row sub", el("h2", "grow", t("updates")),
    targets.length && open ? button("send", () => sendForm(goal, targets, actions.send), "", "reply") : null));
  if (!messages.length) feed.append(el("p", "muted", t("noData")));
  for (const m of [...messages].reverse()) {
    const from = m.from_bot ? bots.find(b => b.id === m.from_bot)?.name : t("owner");
    feed.append(el("article", "panel summary", el("div", "row", el("strong", "grow", from),
      pill(m.kind), date(m.created_at)), el("p", "pre", m.body),
      el("div", "small muted", m.recipients.map(r => "#" + r.bot_id + " " +
        t(r.acknowledged_at ? "ack" : Date.parse(m.expires_at) < Date.now() ? "expired" : "pendingAck")).join(" · "))));
  }
  const results = el("div");
  const search = Object.assign(el("input"), { type: "search", placeholder: t("search") });
  search.setAttribute("aria-label", t("search"));
  const filter = () => {
    const query = search.value.trim().toLowerCase();
    const matching = notes.filter(n => (n.title + " " + n.content).toLowerCase().includes(query));
    results.replaceChildren(...matching.map(n => noteView(data, actions, n)));
    if (!matching.length) results.append(el("p", "muted", t("noData")));
  };
  search.oninput = filter;
  filter();
  feed.append(el("div", "row sub", el("h2", "grow", t("knowledge")),
    open ? button("addNote", () => noteForm(data, "memory", actions.send), "", "plus") : null,
    open ? button("addFile", () => noteForm(data, "artifact", actions.send)) : null),
    search, results);
  const side = el("div", "context");
  if (goal.coordinator_id) {
    const sched = agenda.schedule;
    const panel = el("div", "panel summary", el("h3", "", t("scheduled")), el("p", "", t("reviewHint")));
    if (sched?.remaining) panel.append(date(sched.next_at), el("p", "pre", sched.instruction),
      el("p", "", t("remaining") + " · " + sched.remaining));
    if (open) panel.append(button("setReview", () => scheduleForm(goal, sched, actions.send), "", "plus"));
    if (sched?.remaining) panel.append(button("removeReview", () =>
      actions.act("/goals/" + goal.id + "/schedule", undefined, "DELETE"), "plain"));
    side.append(panel, el("div", "panel summary", el("h3", "", t("pendingEvents")),
      open ? button("queue", () => requestForm(data.goals, actions.send, goal.id), "primary", "reply") : null,
      agenda.events.map(event => el("p", "pre", event.message, " · ",
        event.turn_id ? "#" + event.turn_id : t(goal.status === "closed" ? "cancelled" : "queued")))));
  }
  side.append(el("div", "panel summary", el("h3", "", t("participants")),
    targets.map(([,name]) => el("p", "", name)), el("p", "muted", t("mailHint"))));
  return el("section", "", header, el("div", "columns", feed, side));
}
