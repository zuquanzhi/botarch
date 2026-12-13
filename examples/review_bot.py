#!/usr/bin/env python3
"""Offline specialists. Inputs are booleans or local observations, never file paths."""
import hashlib
import json
import sys


CHECKS = {
    "docs.audit": {
        "readme": "Add a README with the project's purpose and first action.",
        "start": "Give new users a quickstart section.",
        "commands": "Include a copyable command in the README.",
        "preview": "Offer a screenshot or an offline preview before setup.",
        "checks": "Document how to confirm that setup worked.",
    },
    "community.audit": {
        "license": "Ask the owner to choose and publish a license.",
        "contributing": "Explain how to propose and test a change.",
        "feedback": "Offer a first-run feedback template.",
        "ci": "Make automated checks discoverable.",
    },
}


def evaluate(role, facts):
    checks = CHECKS[role]
    missing = [name for name in checks if not facts.get(name)]
    findings = [checks[name] for name in missing]
    return dict(checked=len(checks), missing=missing,
                summary=" ".join(findings) if findings else "All listed indicators were found for " + role + ".")


def draft(findings):
    return ("# First-run usability test\n\n"
            "Can a new user reach the first useful result without help?\n\n"
            "## Project checks\n\n" + "\n".join("- " + text for text in findings) +
            "\n\n## Try the project\n\n"
            "- [ ] Explain what this project does in your own words.\n"
            "- [ ] Start the example using only the public instructions.\n"
            "- [ ] Find the first result and explain how to tell whether it worked.\n"
            "- [ ] Find where to send feedback without submitting it.\n\n"
            "## What to record\n\n"
            "Note the first confusing step, what you expected, what happened and whether you would try again.\n\n"
            "Keep credentials, private data and raw logs out of feedback.\n")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify(spec, artifacts):
    """Inspect the bytes actually delivered to this identity, independent of the writer's result."""
    candidates = [a for a in artifacts if a.get("source_item_id") == spec["item_id"]
                  and a["title"] == "first-run.md" and a.get("content")]
    if len(candidates) != 1 or digest(candidates[0]["content"]) != spec["sha256"]:
        return dict(accepted=False, retryable=False, summary="The exact draft is unavailable or changed.")
    artifact = candidates[0]
    text = artifact["content"]
    tests = {
        "project findings": len(spec["findings"]) == 2 and all("- " + f in text for f in spec["findings"]),
        "first-run checklist": text.startswith("# ") and text.count("\n- [ ] ") >= 4,
        "feedback instructions": "first confusing step" in text and "without submitting" in text,
        "privacy reminder": "Keep credentials, private data and raw logs out of feedback." in text,
    }
    missing = [key for key, passed in tests.items() if not passed]
    return dict(accepted=not missing, retryable=bool(missing), artifact_id=artifact["id"],
                version=artifact["version"], source_item_id=artifact["source_item_id"],
                sha256=digest(text), checks=tests,
                summary="Missing " + ", ".join(missing) if missing else "All four document checks passed.")


if __name__ == "__main__":
    job = json.load(sys.stdin)
    role = job["capability"]
    if role == "feedback.draft":
        text = draft(job["instruction"].splitlines()[1:])
        out = dict(result=dict(summary="Prepared first-run.md for local review.", sha256=digest(text)),
                   botarch_handoff=dict(artifacts=[dict(title="first-run.md", content=text)]))
    elif role == "feedback.check":
        out = verify(json.loads(job["instruction"]), job.get("artifacts", []))
    else:
        out = evaluate(role, json.loads(job["instruction"]))
    print(json.dumps(out, ensure_ascii=False))
