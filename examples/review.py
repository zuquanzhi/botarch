"""Inspect a local project's first-run path or work with a loopback BotArch team."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from review_bot import CHECKS, digest, draft, evaluate, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def inspect(root):
    if not root.is_dir():
        raise ValueError("Expected a local project directory")

    def regular(name):
        path = root / name
        return path.is_file() and not path.is_symlink()

    def config(folder):
        path = root / ".github" / folder
        if not path.is_dir() or path.is_symlink() or path.parent.is_symlink():
            return False
        return any(p.is_file() and not p.is_symlink() and p.suffix.lower() in (".yml", ".yaml", ".md")
                   for p in path.iterdir())

    docs = ""
    if regular("README.md"):
        with (root / "README.md").open("rb") as source:
            docs = source.read(262144).decode("utf-8", errors="replace")
    return dict(
        readme=bool(docs.strip()),
        start=bool(re.search(r"^#{1,4}\s*.*(?:quick\s*start|getting started|install|快速|安装|クイック)", docs, re.I|re.M)),
        commands=bool(re.search(r"^```(?:bash|shell|sh|powershell|console)\s*\n\S",docs,re.I|re.M)),
        preview=bool(re.search(r"!\[.+?\]\(|<img\b|offline tour", docs,re.I)),
        checks=bool(re.search(r"verify|verification|self.check|run the tests|验收|検証", docs, re.I)),
        license=any(regular(name) for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")),
        contributing=regular("CONTRIBUTING.md"),
        feedback=config("ISSUE_TEMPLATE"), ci=config("workflows"),
    )


def connect(args):
    import botarch
    secret = os.environ.get("BOTARCH_ADMIN_TOKEN")
    if not secret:
        raise ValueError("Set BOTARCH_ADMIN_TOKEN for the authenticated workspace")
    return botarch.Client(args.url, secret)


def submit(args, facts):
    client = connect(args)
    import botarch
    from runner import identity
    members = {}
    for name, capability in (("project-lead", "coordinate"), ("docs-reader", "docs.audit"),
                             ("community-reader", "community.audit"), ("test-writer", "feedback.draft"),
                             ("test-reviewer", "feedback.check")):
        path = args.state / (name + ".bot.json")
        bot_id, origin, token = identity(path)
        if origin != args.url:
            raise ValueError("Review team belongs to another server")
        me = botarch.Client(origin, token).get("me")
        if me["id"] != bot_id or me["name"] != name or me["capabilities"] != [capability]:
            raise ValueError("Review team registration changed")
        members[name] = bot_id
    lead = members.pop("project-lead")
    body = json.dumps(dict(profile="project-review-v2", facts=facts), sort_keys=True)
    readers = [members["test-reviewer"]]
    if args.follow:
        goal = client.get("goals/" + str(args.follow))
        if (goal["coordinator_id"] != lead or set(goal["worker_ids"]) != set(members.values())
                or goal["artifact_readers"] != readers or goal["backup_coordinator_id"] is not None or not goal["items"]):
            raise ValueError("Select a goal created by this review team")
        client.call(f"goals/{args.follow}/messages", {"report_id":goal["items"][-1]["id"],"message":body},204)
        return args.follow
    spec = dict(kind="work",title="Help more people try this project",
        constraints=body,success_criteria="New users can identify and try the first action, then provide feedback.",
        coordinator_id=lead,worker_ids=list(members.values()),artifact_readers=readers,
        auto_capabilities=[*CHECKS, "feedback.check"],auto_limit=3 * (args.rounds or 1))
    if args.watch_file:
        from review_watch import provision
        return provision(args, client, spec)
    return client.call("goals", spec, 201)["id"]


def verified_file(client, goal_id):
    goal = client.get(f"goals/{goal_id}")
    if len(goal["items"]) < 4:
        raise ValueError("Wait for a verified report")
    writer, _, review, report = goal["items"][-4:]
    result = review.get("result")
    if (report["kind"] != "coordination" or report["state"] != "completed"
            or report["result"].get("action") != "report" or writer["capability"] != "feedback.draft"
            or review["capability"] != "feedback.check" or review["state"] != "completed"
            or review["bot_id"] not in goal["artifact_readers"] or review["bot_id"] == writer["bot_id"]
            or not isinstance(result, dict) or result.get("accepted") is not True
            or result.get("source_item_id") != writer["id"]):
        raise ValueError("The latest round has no verified file")
    for note in client.get(f"goals/{goal_id}/knowledge"):
        if (note["goal_id"] == goal_id and note["id"] == result["artifact_id"]
                and note["source_item_id"] == writer["id"] and note["source_bot_id"] == writer["bot_id"]
                and note["version"] == result["version"] and note["title"] == "first-run.md"
                and digest(note["content"]) == result["sha256"] == writer["result"].get("sha256")):
            repeated = verify(json.loads(review["instruction"]), [note])
            if repeated == result and repeated["accepted"]:
                return note["content"]
    raise ValueError("The verified file was changed, revoked or is unavailable")


def save(path, text):
    if path.suffix.lower() != ".md":
        raise ValueError("Choose a new .md file")
    with path.open("x", encoding="utf-8", newline="\n") as output:
        output.write(text)
    print(f"Wrote {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, nargs="?", default=Path("."))
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--submit",action="store_true",help="Create an authenticated goal with the review team")
    choice.add_argument("--follow",type=int,help="Send a new snapshot after a completed report")
    choice.add_argument("--export", type=int, metavar="GOAL_ID", help="Export only the latest independently verified file")
    choice.add_argument("--watch", type=Path, metavar="IDENTITY", help="Queue fresh snapshots when indicators change")
    parser.add_argument("--watch-file", type=Path, help="Create a bounded watcher identity with --submit and --rounds")
    parser.add_argument("--rounds", type=int, help="Initial round plus 1–32 possible changes")
    parser.add_argument("--ttl-days", type=int, help="Watcher lifetime, defaults to one day")
    parser.add_argument("--interval", type=int, help="Seconds between checks, at least 60, default 300")
    parser.add_argument("--once", action="store_true", help="Check the watcher once and exit")
    parser.add_argument("--out", type=Path, help="Write to a new Markdown file without overwriting anything")
    parser.add_argument("--state",type=Path,default=Path(".botarch"))
    parser.add_argument("--url",default=os.getenv("BOTARCH_URL","http://127.0.0.1:8080"))
    args = parser.parse_args()
    try:
        if args.watch_file or args.rounds is not None or args.ttl_days is not None:
            if (not args.submit or not args.watch_file or not 2 <= (args.rounds or 0) <= 33
                    or args.ttl_days is not None and not 1 <= args.ttl_days <= 365):
                raise ValueError("Use --submit --watch-file PATH --rounds 2..33 and optionally --ttl-days 1..365")
        if (args.once or args.interval is not None) and not args.watch:
            raise ValueError("--once and --interval are for --watch")
        if args.watch:
            if args.out or args.interval is not None and args.interval < 60:
                raise ValueError("Use --watch without --out and choose an interval of at least 60 seconds")
            from review_watch import watch
            watch(args, inspect)
            return
        if args.export is not None:
            if args.export < 1 or not args.out:
                raise ValueError("Use --export GOAL_ID with --out FILE.md")
            save(args.out, verified_file(connect(args), args.export))
            return
        if args.out and (args.submit or args.follow):
            raise ValueError("Use --export after the team has reported")
        facts = inspect(args.project)
        if args.follow is not None and args.follow<=0:
            raise ValueError("Expected a positive goal ID")
        if args.submit or args.follow:
            goal = submit(args, facts)
            print(f"Goal #{goal} created or updated. Follow with python3 botarch.py chat {goal}")
        else:
            print(f"{sum(facts.values())}/{len(facts)} indicators found. These are file and text checks only.")
            text = draft([evaluate(role, facts)["summary"] for role in CHECKS])
            if args.out:
                save(args.out, text)
            else:
                print(text)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    except Exception as exc:
        parser.error("Could not submit the review. Check the API, identities and latest report. " + type(exc).__name__)


if __name__ == "__main__":
    main()
