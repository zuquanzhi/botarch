// Drive the real personal preset through a private browser with synthetic inputs.
const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const { chromium } = require(process.env.BOTARCH_PLAYWRIGHT_CORE);
const base = process.argv[2];
const admin = process.env.BOTARCH_ADMIN_TOKEN;

async function read(path) {
  const response = await fetch(base + "/v1/" + path, { redirect: "error",
    headers: { Authorization: "Bearer " + admin } });
  assert.equal(response.status, 200);
  return response.json();
}

async function exercise(browser) {
  const page = await browser.newPage({ locale: "zh-CN", viewport: { width: 1280, height: 840 } });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", req => {
    if (!req.url().startsWith(base + "/") || req.url().includes(admin)) errors.push("unexpected request");
  });
  const click = name => page.getByRole("button", { name, exact: true }).click();
  await page.goto(base);
  await page.locator("#token").fill(admin);
  await page.locator("#token").press("Enter");
  await page.locator("#new-goal").click();
  await page.getByLabel("试用本地样例").selectOption("Expenses");
  assert.equal(await page.locator("[name=title]").inputValue(), "汇总示例开支");
  assert.equal(await page.locator("dialog input[type=checkbox]:checked").count(), 0);
  await click("创建目标");
  const approval = cap => page.locator("section.notice").filter({ hasText: cap })
    .getByRole("button", { name: "仅批准本次" });
  await approval("local.expenses").click();
  await approval("local.write").waitFor();
  const [goal] = await read("goals");
  assert.equal(goal.work_completed, 1);
  assert.equal(goal.auto_used, 0);
  const path = "goals/" + goal.id;
  assert.deepEqual(await read(path + "/knowledge"), []);
  await approval("local.write").click();
  await page.getByText("已在“消息与记忆”中保存 expenses.md。", { exact: false }).first().waitFor();
  await page.getByRole("link", { name: "消息与记忆", exact: true }).click();
  const [file] = await Promise.all([page.waitForEvent("download"), click("下载")]);
  const body = await readFile(await file.path(), "utf8");
  await file.delete();
  const [note] = await read(path + "/knowledge");
  assert.equal(body, note.content);
  assert.deepEqual(note.visible_to, []);
  assert.ok(body.includes("40.10") && body.includes("书籍 · 34.50") && body.includes("交通 · 5.60"));
  for (let i = 0; i < 60; i++) {
    if ((await read("overview"))[0].open_report_id) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  const [final] = await read("overview");
  assert.ok(final.open_report_id && final.status === "active");
  assert.equal(final.work_completed, 2);
  assert.deepEqual(errors, []);
  assert.ok(!(await page.content()).includes(admin));
  console.log("PASS Chinese personal workspace, two approvals, precise totals and matching browser download");
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BOTARCH_CHROME, headless: true,
    args: ["--disable-background-networking"] });
  try { await exercise(browser); }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
