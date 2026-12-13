"""Check a local repository's first-run path. No network unless --submit or --follow is specified."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from review_bot import CHECKS, draft, evaluate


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


def submit(args, facts):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import botarch
    from runner import identity
    secret = os.environ.get("BOTARCH_ADMIN_TOKEN")
    if not secret:
        raise ValueError("Set BOTARCH_ADMIN_TOKEN to submit a review")
    client = botarch.Client(args.url, secret)
    members = {}
    for name, capability in (("project-lead", "coordinate"), ("docs-reader", "docs.audit"),
                             ("community-reader", "community.audit"), ("test-writer", "feedback.draft")):
        path = args.state / (name + ".bot.json")
        bot_id, origin, token = identity(path)
        if origin != args.url:
            raise ValueError("Review team belongs to another server")
        me = botarch.Client(origin, token).get("me")
        if me["id"] != bot_id or me["name"] != name or me["capabilities"] != [capability]:
            raise ValueError("Review team registration changed")
        members[name] = bot_id
    lead = members.pop("project-lead")
    body = json.dumps(dict(profile="project-review-v1", facts=facts), sort_keys=True)
    if args.follow:
        goal = client.get("goals/" + str(args.follow))
        if (goal["coordinator_id"] != lead or set(goal["worker_ids"]) != set(members.values())
                or goal["backup_coordinator_id"] is not None or not goal["items"]):
            raise ValueError("Select a goal created by this review team")
        client.call(f"goals/{args.follow}/messages", {"report_id":goal["items"][-1]["id"],"message":body},204)
        return args.follow
    return client.call("goals", dict(kind="work",title="Improve the first experience of this open source project",
        constraints=body,success_criteria="New users can identify and try the first action, then provide feedback.",
        coordinator_id=lead,worker_ids=list(members.values()),auto_capabilities=list(CHECKS),auto_limit=2),201)["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project",type=Path)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--submit",action="store_true",help="Create an authenticated goal with the review team")
    choice.add_argument("--follow",type=int,help="Send a new snapshot after a completed report")
    parser.add_argument("--state",type=Path,default=Path(".botarch"))
    parser.add_argument("--url",default=os.getenv("BOTARCH_URL","http://127.0.0.1:8080"))
    args = parser.parse_args()
    try:
        facts = inspect(args.project)
        if args.follow is not None and args.follow<=0:
            raise ValueError("Expected a positive goal ID")
        if args.submit or args.follow:
            goal = submit(args, facts)
            print(f"Goal #{goal} created or updated. Follow with python3 botarch.py chat {goal}")
        else:
            print(f"{sum(facts.values())}/{len(facts)} indicators found. These are file and text checks only.")
            print(draft([evaluate(role, facts)["summary"] for role in CHECKS]))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    except Exception as exc:
        parser.error("Could not submit the review. Check the API, identities and latest report. " + type(exc).__name__)


if __name__ == "__main__":
    main()
