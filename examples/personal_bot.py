#!/usr/bin/env python3
"""Small offline specialists for short, deliberately supplied text samples."""
import ast
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from planner import delegate, report, trimmed


ROLES = {
    "feedback": r"feedback|user reports?|反馈|反饋|フィードバック|利用者の声",
    "tasks": r"\btasks?\b|to.?do|errands|待办|任务清单|日程|タスク|やること",
    "expenses": r"expenses?|spending|receipts?|开支|账单|支出|报销|家計|経費",
    "python": r"\bpython\b|python代码|python片段|pythonコード",
}
TITLES = {
    "feedback": ("Feedback by topic", "反馈主题", "フィードバックの分類"),
    "tasks": ("Open tasks by priority", "待办优先级", "優先度順のタスク"),
    "expenses": ("Expenses by category", "分类开支", "分類別の支出"),
    "python": ("Python syntax check", "Python 语法检查", "Python 構文確認"),
}
HELP = {
    "feedback": ("Enter one feedback comment per line.", "每行输入一条反馈。", "フィードバックを 1 行ずつ入力してください。"),
    "tasks": ("Enter one task per line, optionally prefixed P1, P2 or P3.", "每行一项待办，可在行首标注 P1、P2 或 P3。", "タスクを 1 行ずつ入力します。先頭に P1、P2、P3 を指定できます。"),
    "expenses": ("Enter category,amount per line in one unit, e.g. Books,12.50", "每行输入类别和金额，使用同一单位。例如 书籍,12.50", "同じ単位で費目と金額を 1 行ずつ入力してください。例 書籍,12.50"),
    "python": ("Paste a short Python snippet. It will only be parsed.", "粘贴一小段 Python 代码，只解析语法，不执行。", "短い Python コードを入力してください。構文のみ解析します。"),
}


def language(title):
    if re.search(r"[\u3040-\u30ff]", title):
        return 2
    return 1 if re.search(r"[\u3400-\u9fff]", title) else 0


def route(title, request):
    # Route on the owner's goal, never on text inside feedback or source code.
    matches = [name for name, pattern in ROLES.items() if re.search(pattern, title, re.I)]
    if len(matches) == 1:
        return matches[0], request
    first, _, rest = request.partition("\n")
    return (first.strip().lower(), rest) if first.strip().lower() in ROLES else (None, request)


def coordinate(job):
    ctx = job["context"]
    title = ctx["title"]
    lang = language(title)
    history = ctx["history"]
    start = next((i + 1 for i in range(len(history) - 1, -1, -1)
                  if history[i]["kind"] == "coordination" and (history[i]["result"] or {}).get("action") == "report"), 0)
    previous = history[:start]
    history = history[start:]
    last = history[-1] if history else {}
    if last.get("decision") == "rejected" or last.get("state") == "cancelled":
        return report(("Stopped at your request.", "已按你的要求停止本轮。", "依頼によりこの回を停止しました。")[lang])
    done = [i for i in history if i["kind"] == "work" and i["state"] == "completed"]
    if done:
        analyst = done[0]
        result = analyst["result"]
        if not isinstance(result, dict) or not isinstance(result.get("summary"), str):
            return report(("Check the specialist's result.", "请核对专业 Bot 的结果。", "担当の結果を確認してください。")[lang])
        if done[-1]["capability"] == "local.write":
            message = result["summary"] + "\n" + done[-1]["result"].get("summary", "")
            prior = next((i for i in reversed(previous) if i["capability"] == analyst["capability"]
                          and i["state"] == "completed"), None)
            if prior and isinstance(prior["result"], dict):
                message += "\n" + ("Previously · ", "上轮 · ", "前回 · ")[lang] + prior["result"].get("summary", "")
            return report(message)
        if "local.write" not in ctx["capabilities"]:
            return report(result["summary"] + "\n" + ("Writer unavailable.", "写作 Bot 不可用。", "執筆役が不在です。")[lang])
        return delegate("local.write", json.dumps(result, ensure_ascii=False),
                        ("Save the checked figures as a private Markdown file.",
                         "将整理结果保存为私有 Markdown 文件。", "結果を非公開の Markdown ファイルに保存します。")[lang])
    if last.get("state") == "blocked":
        if sum(i["state"] == "blocked" for i in history) >= 2:
            return report(last["result"]["message"])
        return dict(action="ask", message=last["result"]["message"])
    request = ctx["round_request"]
    if last.get("decision") == "answered":
        request = last["reply"]
    name, body = route(title, request)
    if not name:
        prompt = ("Start the first line with feedback, tasks, expenses or python. Put the sample below it.",
                  "请在首行单独写 feedback、tasks、expenses 或 python，再另起一行输入样例。",
                  "最初の行に feedback、tasks、expenses または python を入力し、次の行に資料を追加してください。")[lang]
        return report(prompt) if last.get("decision") == "answered" else dict(action="ask", message=prompt)
    if not body.strip() or body == title or len(body.encode()) > 1200:
        prompt = HELP[name][lang] + (" Limit 1,200 bytes.", " 最多 1,200 字节。", " 上限 1,200 バイト。")[lang]
        return report(prompt) if last.get("decision") == "answered" else dict(action="ask", message=prompt)
    cap = "local." + name
    if cap not in ctx["capabilities"]:
        return report(("No available specialist for ", "当前没有可用的专业 Bot · ", "利用できる担当がいません · ")[lang] + cap)
    plan = [TITLES[name][lang], ("Save a private Markdown file", "保存私有 Markdown 文件", "非公開の Markdown ファイルを保存")[lang]]
    instruction = json.dumps(dict(lang=lang, text=body), ensure_ascii=False)
    if len(instruction.encode()) > 2600:
        return report(HELP[name][lang])
    return dict(delegate(cap, instruction, plan[0]), plan=plan)


def feedback(lines, lang):
    topics = [
        (r"install|setup|安装|启动|インストール", ("Setup", "安装启动", "導入")),
        (r"docs?|guide|readme|文档|说明|手順|説明", ("Documentation", "文档", "資料")),
        (r"slow|hang|fail|crash|报错|卡住|崩溃|错误|遅い|失敗", ("Reliability", "稳定性", "安定性")),
        (r"request|support|希望|建议|新增|要望|ほしい", ("Requests", "功能建议", "要望")),
    ]
    counts = Counter(next((names[lang] for pattern, names in topics if re.search(pattern, line, re.I)),
                          ("Other", "其他", "その他")[lang]) for line in lines)
    topic, count = counts.most_common(1)[0]
    summary = (f"Most frequent topic · {topic} ({count}/{len(lines)})",
               f"出现最多的主题为{topic}，共 {count}/{len(lines)} 条。",
               f"最多の話題は「{topic}」です。{len(lines)} 件中 {count} 件。")[lang]
    return summary, [f"{key} · {value}" for key, value in counts.most_common()]


def tasks(lines, lang):
    todo = []
    for line in lines:
        if re.match(r"^(?:-\s*)?\[[xX]\]", line):
            continue
        line = re.sub(r"^(?:-\s*)?\[ \]\s*", "", line)
        match = re.fullmatch(r"(?:[pP]([1-3])\s+)?(.+)", line)
        if not match:
            raise ValueError()
        todo.append((match[1] or "2", match[2]))
    todo.sort(key=lambda item: item[0])
    count = len(todo)
    summary = (f"{count} open tasks. P1 comes first.", f"有 {count} 项待办，按 P1 优先排列。",
               f"未完了は {count} 件です。P1 を優先します。")[lang]
    return summary, [f"P{p} · {line}" for p, line in todo]


def expenses(lines, lang):
    amounts = {}
    for line in lines:
        match = re.fullmatch(r"([^,，]{1,32})[,，]\s*([0-9]{1,10}(?:\.[0-9]{1,2})?)", line)
        if not match or not match[1].strip():
            raise ValueError()
        name = match[1].strip()
        amounts[name] = amounts.get(name, Decimal(0)) + Decimal(match[2])
    total = sum(amounts.values())
    summary = (f"Total {total:.2f} across {len(lines)} entries.", f"共 {len(lines)} 笔，合计 {total:.2f}。",
               f"{len(lines)} 件の合計は {total:.2f} です。")[lang]
    return summary, [f"{key} · {value:.2f}" for key, value in sorted(amounts.items(), key=lambda pair: -pair[1])]


def python_summary(text, lang):
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        return (f"Syntax error on line {error.lineno}.", f"第 {error.lineno} 行存在语法错误。",
                f"{error.lineno} 行目に構文エラーがあります。")[lang], [error.msg]
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    documented = sum(ast.get_docstring(node) is not None for node in functions)
    return (("Parsed without execution.", "语法解析通过，未执行代码。", "実行せずに構文を確認しました。")[lang],
            [f"{('Functions','函数','関数')[lang]} · {len(functions)}",
             f"{('With docstrings','含文档字符串','説明付き')[lang]} · {documented}"])


def analyze(name, data):
    text, lang = data["text"], data["lang"]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    try:
        if not lines or len(lines) > 24 or len(text.encode()) > 1200:
            raise ValueError()
        if name == "python":
            summary, details = python_summary(text, lang)
        else:
            summary, details = {"feedback": feedback, "tasks": tasks, "expenses": expenses}[name](lines, lang)
        output = dict(topic=name, lang=lang, summary=summary, lines=details)
        if len(json.dumps(output, ensure_ascii=False).encode()) > 2600:
            raise ValueError()
        return output
    except (ValueError, RecursionError):
        return dict(botarch_blocker=HELP[name][lang] + (" Up to 24 lines.", " 最多 24 行。", " 24 行まで。")[lang])


def write(data):
    name, lang = data["topic"], data["lang"]
    # Keep the supplied strings in a literal block. Markdown links, HTML
    # and nested fences must not become active document content.
    body = "\n".join([data["summary"], "", *data["lines"]])
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", body)), default=0))
    document = f"# {TITLES[name][lang]}\n\n{fence}text\n{body}\n{fence}\n"
    filename = name + ".md"
    summary = (f"Saved {filename} in Messages & memory.", f"已在“消息与记忆”中保存 {filename}。",
               f"「メッセージと記憶」に {filename} を保存しました。")[lang]
    return dict(result=dict(summary=summary, sha256=hashlib.sha256(document.encode()).hexdigest()),
                botarch_handoff=dict(artifacts=[dict(title=filename, content=document)]))


def process(job):
    if job["kind"] == "coordination":
        return coordinate(job)
    name = job["capability"].removeprefix("local.")
    data = json.loads(job["instruction"])
    return write(data) if name == "write" else analyze(name, data)


if __name__ == "__main__":
    print(json.dumps(process(json.load(sys.stdin)), ensure_ascii=False))
