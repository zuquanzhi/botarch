#!/usr/bin/env python3
"""Offline specialists. Inputs are booleans or local observations, never file paths."""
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
    return ("Local adoption review\n" + "\n".join("- " + text for text in findings) +
            "\nFirst-run test: Ask a new user to explain the project, start the example and find the first result. "
            "Record where they stop, the exact confusing step and whether they would try it again. "
            "Keep credentials, private data and raw logs out of feedback.")


if __name__ == "__main__":
    job = json.load(sys.stdin)
    role = job["capability"]
    if role == "feedback.draft":
        out = {"draft": draft(job["instruction"].splitlines()[1:])}
    else:
        out = evaluate(role, json.loads(job["instruction"]))
    print(json.dumps(out, ensure_ascii=False))
