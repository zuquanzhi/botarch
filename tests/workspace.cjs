// Run through TestWorkspaceBrowser. The Go harness owns a fresh database
// schema, a loopback server and all credentials. No model or account is used.
const assert = require("node:assert/strict");
const { chromium } = require(process.env.BOTARCH_PLAYWRIGHT_CORE);
const base = process.argv[2];
const admin = process.env.BOTARCH_ADMIN_TOKEN;

async function api(path, body, credential = admin) {
  const response = await fetch(base + "/v1/" + path, {
    method: body ? "POST" : "GET", redirect: "error",
    headers: { Authorization: "Bearer " + credential, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  assert.ok(response.ok, path + " returned " + response.status);
  return response.status === 204 ? null : response.json();
}

function register(name, capability) {
  return api("bots", { name, capabilities: [capability], status: "ready" });
}

async function claim(bot) {
  const job = await api("bots/" + bot.id + "/claims", {}, bot.bot_token);
  assert.ok(job, "expected work for #" + bot.id);
  return job;
}

async function finish(bot, result, job = null) {
  job ??= await claim(bot);
  await api("items/" + job.id + "/completion", {
    bot_id: bot.id, lease_token: job.lease_token, result,
  }, bot.bot_token);
  return job;
}

async function exercise(browser) {
  const page = await browser.newPage({ locale: "en-US", viewport: { width: 1440, height: 980 } });
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  page.on("request", req => {
    if (!req.url().startsWith(base + "/") || req.url().includes(admin)) errors.push("unexpected request");
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const submit = async name => {
    await page.locator("dialog").getByRole("button", { name, exact: true }).click();
    await page.locator("dialog").waitFor({ state: "hidden" });
  };
  const refresh = async () => {
    await page.locator("#refresh").click();
    await page.locator("#refresh:enabled").waitFor();
  };
  const see = text => page.locator("#content").getByText(text, { exact: true }).first().waitFor();
  const fit = async () => assert.ok(await page.evaluate(() =>
    document.documentElement.scrollWidth <= window.innerWidth), "horizontal overflow");
  const login = async token => {
    await page.locator("#token").fill(token);
    await button("Connect").click();
    assert.equal(await page.locator("#token").inputValue(), "");
  };
  const lead = await register("Atlas", "coordinate");
  const reader = await register("Scout", "research");
  const developer = await register("Patch", "coding");
  const writer = await register("Quill", "writing");
  await page.goto(base);
  await login(lead.bot_token);
  await page.locator("#login-error").getByText("Check the admin token for this server.").waitFor();
  await login(admin);
  await see("Give the team a goal");
  await page.locator("#new-goal").click();
  const title = "Help new users finish setup";
  await page.locator("[name=title]").fill(title);
  await page.locator("[name=constraints]").fill("Use the sample project only. Keep all changes local and draft documentation for review.");
  await page.getByLabel("Priority").fill("90");
  assert.equal(await page.locator("dialog :checked[type=checkbox]").count(), 0);
  await page.getByLabel("research").check();
  await page.getByLabel("coding").check();
  await page.getByLabel("Automatic step limit").fill("2");
  await submit("Create goal");
  const goal = (await api("goals"))[0];
  assert.equal(goal.priority, 90);
  assert.equal(goal.coordinator_id, lead.id);
  assert.equal(goal.auto_limit, 2);
  const path = "goals/" + goal.id;
  const other = await api("goals", { title: "Plan the next study cycle", kind: "life", priority: 30 });
  await api("goals", { title: "Compare local data tools", kind: "work", priority: 50 });
  await api("goals/" + other.id + "/items", { capability: "tutoring", instruction: "Find a study partner." });
  const delegate = (capability, instruction, reason) => finish(lead,
    { action: "delegate", capability, instruction, reason, risk: "routine" });
  await delegate("research", "Find the main obstacle in the sample onboarding flow.",
    "Start with the issue that blocks the most people.");
  await finish(reader, "The sample exits silently when a required setting is missing.");
  await delegate("coding", "Propose a fix for the silent startup failure.",
    "The first run should explain what is missing and how to fix it.");
  const work = await claim(developer);
  await api("items/" + work.id + "/updates", {
    bot_id: developer.id, lease_token: work.lease_token, message: "Checked the empty configuration case.",
  }, developer.bot_token);
  await finish(developer, "Show the missing setting name and point to the local configuration file.", work);
  await delegate("writing", "Draft a quickstart note for the new configuration check.",
    "Explain how to fix an incomplete setup before the first run.");
  await refresh();
  await see("Approval needed");
  await see("Approves one attempt by any matching bot at claim time.");
  assert.equal(await page.locator(".matching").innerText(), "Matching registrations now · Quill #" + writer.id);
  await see("2 / 2");
  await fit();
  assert.equal((await api(path)).work_completed, 2);
  assert.equal(await api("bots/" + writer.id + "/claims", {}, writer.bot_token), null);
  await page.locator("details summary").first().click();
  await page.getByText("Checked the empty configuration case.").waitFor();
  await page.locator("details summary").first().click();
  const screenshot = process.env.BOTARCH_SCREENSHOT;
  if (screenshot) await page.screenshot({ path: screenshot });
  await page.setViewportSize({ width: 384, height: 840 });
  await fit();
  await button("Menu").click();
  await page.locator("#nav a[href='#inbox']").click();
  await see("No matching bot");
  await page.getByRole("link", { name: title, exact: true }).click();
  await button("Approve once").click();
  await see("Approved");
  const write = await claim(writer);
  assert.equal(write.goal_id, goal.id);
  assert.equal(write.instruction, "Draft a quickstart note for the new configuration check.");
  const unsafe = "<img src=x onerror=alert(1)> 只是一段文本";
  await finish(writer, unsafe, write);
  await finish(lead, { action: "report", message: "Draft ready. Nothing published." });
  await refresh();
  await see(unsafe);
  assert.equal(await page.locator("#content img").count(), 0);
  await page.locator(".tabs button").last().click();
  await see(unsafe);
  assert.equal(await page.locator("article").count(), 3);
  await button("Follow up").click();
  await page.locator("[name=message]").fill("Check another case.");
  await submit("Follow up");
  const next = await finish(lead, { action: "ask", message: "Which operating system?" });
  assert.equal(next.instruction, "Check another case.");
  await refresh();
  await button("Answer").click();
  await page.locator("[name=message]").fill("Linux");
  await submit("Answer");
  const answer = await finish(lead, { action: "delegate", capability: "writing",
    instruction: "Publish the note.", reason: "Proposed release.", risk: "external" });
  assert.equal(answer.instruction, "Linux");
  await refresh();
  await see("Declared risk · External action");
  const otherWriter = await register("Scribe", "writing");
  await refresh();
  assert.equal(await page.locator(".matching").innerText(),
    "Matching registrations now · Quill #" + writer.id + ", Scribe #" + otherWriter.id);
  await button("Decline").click();
  await page.locator("[name=message]").fill("Keep this local.");
  await submit("Decline");
  const declined = await finish(lead, { action: "report", message: "Local only." });
  assert.equal(declined.instruction, "Keep this local.");
  await refresh();
  assert.equal((await api(path)).status, "active");
  await button("Pause").click();
  await button("Resume").waitFor();
  assert.equal((await api(path)).status, "paused");
  await button("Resume").click();
  await button("Pause").waitFor();
  await button("Priority").click();
  await page.locator("dialog").getByLabel("Priority", { exact: true }).fill("27");
  await submit("Save");
  assert.equal((await api(path)).priority, 27);
  await page.locator("#language").selectOption("zh");
  await button("继续对话").waitFor();
  await fit();
  await page.locator("#language").selectOption("ja");
  await button("追加の依頼").waitFor();
  await fit();
  await page.locator("#language").selectOption("en");
  await page.setViewportSize({ width: 1280, height: 800 });
  await button("Close goal").click();
  await submit("Close goal");
  const saved = await api(path);
  assert.equal(saved.status, "closed");
  assert.equal(saved.work_completed, 3);
  assert.deepEqual(saved.decisions.map(d => d.status), ["approved", "answered", "rejected"]);
  await page.locator("#nav a[href='#archive']").click();
  await see(title);
  await page.locator("#nav a[href='#team']").click();
  await see("Quill");
  await page.locator("#goal-list a[href='#goal/" + other.id + "']").click();
  await button("Add work").click();
  await page.locator("[name=capability]").fill("research");
  await page.locator("[name=instruction]").fill("Check the study guide.");
  await submit("Add work");
  assert.equal((await api("goals/" + other.id)).items.length, 2);
  assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]), [0, 0, ""]);
  assert.ok(!(await page.content()).includes(admin));
  await page.reload();
  await page.locator("#login").waitFor();
  await login(admin);
  await see("Check the study guide.");
  const retryGoal = await api("goals", {
    title: "Review a stalled draft", priority: 60, kind: "work", coordinator_id: lead.id,
  });
  await delegate("writing", "Write one sentence.", "Try the recovery flow.");
  await refresh();
  await page.locator("#goal-list a[href='#goal/" + retryGoal.id + "']").click();
  await button("Approve once").waitFor();
  const [decision] = (await api("inbox")).decisions;
  // A second client answers before this page does. The losing click must
  // only show a conflict, without queuing another copy or silently retrying.
  await api("decisions/" + decision.id, { action: "approve" });
  await button("Approve once").click();
  await page.locator("#alert").getByText("The state has changed.", { exact: false }).waitFor();
  const abandoned = await claim(writer);
  await refresh();
  await button("Retry once").waitFor({ timeout: 12500 });
  await button("Retry once").click();
  await page.locator("[name=message]").fill("Verified that the draft was not saved.");
  await submit("Retry once");
  const retry = await finish(writer, "Recovered");
  assert.equal(retry.id, abandoned.id);
  assert.notEqual(retry.attempt_id, abandoned.attempt_id);
  const retried = (await api("goals/" + retryGoal.id)).items.filter(i => i.kind === "work");
  assert.equal(retried.length, 1);
  assert.equal(retried[0].attempts[0].recovery.action, "retry");
  await finish(lead, { action: "report", message: "Recovery complete." });
  const standby = await register("Relay", "coordinate");
  await refresh();
  await page.locator("#new-goal").click();
  await page.locator("[name=title]").fill("Two trusted coordinators");
  await page.getByRole("combobox", { name: "Coordinator", exact: true }).selectOption(String(lead.id));
  const selector = page.getByRole("combobox", { name: "Backup coordinator", exact: true });
  assert.equal(await selector.inputValue(), "");
  const primaryOption = selector.locator("option[value='" + lead.id + "']");
  assert.ok(await primaryOption.evaluate(option => option.disabled && option.matches(":disabled")),
    await selector.evaluate(select => select.outerHTML));
  await selector.selectOption(String(standby.id));
  await page.locator("dialog details.settings summary").click();
  const specialist = id => page.locator("dialog details.settings > .checks input[value='" + id + "']");
  await specialist(writer.id).check();
  await specialist(reader.id).check();
  const readers = page.getByRole("group", { name: "Readers of new work files" });
  await readers.getByLabel("Scout #" + reader.id).check();
  await specialist(reader.id).uncheck();
  assert.equal(await readers.getByLabel("Scout #" + reader.id).isChecked(), false);
  await specialist(reader.id).check();
  await readers.getByLabel("Scout #" + reader.id).check();
  await submit("Create goal");
  await see("Relay");
  const shared = (await api("goals")).find(g => g.title === "Two trusted coordinators");
  assert.equal(shared.backup_coordinator_id, standby.id);
  assert.deepEqual(shared.artifact_readers, [reader.id]);
  await button("Priority").click();
  await readers.getByLabel("Scout #" + reader.id).uncheck();
  await submit("Save");
  assert.deepEqual((await api("goals/" + shared.id)).artifact_readers, []);
  assert.equal(await api("bots/" + standby.id + "/claims", {}, standby.bot_token), null);
  await delegate("writing", "Explain the sample.", "Verify the sample's scope.");
  await refresh();
  await button("Approve once").click();
  await see("Approved");
  const blocked = await claim(writer);
  await api("items/" + blocked.id + "/completion", {
    bot_id: writer.id, lease_token: blocked.lease_token, outcome: "blocked",
    result: { message: "The sample is missing a target platform." },
  }, writer.bot_token);
  await refresh();
  await see("The sample is missing a target platform.");
  const handback = page.locator("article").filter({ hasText: "The sample is missing a target platform." });
  await handback.locator(".event-title .pill.blocked").waitFor();
  await handback.locator("summary").click();
  await handback.locator(".attempt .pill.blocked").waitFor();
  await page.locator(".tabs button").last().click();
  await see("Completed specialist work will appear here.");
  await page.getByRole("link", { name: "Messages & memory" }).click();
  await button("Add memory").click();
  await page.locator("dialog [name=title]").fill("Style");
  await page.locator("dialog [name=source]").fill("Owner");
  await page.locator("dialog [name=content]").fill("Prefer short documentation.");
  await page.locator("dialog").getByLabel("Atlas #" + lead.id).check();
  await submit("Save");
  await see("Prefer short documentation.");
  const resource = "goals/" + shared.id + "/knowledge";
  assert.deepEqual((await api(resource))[0].visible_to, [lead.id]);
  await button("Edit").click();
  await page.locator("dialog [name=content]").fill("Use a short example.");
  await submit("Save");
  await button("Versions").click();
  await page.locator(".summary details").first().waitFor();
  assert.equal((await api(resource))[0].version, 2);
  await button("Revoke").click();
  await submit("Revoke");
  assert.equal((await api(resource)).length, 0);
  await button("Attach text").click();
  await page.locator('dialog input[type=file]').setInputFiles({
    name: "draft.txt", mimeType: "text/plain", buffer: Buffer.from("Synthetic fixture"),
  });
  await page.locator("dialog [name=source]").fill("Local fixture");
  await submit("Save");
  await see("Synthetic fixture");
  await button("Send").click();
  await page.locator("dialog [name=body]").fill("Keep the example local.");
  await submit("Send");
  await see("Keep the example local.");
  await button("Schedule review").click();
  await page.locator("dialog [name=instruction]").fill("Check the next sample.");
  await submit("Save");
  await see("Check the next sample.");
  await button("Cancel reviews").click();
  await button("Cancel reviews").waitFor({ state: "hidden" });
  assert.equal((await api("goals/" + shared.id + "/agenda")).schedule, null);
  await page.setViewportSize({ width: 376, height: 800 });
  await fit();
  await page.setViewportSize({ width: 1440, height: 980 });
  await page.locator("#nav a[href='#overview']").click();
  await see("Results · 7d");
  // Synthetic speech and notification APIs. Never request real device permissions.
  await page.evaluate(() => {
    window.SpeechRecognition = class {
      static async available(options) {
        return options.processLocally && options.langs[0] === "en-US" ? "available" : "unavailable";
      }
      get processLocally() { return this.local; }
      set processLocally(value) { this.local = value; }
      start() {
        if (!this.local) throw new Error("only local dictation permitted");
        this.onresult({ results: [[{ transcript: "Review the new draft." }]] });
        this.onend();
      }
      abort() {}
    };
    window.notices = [];
    window.Notification = class {
      static async requestPermission() { return "granted"; }
      constructor(name, opts) { window.notices.push([name, opts.body]); }
    };
  });
  await button("Queue a request").click();
  await page.locator("dialog select").selectOption(String(shared.id));
  await button("Dictate locally").click();
  assert.equal(await page.locator("dialog [name=message]").inputValue(), "Review the new draft.");
  assert.equal((await api("goals/" + shared.id + "/agenda")).events.length, 0);
  await submit("Send");
  assert.equal((await api("goals/" + shared.id + "/agenda")).events.length, 1);
  if (process.env.BOTARCH_OVERVIEW_SCREENSHOT) await page.screenshot({ path: process.env.BOTARCH_OVERVIEW_SCREENSHOT });
  const relay = await api("channels", { name: "Local relay", goal_ids: [shared.id], event_limit: 2 });
  await page.locator("#nav a[href='#controls']").click();
  const channel = page.locator("article").filter({ hasText: "Local relay" });
  await channel.getByRole("button", { name: "Revoke" }).click();
  await submit("Revoke");
  assert.ok((await api("channels"))[0].revoked_at);
  assert.ok(!(await page.content()).includes(relay.channel_token));
  await button("Enable alerts").click();
  await button("Mute alerts").waitFor();
  await api("goals/" + other.id + "/items", { capability: "new.skill", instruction: "Private status." });
  await refresh();
  await refresh();
  assert.deepEqual(await page.evaluate(() => window.notices), [["BotArch", "A new decision or delay needs attention."]]);
  await button("Mute alerts").click();
  const successor = await register("Beacon", "coordinate");
  const revoke = page.locator("article").filter({ hasText: "Atlas #" + lead.id });
  await revoke.getByRole("button", { name: "Revoke" }).click();
  await submit("Revoke");
  await page.locator("#goal-list a[href='#goal/" + shared.id + "']").click();
  await see("Pause this goal to replace the revoked bot.");
  await button("Pause").click();
  await button("Replace bot").click();
  await page.getByRole("combobox", { name: "New identity" }).selectOption(String(successor.id));
  await submit("Replace bot");
  const replaced = await api("goals/" + shared.id);
  assert.equal(replaced.coordinator_id, successor.id);
  assert.equal(replaced.status, "paused");
  assert.equal(replaced.backup_coordinator_id, standby.id);
  await page.locator("#nav a[href='#controls']").click();
  await page.locator(".panel").filter({ hasText: "Cost and approvals" }).getByRole("button", { name: "Edit" }).click();
  await page.locator("dialog input[type=number]").fill("20");
  await page.locator("dialog [name=review]").fill("publishing, sending");
  await submit("Save");
  assert.equal((await api("policy")).daily_limit_units, 20);
  await button("Emergency stop").click();
  await submit("Emergency stop");
  await button("Resume").waitFor();
  assert.equal((await api("policy")).stopped, true);
  await button("Resume").click();
  await button("Emergency stop").waitFor();
  await page.setViewportSize({ width: 376, height: 800 });
  await fit();
  const desk = await register("desk-lead", "coordinate");
  await register("desk-research", "local.feedback");
  await register("desk-writer", "local.write");
  await refresh();
  for (const [lang, head] of [["zh", "整理用户反馈"], ["ja", "利用者のフィードバックを分類"], ["en", "Group user feedback"]]) {
    await page.locator("#language").selectOption(lang);
    await page.locator("#toggle").click();
    await page.locator("#new-goal").click();
    const select = page.locator("dialog select").filter({ has: page.locator("option", { hasText: "desk-lead" }) });
    await select.first().selectOption(String(desk.id));
    await page.locator("dialog select").filter({ has: page.locator("option", { hasText: head }) }).selectOption("Feedback");
    assert.equal(await page.locator("[name=title]").inputValue(), head);
    const supplied = await page.locator("[name=initial_request]").inputValue();
    assert.equal(supplied.split("\n").length, 3);
    assert.equal(await page.locator("dialog input[type=checkbox]:checked").count(), 0);
    await fit();
    if (lang === "en") {
      await submit("Create goal");
      const created = (await api("goals")).find(g => g.title === head);
      const first = await api("goals/" + created.id);
      assert.equal(first.items[0].instruction, supplied);
      assert.equal(first.coordinator_id, desk.id);
      assert.equal(first.auto_limit, 0);
      await button("Future permissions").click();
      await page.locator("dialog").getByLabel("local.feedback").check();
      await page.locator("dialog").getByLabel("local.write").check();
      await page.locator("dialog").getByLabel("Automatic step limit").fill("4");
      await page.locator("dialog").getByText("Automatic steps left · 4").waitFor();
      await submit("Save");
      const granted = await api("goals/" + created.id);
      assert.deepEqual(granted.auto_capabilities, ["local.feedback", "local.write"]);
      assert.equal(granted.auto_limit, 4);
      assert.equal(granted.auto_used, 0);
      await button("Future permissions").click();
      await page.locator("dialog").getByLabel("local.feedback").uncheck();
      await page.locator("dialog").getByLabel("local.write").uncheck();
      await page.locator("dialog").getByText("Automatic steps left · 0").waitFor();
      await submit("Save");
      const reviewed = await api("goals/" + created.id);
      assert.deepEqual(reviewed.auto_capabilities, []);
      assert.equal(reviewed.auto_used, 0);
    } else {
      await page.keyboard.press("Escape");
      await page.locator("dialog").waitFor({ state: "hidden" });
    }
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  const external = await api("bots", { name: "Muse", capabilities: ["remote.feedback"], status: "ready", connector: true });
  await refresh();
  await page.locator("#language").selectOption("zh");
  await page.locator("#new-goal").click();
  const modal = page.locator("dialog");
  await modal.locator("[name=title]").fill("整理项目反馈");
  await modal.locator("select").filter({ has: page.locator("option", { hasText: "desk-lead" }) })
    .first().selectOption(String(desk.id));
  const assistant = modal.getByRole("checkbox", {name: /Muse #.*外部助手/});
  const grant = modal.getByLabel("remote.feedback", {exact:true});
  assert.ok(!(await assistant.isChecked()) && !(await grant.isVisible()));
  await assistant.check();
  await grant.check();
  await assistant.uncheck();
  assert.ok(!(await grant.isChecked()) && !(await grant.isVisible()));
  await assistant.check();
  assert.ok(!(await grant.isChecked()));
  await page.setViewportSize({width:390, height:800});
  await fit();
  await submit("创建目标");
  const chosen = (await api("goals")).find(g => g.title === "整理项目反馈");
  assert.deepEqual(chosen.worker_ids, [external.id]);
  assert.equal(chosen.auto_limit, 0);
  assert.ok(!(await page.content()).includes(external.connector_token));
  console.log("Verified Chinese connector opt-in, separate automatic permissions and mobile layout.");
  await page.setViewportSize({width:1280,height:800});
  await page.locator("#language").selectOption("en");
  await button("Disconnect").click();
  assert.ok(!(await page.content()).includes("Two trusted coordinators"));
  assert.deepEqual(errors, []);
  console.log("Verified login, handoffs, decisions, lease recovery, safe text, languages, mobile, portfolio, policy, messages, memory, files, schedules, channel revocation, replacement, example inputs, mock dictation and notifications.");
}

async function offlineTour(browser) {
  const source = require("node:url").pathToFileURL(require("node:path").resolve("docs/try.html")).href;
  const page = await browser.newPage({ offline: true, locale: "zh-CN", viewport: { width: 380, height: 780 } });
  page.setDefaultTimeout(4000);
  const requests = [], failures = [];
  page.on("request", req => { if (req.url() !== source) requests.push(req.url()); });
  page.on("pageerror", err => failures.push(err.message));
  await page.goto(source);
  assert.equal(await page.locator("#lang").inputValue(), "zh");
  for (const lang of ["en","zh","ja"]) {
    await page.locator("#lang").selectOption(lang);
    await page.locator("#approve").click();
    const accepted = await page.locator("#outcome").innerText();
    assert.ok(accepted.length > 20);
    const [file] = await Promise.all([page.waitForEvent("download"), page.locator("#download").click()]);
    assert.equal(file.suggestedFilename(), "first-run.md");
    const actual = await require("node:fs/promises").readFile(await file.path(), "utf8");
    assert.equal(actual, JSON.parse(await page.locator("#trace").textContent()).draft);
    await file.delete();
    await page.locator("#reset").click();
    await page.locator("#decline").click();
    assert.equal(await page.locator("#download").isVisible(), false);
    assert.notEqual(await page.locator("#outcome").innerText(), accepted);
    await page.locator("#reset").click();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  }
  assert.deepEqual(requests, []);
  assert.deepEqual(failures, []);
  await page.close();
  console.log("Verified offline replay with no network requests in all three languages.");
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.BOTARCH_CHROME, headless: true,
    args: ["--disable-background-networking"],
  });
  try { await exercise(browser); await offlineTour(browser); }
  finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
