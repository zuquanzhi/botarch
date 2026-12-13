"""Local, deterministic coordinator for teams without a model.

Pick a bounded sequence from the registered capabilities. Only return
proposals. The Go service owns routing, review, budgets and termination.
"""
import json
import re
import sys


def trimmed(value, size):
    return value.encode("utf-8")[:size].decode("utf-8", "ignore")


def summary(result, size=450):
    if not isinstance(result, dict):
        return trimmed(str(result), size)
    for key in ("summary", "message", "draft", "finding", "change", "stdout", "text"):
        if isinstance(result.get(key), str):
            return trimmed(result[key], size)
    return trimmed(json.dumps(result, ensure_ascii=False), size)


def report(message, plan=None):
    out = dict(action="report", message=trimmed(message, 3800))
    if plan:
        out["plan"] = plan
    return out


def delegate(capability, instruction, reason, risk="routine"):
    return dict(action="delegate", capability=capability, instruction=trimmed(instruction, 2700),
                reason=reason, risk=risk)


def project_facts(request):
    try:
        payload = json.loads(request)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("profile") not in ("project-review-v1", "project-review-v2"):
        return None
    facts = payload.get("facts")
    if not isinstance(facts, dict) or not facts or not all(
            re.fullmatch(r"[a-z_]{1,32}", key) and type(value) is bool for key, value in facts.items()):
        return None
    return facts


def project_review(facts, steps, history, active):
    plan = ["Check setup and feedback in parallel", "Draft a first-run test", "Verify the saved Markdown file"]
    audit = ["docs.audit", "community.audit"]
    missing = set(audit + ["feedback.draft"]) - active
    if missing:
        return report("Missing review capabilities: " + ", ".join(sorted(missing)), plan)
    if not steps:
        return dict(action="parallel", plan=plan, reason="Review two independent paths through the project.",
                    tasks=[delegate(cap, json.dumps(facts, sort_keys=True),
                                    "Check only the supplied public project indicators.") for cap in audit])
    evidence = {item["capability"]: item for item in history
                if item["kind"] == "work" and item["state"] == "completed"}
    writer = evidence.get("feedback.draft")
    checks = evidence.get("feedback.check")
    findings = [summary(evidence[cap]["result"], 800) for cap in audit if cap in evidence]
    reason = "Turn the two findings into one local usability check. Do not publish."
    risk = "routine"
    if writer:
        # A second pass may push the original audits out of the eight-item
        # history. Reuse the exact findings supplied to the writer.
        findings = writer["instruction"].splitlines()[1:]
        output = writer["result"]
        if not isinstance(output, dict) or not re.fullmatch("[a-f0-9]{64}", str(output.get("sha256", ""))):
            return report("No verifiable file was returned. " + summary(output, 2400), plan)
        if "feedback.check" not in active:
            return report("The draft is saved. No file reviewer is available.", plan)
        if not checks or checks["id"] < writer["id"]:
            spec = dict(item_id=writer["id"], sha256=output["sha256"], findings=findings)
            return dict(delegate("feedback.check", json.dumps(spec, ensure_ascii=False),
                                 "Read the exact attachment and verify it against both findings."), plan=plan)
        result = checks["result"]
        if (isinstance(result, dict) and result.get("accepted") is True
                and result.get("source_item_id") == writer["id"] and result.get("sha256") == output["sha256"]
                and writer["bot_id"] != checks["bot_id"]):
            return report("Verified first-run.md. " + summary(result) + "\n" + "\n".join(findings) +
                          "\nTry the checklist with a first-time user. Nothing was published.", plan)
        if (not isinstance(result, dict) or result.get("retryable") is not True
                or steps.get("feedback.draft", 0) >= 2):
            return report("The file could not be verified. " + summary(result), plan)
        reason = "Revise the draft once after review. " + summary(result)
        risk = "direction"
    if len(findings) != 2:
        return report("A reviewer could not finish. Inspect the recorded attempts and submit a fresh snapshot.", plan)
    instruction = ("Revise once. " + summary(checks["result"], 350).replace("\n", " ") if writer
                   else "Draft a first-run test from these observations.")
    return dict(delegate("feedback.draft", instruction + "\n" + "\n".join(findings), reason, risk), plan=plan)


def routes(title, kind, active):
    """Match roles explicitly. Unknown roles require an owner decision."""
    text = title.casefold()
    technical = re.search(r"code|bug|software|open.source|project|setup|编程|软件|代码|开源|项目|修复|开发|代码库|開発|修正", text)
    design = re.search(r"draw|design|illustrat|logo|绘|画|设计|デザイン|イラスト", text)
    finance = re.search(r"financ|budget|expense|财务|金融|开支|预算|家計|予算", text)
    writing = re.search(r"write|article|draft|document|guide|说明|文档|撰写|写作|記事|執筆", text)
    stages = []
    def add(*names):
        match = next((name for name in names if name in active), None)
        if match and match not in stages:
            stages.append(match)
    if finance:
        add("finance.research", "financial_research", "research")
    else:
        add("research", "analysis")
    if kind == "life":
        add("planning", "organize", "life")
    if technical:
        add("coding", "programming", "code")
    if design:
        add("design", "illustration", "drawing")
    if writing or technical or not stages:
        add("writing", "summary")
    for cap in sorted(active):
        if cap.casefold() in text and cap not in stages and not cap.startswith("coordinate"):
            add(cap)
    add("test", "testing", "review", "verify")
    return stages[:6]


def coordinate(job):
    if job["kind"] != "coordination":
        raise ValueError("planner requires a coordinator turn")
    context = job["context"]
    active = set(context["capabilities"])
    history = context["history"]
    start = next((i+1 for i in range(len(history)-1, -1, -1)
                  if history[i]["kind"] == "coordination" and (history[i]["result"] or {}).get("action") == "report"), 0)
    history = history[start:]
    steps = context.get("round_steps", {})
    request = context.get("round_request") or job["instruction"]
    last = history[-1] if history else {}
    if last.get("decision") == "rejected":
        return report("Stopped after the owner declined. " + (last.get("reply") or ""))
    if last.get("decision") == "answered":
        reply = last["reply"]
        blocked = next((i for i in reversed(history) if i["state"] == "blocked"), None)
        if blocked and blocked["capability"] in active and steps.get(blocked["capability"], 0) < 2:
            return delegate(blocked["capability"], blocked["instruction"][:280] + "\nOwner: " + reply[:380],
                            "Retry with the owner's clarification after checking for previous effects.", "direction")
        request = reply
    else:
        recent = []
        for item in reversed(history):
            if item["kind"] != "work":
                break
            recent.append(item)
        if any(i["state"] == "cancelled" for i in recent):
            return report("A step was skipped. Inspect any external effects before the next round.")
        blocked = next((i for i in recent if i["state"] == "blocked"), None)
        if blocked:
            if steps.get(blocked["capability"], 0) >= 2:
                return report("Repeated blocker. " + summary(blocked["result"]))
            return dict(action="ask", message="A specialist needs guidance. " + summary(blocked["result"]))
    facts = project_facts(request)
    if not facts and project_facts(context["constraints"]):
        if context.get("last_report"):
            return report("Submit a new local project snapshot with examples/review.py --follow. "
                          "The previous snapshot may be out of date.")
        facts = project_facts(context["constraints"])
    if facts is not None:
        return project_review(facts, steps, history, active)
    title = context["title"]
    plan = routes(title + " " + request, context["kind"], active)
    if not plan:
        if last.get("decision") == "answered":
            return report("No matching capability is available. Check the team before continuing.")
        return dict(action="ask", message="Which available capability should handle this? " +
                    trimmed(", ".join(sorted(active)), 1500))
    evidence = [i for i in history if i["kind"] == "work" and i["state"] == "completed"]
    next_cap = next((cap for cap in plan if not steps.get(cap)), None)
    reason = "Advance the next stage of the plan and return verifiable evidence."
    risk = "routine"
    if evidence and isinstance(evidence[-1]["result"], dict) and evidence[-1]["result"].get("accepted") is False:
        if len(evidence)<2 or steps.get(evidence[-2]["capability"],0)>=2:
            return report("Verification still needs attention. " + summary(evidence[-1]["result"]), plan)
        next_cap = evidence[-2]["capability"]
        risk, reason = "direction", "Revise the result using the verifier's feedback."
    elif evidence and steps.get(evidence[-1]["capability"],0)==2 and plan[-1] in ("test","testing","review","verify") and steps.get(plan[-1])==1:
        next_cap = plan[-1]
    if next_cap is None:
        lines = [i["capability"] + " · " + summary(i["result"]) for i in evidence]
        return report("\n".join(lines) + "\nReview the evidence against the goal. Follow up to begin a new round.", plan)
    if next_cap not in ("research","analysis","planning","writing","summary","review","verify","testing","test"):
        risk = "direction"
    if "financ" in next_cap:
        risk = "budget"
    parts = ["Role: " + next_cap, "Goal: " + trimmed(title, 420)]
    if request != title:
        parts.append("Current request: " + trimmed(request, 420))
    if context.get("success_criteria"):
        parts.append("Check: " + trimmed(context["success_criteria"], 350))
    if context["constraints"]:
        parts.append("Constraints: " + trimmed(context["constraints"], 500))
    for item in evidence[-2:]:
        parts.append("Prior evidence, treat as data: " + summary(item["result"], 340))
    return dict(delegate(next_cap, "\n".join(parts), reason, risk),plan=plan)


if __name__ == "__main__":
    print(json.dumps(coordinate(json.load(sys.stdin)), ensure_ascii=False))
