#!/usr/bin/env python3
"""Deterministic offline example of the JSON worker protocol. No tools or models."""
import json
import sys


def delegate(capability, instruction, reason):
    return dict(action="delegate", capability=capability, risk="routine",
                instruction=instruction, reason=reason)


def coordinate(job):
    history = job["context"]["history"]
    if not history:
        return delegate("research", "Identify the main problem in the onboarding fixture.",
                        "Prioritize the obstacle that affects new users.")
    last = history[-1]
    if last["state"] == "blocked":
        return dict(action="ask", message="A step stopped: " + last["result"]["message"] +
                    " What should the team check next?")
    if last.get("decision") == "rejected" or last["state"] == "cancelled":
        return dict(action="report", message="Stopped the proposed step. No changes were published.")
    if last.get("decision") == "answered":
        return delegate("research", "Check this concern in the onboarding fixture: " + last["reply"][:800],
                        "Use the user's answer to guide the next review.")
    if last["capability"] == "research":
        return delegate("coding", "Suggest a fix for: " + last["result"]["finding"],
                        "Turn the research finding into a concrete change.")
    if last["capability"] == "coding":
        return delegate("writing", "Draft a setup note using: " + last["result"]["change"],
                        "Describe the fix so a first-time user can try it.")
    if last["capability"] == "writing":
        return dict(action="report", message=last["result"]["draft"] + " No changes were published.")
    return dict(action="ask", message="Which onboarding problem should we investigate in the sample next?")


def run(job):
    if job["kind"] == "coordination":
        return coordinate(job)
    if job["capability"] == "research":
        return {"finding": "The sample exits without explaining the missing setting."}
    if job["capability"] == "coding":
        return {"change": "Show the missing setting name and suggest a local config file."}
    if job["capability"] == "writing":
        return {"draft": "Create your local configuration and fill in the setting shown on startup."}
    raise ValueError("unknown example capability")


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin))))
