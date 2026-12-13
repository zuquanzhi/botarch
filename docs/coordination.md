# How BotArch coordinates a goal

[Overview](../README.md) · [Run a team](runner.md) · [HTTP reference](api.md)

A **goal** records an outcome, category, priority and constraints. A **work item** describes one operation that needs a capability. An **attempt** records one acquisition of that item. A **decision** is a question or a request to approve a particular proposal. These records survive an API restart and a closed browser tab.

A goal without a coordinator accepts explicit work items from the owner. A goal with a coordinator starts a sequence of turns. Several goals can advance concurrently. Each coordinated goal has one next step at a time.

```mermaid
flowchart TD
    Goal["Owner creates a goal"] --> Turn["Coordinator reviews this goal"]
    Turn -->|delegate| Gate{"Routine, allowed and within limit?"}
    Gate -->|Yes| Work["Eligible specialist claims work"]
    Gate -->|No| Review["Owner reviews the exact proposal"]
    Review -->|Approve once| Work
    Review -->|Decline with feedback| Turn
    Work -->|Result saved| Turn
    Work -->|Reports missing input| Turn
    Turn -->|ask| Question["Owner answers"]
    Question --> Turn
    Turn -->|report| Report["Round ends · goal stays active"]
    Report -->|Owner follows up| Turn
```

## What the coordinator sees

The administrator names a registered `coordinate` bot when creating the goal. Only that identity can claim its coordination turns unless the owner explicitly grants a second identity access through `backup_coordinator_id`. The backup must be different, ready and capable of coordination. An upgrade leaves it unset on existing goals.

A backup becomes eligible when a coordination lease expires or when a queued turn is at least two minutes old. The primary remains eligible. Either one must acquire the item in PostgreSQL, and the normal slot, deadline and attempt limits still apply. A busy or slow coordinator with a valid lease keeps it. Each new turn starts with the primary again.

The coordinator receives the current instruction and a `context` object containing the goal title, category, constraints, priority, available specialist capabilities, preauthorized capabilities, remaining automatic steps and the last eight completed, blocked or cancelled items in chronological order. Entries include an item's source, reason, result and any decision, reply or skip explanation. The full timeline is available to the administrator.

Specialists get their own instructions, reasons and reference IDs. They do not receive the coordinator's history. Include the relevant finding in a handoff, such as the missing setting in a setup failure. Keep private chat content, unrelated goals and secrets out of instructions and results. Review who runs the receiving adapter before sharing sensitive information. A goal's constraints are part of the coordinator's context and should be repeated in relevant specialist instructions.

## Coordinator output

Finish a coordination item with a JSON object in `result`. Local JSON executors write the object directly to stdout. Webhooks wrap it in `{"result": ...}`. Chat endpoints return the JSON object as text in the assistant message. Choose **one** action per turn. Unexpected fields and invalid combinations are rejected.

### Delegate a single step

```json
{
  "action": "delegate",
  "capability": "coding",
  "instruction": "In the local sample, propose a clearer message for the missing configuration setting. Do not publish anything.",
  "reason": "The research result says setup exits silently when a setting is missing.",
  "risk": "routine"
}
```

The scheduler chooses an eligible bot. A coordinator cannot select a bot ID, grant itself permission, delegate `coordinate`, alter the goal's limits or close the goal. A specialist returning this same JSON only creates a result. It cannot authorize another task.

| Risk value | Treatment |
| --- | --- |
| `routine` | Automatic only when the exact capability appears in `auto_capabilities` and `auto_used < auto_limit` |
| `budget`, `permission`, `direction`, `external`, `irreversible` | Create an approval request with the declared risk and the original instruction |

The default automatic step limit is zero. A nonempty allowlist requires a limit of 1–100. One automatic delegation consumes one step when queued. Retries do not consume additional steps. Approvals, answers, reports and follow-ups do not reset this goal-wide counter.

An approval permits **one attempt at the recorded instruction by any matching bot at claim time**. The workspace lists current registrations. The pool can change before a claim. Assign a dedicated capability to a restricted executor if only that executor should receive a particular kind of work. Rejecting sends your explanation back to the coordinator.

**The risk label comes from the coordinator.** The controller enforces the label and capability policy. It cannot infer all real effects of free-form instructions or measure model spend. Give each executor the minimum tool permissions it needs, keep sensitive capabilities out of the automatic list and set any financial limits at the execution boundary. Coordinator calls themselves can also cost money when connected to a paid provider.

### Ask the owner

```json
{"action":"ask","message":"Should the quickstart cover Linux only, or also macOS?"}
```

An answer becomes the next coordinator instruction. Questions cannot be approved and proposals cannot be answered as questions. A second response to a resolved decision returns `409`.

### Report and wait

```json
{"action":"report","message":"The sample now has a proposed fix and a draft setup note. No change has been published. A first-run test is still needed."}
```

A report stops the round. A follow-up targets that report's item ID so two clients cannot start competing rounds. Use the workspace or `python3 botarch.py chat GOAL_ID` to continue. The goal stays active until deliberately closed.

## When a specialist cannot finish

A specialist missing information can explicitly end a delegated step as `blocked` over the [completion API](api.md#worker). The attempt ends, releases the slot and commits one new coordinator turn with the blocker in its history. The original item remains visible in Activity. It earns no completed work credit, consumes no further retries and stays out of the Results tab.

For example, a writer missing the target platform can return the reason to the coordinator. The coordinator can ask the owner which platform to cover, then propose a new instruction. The new proposal goes through normal risk and capability checks. Any previously consumed automatic step stays consumed. A previous approval cannot be reused. Neither a progress update nor an ordinary specialist result is a blocker.

## Recovery and visibility

| Item | Automatic acquisition limit | What happens on expiry |
| --- | --- | --- |
| Explicit work on a manual goal | No built-in attempt limit | Eligible bots can reclaim |
| Coordinator turn | 3 attempts | Primary or authorized backup can claim while attempts remain |
| Automatically delegated work | 3 attempts | Any matching ready bot can claim while attempts remain |
| Individually approved work | 1 attempt | The owner must review the last attempt before another run |

A successful completion stores the result, attempt timestamp and successor or pending decision in one transaction. The database allows at most one successor per source item. A process dying after commit leaves that record ready for the next worker.

Use the inbox to distinguish problems.

- **No matching bot** means there is no eligible registration. Check the capability spelling, worker credentials and the coordinator assigned to this goal.
- **Waiting for a worker** means work has been available for at least two minutes and none of the matching identities has a live lease or a recent claim poll. Check the worker and its polling interval. Its registration remains valid.
- **Check the last attempt** means the attempt limit was exhausted. Inspect external state before choosing **Retry once** or **Skip step**. Both require an explanation and the latest attempt ID. Skipping cancels the item and queues a coordinator turn with your explanation.

An expired lease can result in repeated execution. A database rejection of stale output cannot undo a side effect. Use a stable operation ID and enforce idempotency in the receiving system. For actions with significant consequences, require explicit review at that system too.

## Try it without a model

The [offline team](../examples/team.toml) runs four identities using a [small deterministic executable](../examples/team_bot.py). The research finding becomes input to the coding step, the proposed fix becomes input to writing, and the draft reaches the coordinator. A follow-up prompts for a new concern. A decline ends this example round. The example handles that specific scenario only.

See the [restart test](../tests/team_demo.py), [coordinator contract test](../tests/coordination_smoke.py), [standby test](../standby_test.go) and [worker recovery tests](../coordination_test.go) for executable examples.

## Design references

[Orca's orchestration guide](https://github.com/stablyai/orca/blob/main/docs/site/content/docs/cli/orchestration.mdx) informed the separation of supervised workers, coordinator handoffs and decisions. [DeepSeek Harness](https://www.deepseek.com/harness/zh/) illustrates how agent capabilities can be composed through configuration. BotArch keeps its scheduling contract in the Go HTTP API and PostgreSQL. Both projects are optional reading.
