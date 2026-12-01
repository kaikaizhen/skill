# Failure Modes - think through how it fails, in every change

Exception handling is harder than writing the feature: the happy path is one case, the
failure space is every combination of "which step failed" and "what state was left".
**This applies to every change whose code can fail at run time** - any write, update or
delete, any call to another system (search index, cache, queue, partner API, second
database), any loop / batch / scheduled job, any parsing, validation or state
transition - and to **every edit of existing error handling**. "Just add a field" is
not exempt: a new column can fail a write, a new rule can reject old data.

The question is never "is there a try/catch". It is: **after this failure, what does
each place that holds state contain, can a reader tell, and can anyone repair it?**
Answer each category with the actual behaviour at `path:line`, or `UNKNOWN`.

| Tier (`risk-tiers.md`) | How much |
|---|---|
| L1 | one line in the plan: `Failure modes: unchanged - <why nothing can fail differently>` |
| L2 | one row per category that applies; the rest `N/A - <reason>` |
| L3 | all five categories, with the disagreeing-states table of C, plus F |

A category is skipped only with a stated reason. Silence is not an answer.

## The three protection goals (the test for every answer below)

A to E say *where* it fails. These say *what the design must achieve* when it does.
For each failure scenario the answer must hold on all three, or the gap is stated:

| Goal | The question | What a good answer contains |
|---|---|---|
| **1 Debuggable** | When something unexpected happens, do I have enough information to find the cause? | the log / failure record carries a **correlation id** (request / trace / batch), the **input or its identifier**, the **step that failed**, and the error **class** (transient vs permanent); the failed state is kept (failed-id list, last error), never only a counter; nothing is swallowed |
| **2 Easy to intervene** | When a person must step in, is it simple and safe? | a documented, **repeatable** repair action exists (re-send one item, rebuild one record) and is **idempotent**; it can be **limited in scope** and previewed (dry run, id list) before it runs; a **pause / disable switch** exists; a manual fix cannot collide with the schedule (C) |
| **3 Keeps running** | Despite the anomaly, does everything not affected keep working? | **one bad item never blocks the rest** (isolate it: failed list / dead-letter, continue); the **dependency being down degrades** the feature rather than stopping the flow, with fail-open vs fail-closed decided and written down; retries are **bounded with backoff** so a failure is not amplified into an outage; timeouts are finite |

How they meet A-E: goal 1 is mostly E; goal 2 is E (recovery) and C; goal 3 is A and B.
A change that handles a failure by logging and moving on has met goal 3 and failed
goals 1 and 2 if the log cannot name the item and nobody can replay it.

## A. Whole-operation failure

Timeout, 5xx, bad credentials / key, whole batch rejected, an exception thrown
mid-method, response in an unexpected shape, a circuit breaker skipping calls.

- Does the failed call leave the **source rows queued** (retried next run) or already
  consumed? A delete-from-queue that runs before the response is checked loses data.
- Is the failure visible - logged with the request body or batch id, counted - or
  swallowed so the job reports success (Gate 5 check 3)?
- Does one failing batch block the others, and for how long (a retry window with an
  expiry silently turns "delayed" into "lost")?
- A response that is `200` but malformed or partial: is it parsed as success?

## B. Single-item failure

The operation succeeds but one item does not: a create or update that fails, a record
whose fields do not fit the target schema or rule, **a delete that fails**.

- Which items are retried, which are dropped, and who is told? An item-level `error`
  inside a successful response is a failure, not a success.
- **A failed delete is the dangerous one.** The target still holds the old record in
  its last live state (for example with its "active" flag still on), so a query
  filter that relies on that flag cannot exclude it - **data that should be gone
  comes back in results.** For every delete path ask: what does the stale record look
  like to a reader, and does any query rule hide it (an explicit tombstone / inactive
  flag written before the delete, a reconciliation, an expiry)?
- A failed create is the mirror case: the item is missing, which a reader cannot
  distinguish from "never existed" without a source comparison.
- A retry re-sending an old payload must not overwrite newer data (version / timestamp
  guard, idempotent write - `duplicate-write-defence.md`).

## C. Flow and ordering

- Source and target can end in **disagreeing states** - list the combinations
  (created/failed, updated/failed, deleted/failed, both succeeded out of order) and
  name the resulting state for each; a table beats prose.
- A manual operation (a one-off insert, a re-send button) colliding with the schedule:
  who wins, can both run at once (lock, `Forbid` concurrency)?
- A queued retry arriving after the source changed again: stale payload over fresh data.
- Order across items of one entity (update before create, delete before update).
- **Later step undoing an earlier one** inside one flow (a callee's side effect, a
  reset, a default, a handler): trace the final state, not each step's own result.
- An **inbound external event** (webhook, message) can arrive twice, late or out of
  order, from an unverified sender: authenticate it before trusting any field, and key
  handling on its event id or version.

## D. Configuration, deployment and scope

- Missing / wrong configuration (key, endpoint, switch): fail loud at start-up, or
  silently do nothing?
- Existing data that predates the sync: is there an **initial full load**, or do only
  new changes flow (old records never reach the target)?
- Does the target have **another writer** besides this path (another job, an admin
  tool, a legacy import)? Then "the target equals what we sent" is not guaranteed.
- A new environment or a switched endpoint: who populates it first?

## E. Observability and reconciliation

- Is there a **list of failed ids** an operator can read, or only a counter?
- Can anyone answer "did record X reach the target?" without reading both stores by hand?
- Is there a **reconciliation** (count / checksum / sample comparison) that catches
  drift the failure handling missed, and who looks at it?
- **Recovery**: when a failure is found, how is it repaired - re-run, replay from a
  queue, a documented manual fix - by whom, and is that action itself safe to repeat?
- Metrics distinguish "queued", "processed", "failed", "retrying"; a counter that
  resets on restart is stated as such.

## F. Reversibility, detection and pre-mortem

A-E ask what the code does when a step fails. F asks what happens when the code runs
exactly as written and **the change itself is wrong in production**. Runs for L3, and
for L2 when the change writes shared or persistent data, publishes a contract or
message, calls another system or alters configuration. L1 states `Recovery: code revert only`.

```
Reversibility  R1 revert the code, nothing is left behind
               R2 revert + a data repair (script, re-run, re-sync) - name it
               R3 cannot be undone: deleted / overwritten data, a sent message,
                  a published contract, a migration that drops information
Coexistence    while old and new code or data run together (rolling deploy, an old
               client, a queued old payload) is every state valid?
Detection      the observable signal that shows it is wrong (log, count, query, user
               report), who sees it, how soon; `none` is a stated gap
Pre-mortem     assume it failed a month after release: the <=3 most likely causes,
               each with the guard that already covers it, or `GAP`
```

- **R3 is a decision, not a default**: it reaches the user as a named decision with its
  mitigation (backup, grace period, two releases) before Approval Gate #1.
- Prefer the shape that keeps the way back open: add before remove, write the new
  beside the old, switch, remove last. Use the repository's existing mechanism for it;
  never invent a flag or framework, state the gap instead.
- A pre-mortem cause is listed only when evidence makes it plausible - never fill three
  slots. Each `GAP` becomes a plan item or an open decision (HARD RULE 12).

## Using it

- **While designing** (every Mode A plan): the `Failure modes` entry of the proposal's
  risk section and, per plan row, the `寫時避開` cell phrased as the goal it serves
  (`goal 3: bad record -> failed list, batch continues`); each gap becomes a decision
  for the user, not a silent default (HARD RULE 12). **At Gate 6**: line 8 of the self-review confirms the diff really
  behaves as that entry says.
- **In review** (`code-review-checks.md` §5): a delete / update path with no answer to B
  is at least 🟡 建議改善; a path where a stale record is served to users is 🔴 建議修正.
  A failure path that meets none of the three goals (silent, unrepairable, blocks the
  rest) is 🟡 at least; one that also loses data is 🔴. An R3 change with no stated
  mitigation or detection is 🟡 at least.
- **In E2E investigation**: "success on screen, wrong data later" is usually B or C;
  list the combination table first.
- Failure handling that is out of the ticket's scope is raised as a question
  (`ticket-fit-check.md`), not added unasked.
