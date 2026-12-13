# How BotArch coordinates a goal

[Overview](../README.md) · [Run a team](runner.md) · [HTTP reference](api.md)

A **goal** records an outcome, category, priority and constraints. A **work item** describes one operation that needs a capability. An **attempt** records one acquisition of that item. A **decision** is a question or a request to approve a particular proposal. These records survive an API restart and a closed browser tab.

A goal without a coordinator accepts explicit work items from the owner. A goal with a coordinator starts a sequence of turns. Several goals can advance concurrently. A coordinator can propose a single step or a batch of independent steps. Each batch returns to one review turn.

```mermaid
flowchart TD
    Goal["Owner creates a goal"] --> Turn["Coordinator reviews this goal"]
    Turn -->|delegate or parallel| Gate{"All steps routine, allowed and within limits?"}
    Gate -->|Yes| Work["Eligible specialists claim work"]
    Gate -->|No| Review["Owner reviews the exact proposal"]
    Review -->|Approve once| Work
    Review -->|Decline with feedback| Turn
    Work -->|Result, blocker or skip| Join{"All branches returned?"}
    Join -->|Yes| Turn
    Join -->|No| Wait["Wait for remaining specialists"]
    Wait --> Join
    Turn -->|ask| Question["Owner answers"]
    Question --> Turn
    Turn -->|report| Report["Round ends · goal stays active"]
    Report -->|Follow-up, revision, event or scheduled review| Turn
```

## What the coordinator sees

The administrator names a registered `coordinate` bot when creating the goal. Only that identity can claim its coordination turns unless the owner explicitly grants a second identity access through `backup_coordinator_id`. The backup must be different, ready and capable of coordination. An upgrade leaves it unset on existing goals.

A backup becomes eligible when a coordination lease expires or when a queued turn is at least two minutes old. The primary remains eligible. Either one must acquire the item in PostgreSQL, and the normal slot, deadline and attempt limits still apply. A busy or slow coordinator with a valid lease keeps it. Each new turn starts with the primary again.

If a trusted identity is permanently revoked, [replace its assignment](operations.md#replace-a-revoked-bot) while the goal is paused. A takeover of a single expired lease does not change the assigned team.

The coordinator receives the current instruction and a `context` object with the goal title, category, constraints, priority, `success_criteria`, optional `target_at`, available specialist capabilities, preauthorized capabilities and remaining automatic steps. The latest `plan` and `last_report` carry progress across rounds. `round_request` is the opening instruction of the current round. `round_steps` counts finished, blocked or cancelled work by capability since the last report.

The last eight terminal items appear in `history` in chronological order. Each entry includes the item's source, branch index, bot ID, reason, result, review and any decision, reply or skip explanation. The full timeline remains available to the administrator. A coordinator must describe any facts a later specialist needs or use an explicitly shared file.

Specialists get their own instructions, reasons and reference IDs. They do not receive the coordinator's history. Include the relevant finding in a handoff, such as the missing setting in a setup failure. Keep private chat content, unrelated goals and secrets out of instructions and results. Review who runs the receiving adapter before sharing sensitive information. A goal's constraints are part of the coordinator's context and should be repeated in relevant specialist instructions.

## Coordinator output

Finish a coordination item with a JSON object in `result`. Local JSON executors write the object directly to stdout. Webhooks wrap it in `{"result": ...}`. Chat endpoints return the JSON object as text in the assistant message. Choose **one** action per turn. The optional top-level `plan` can contain up to 12 milestones of 512 UTF-8 bytes each. It records intent. Only the current action schedules work. Unexpected fields and invalid combinations are rejected.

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
| `routine` | Automatic only for an allowed capability outside workspace review requirements, with enough remaining automatic steps |
| `budget`, `permission`, `direction`, `external`, `irreversible` | Create an approval request with the declared risk and the original instruction |

The default automatic step limit is zero. A nonempty allowlist requires a limit of 1–100. One automatic delegation consumes one step when queued. Retries do not consume additional steps. Approvals, answers, reports and follow-ups do not reset this goal-wide counter.

An owner may adjust future grants on an open goal. For example, once two automatic steps have been consumed, a total limit of four authorizes at most two more. The workspace compares the last observed settings and usage before applying a change. Existing pending decisions still require an answer. Work already queued keeps its authorization. To suspend outstanding work, pause the goal or use [workspace controls](runner.md#control-costs-and-access).

An approval permits **one attempt per recorded step by an eligible bot at claim time**. The pool can change before a claim. Set `worker_ids` at goal creation to restrict the pool. Rejecting returns your explanation to the coordinator.

**The risk label comes from the coordinator.** The controller enforces the label and capability policy. It cannot infer all real effects of free-form instructions or measure model spend. Give each executor the minimum tool permissions it needs, keep sensitive capabilities out of the automatic list and set any financial limits at the execution boundary. Coordinator calls themselves can also cost money when connected to a paid provider.

### Run independent steps together

```json
{
  "action": "parallel",
  "reason": "Check the installation guide and the feedback path independently.",
  "plan": ["Inspect the first run", "Draft a test", "Verify the checklist"],
  "tasks": [
    {"action":"delegate","capability":"docs.audit","instruction":"Check the sample commands.","reason":"Find setup obstacles.","risk":"routine"},
    {"action":"delegate","capability":"community.audit","instruction":"Find the feedback form.","reason":"Help users report a problem.","risk":"routine"}
  ]
}
```

A batch contains 2–6 complete delegate actions. Nested batches are rejected. If any step needs approval or the batch exceeds the remaining automatic allowance, the whole proposal waits. A fully automatic batch uses one step per branch. Branches need compatible workers and can run in sequence when capacity is limited.

Results, blockers and explicitly skipped branches all count toward the join. The last branch to return queues a single review, even when completions race. A stalled branch still needs recovery. The coordinator should reconcile conflicting findings and explain unresolved questions before moving on.

### Ask the owner

```json
{"action":"ask","message":"Should the quickstart cover Linux only, or also macOS?"}
```

An answer becomes the next coordinator instruction. Questions cannot be approved and proposals cannot be answered as questions. A second response to a resolved decision returns `409`.

### Report and wait

```json
{"action":"report","message":"The sample now has a proposed fix and a draft setup note. No change has been published. A first-run test is still needed."}
```

A report stops the round. A follow-up targets that report's item ID so two clients cannot start competing rounds. Use the workspace or `python3 botarch.py chat GOAL_ID` to continue. An owner can also submit a result review with that report ID to request a revision. A poll can start a new round from a [queued request or schedule](api.md#reviews-and-incoming-requests). The goal stays active until deliberately closed.

## When a specialist cannot finish

A specialist missing information can explicitly end a delegated step as `blocked` over the [completion API](api.md#worker). The attempt ends and releases the slot. The next coordinator turn sees the blocker once any siblings have returned. The original item remains visible in Activity. It earns no completed work credit, consumes no further retries and stays out of the Results tab.

For example, a writer missing the target platform can return the reason to the coordinator. The coordinator can ask the owner which platform to cover, then propose a new instruction. The new proposal goes through normal risk and capability checks. Any previously consumed automatic step stays consumed. A previous approval cannot be reused. Neither a progress update nor an ordinary specialist result is a blocker.

## Recovery and visibility

| Item | Automatic acquisition limit | What happens on expiry |
| --- | --- | --- |
| Explicit work on a manual goal | No built-in attempt limit unless policy requires approval | Eligible bots can reclaim while authorized |
| Coordinator turn | 3 attempts | Primary or authorized backup can claim while attempts remain |
| Automatically delegated work | 3 attempts | Any matching ready bot can claim while attempts remain |
| Individually approved work | 1 attempt | The owner must review the last attempt before another run |

A successful completion stores the result, attempt timestamp, optional files and messages, and any successor or pending decision in one transaction. A source item may have one successor per branch index. Zero identifies a serial successor or the joined review. A process dying after commit leaves these records ready for the next worker.

Use the inbox to distinguish problems.

- **No matching bot** means there is no eligible registration. Check the capability spelling, worker credentials and the coordinator assigned to this goal.
- **Waiting for a worker** means work has been available for at least two minutes and none of the matching identities has a live lease or a recent claim poll. Check the worker and its polling interval. Its registration remains valid.
- **On hold** means that policy, an explicit approval requirement or a cost ceiling prevents a grant. Check **Controls** and the [accounting rules](api.md#scheduling-and-recovery).
- **Check the last attempt** means the attempt limit was exhausted. Inspect external state before choosing **Retry once** or **Skip step**. Both require an explanation and the latest attempt ID. Skipping cancels the item and queues a coordinator turn with your explanation.

An expired lease can result in repeated execution. A database rejection of stale output cannot undo a side effect. Use a stable operation ID and enforce idempotency in the receiving system. For actions with significant consequences, require explicit review at that system too.

## Try it without a model

Run `bash scripts/demo.sh --workspace .` to review BotArch or replace the final dot with another project directory. The [five local identities](../examples/review.toml) exchange only nine project indicators, their findings and the generated test document. A writer attaches `first-run.md`. A different identity reads the granted file version, verifies its digest and evaluates four content checks. A content failure can produce one revised draft with fresh approval. A missing, revoked or changed file stops the review. The [test](../tests/rework_smoke.py) exercises both successful correction and a second failure. These checks cannot measure user adoption.

The [local planner](../planner.py) uses deterministic rules, available capabilities and recent results. Its general routing recognizes several programming, research, writing, life, design and financial research terms. It can propose verification and bounded rework. The owner still configures trusted workers, permissions, success criteria and the supported inputs. A generic follow-up cannot silently re-read a local directory. Submit [a fresh snapshot](runner.md#review-a-local-project) manually or opt into the [bounded local watcher](runner.md#recheck-when-project-indicators-change).

The separate [four-worker example](../examples/team.toml) uses a [scripted scenario](../examples/team_bot.py). A research finding becomes input to a coding step, the proposed fix becomes input to writing, and a draft reaches the coordinator. A follow-up prompts for a new concern. A decline ends that round.

See the [restart test](../tests/team_demo.py), [coordinator contract test](../tests/coordination_smoke.py), [standby test](../standby_test.go) and [worker recovery tests](../coordination_test.go) for executable examples.

## Design references

[Orca's orchestration guide](https://github.com/stablyai/orca/blob/main/docs/site/content/docs/cli/orchestration.mdx) informed the separation of supervised workers, coordinator handoffs and decisions. [DeepSeek Harness](https://www.deepseek.com/harness/zh/) illustrates how agent capabilities can be composed through configuration. BotArch keeps its scheduling contract in the Go HTTP API and PostgreSQL. Both projects are optional reading.
