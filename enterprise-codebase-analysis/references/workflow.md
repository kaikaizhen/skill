# Workflow (Mode A - Detailed)

One ticket, one pass, two hard stops. Mode B (`repository-onboarding.md`) scans a
repo; Mode C (SKILL.md) explains existing code; Mode R (`code-review.md`) reviews a
diff without changing it. Order of work and output per step
below - rules live in their own reference, not repeated here.

```
Ticket -> Repo (tentative) -> Parse Ticket
  -> Domain / Evidence / Auth Navigation -> Repository Memory      (Ticket Triage)
  -> [GATE 1] Requirement Resolution -> Classify -> Blocking -> Scope (+ risk tier L1/L2/L3)
  -> [GATE 2] Active Carrier Confirmation (conditional)
  -> Scoped Scan -> Existing Flow
  -> [GATE 3] Capability Ownership + Reuse + Negative Evidence (conditional)
  -> Root Cause -> Impact -> Convention Baseline + Existing Test Coverage
  -> Behavior & Compatibility Pre-Check (quality dimensions 1, 2, 4)
  -> [GATE 7] Codebase Consistency -> Solution -> Pseudocode -> Plan -> Test Plan
  -> [GATE 5 run 1] Contract Preservation -> [GATE 4] Final Consistency
  -> Change Proposal: manager summary, candidates, risk, validation, verdict
  == APPROVAL GATE #1 ==   (+ PATTERN CHOICE if one qualifies)
  -> Branch -> Implement -> [DB write? -> approval] -> [no tests? -> ask]
  -> Build / Test -> Diff -> [GATE 5 run 2] -> [GATE 6 Self-Review] -> Memory Delta
  == APPROVAL GATE #2 ==   -> Local Commit -> [驗收標準] -> STOP

  any failure at Build / Test / Lint / AC / Gate 5 / a Gate 6 🔴
    -> FIX TASK (scoped context, not a ticket restart)
    -> Diagnose -> Smallest Safe Fix -> Build / Test -> Verify
    -> pass: resume at the failing step | fail: next Fix Task
    -> no new information: FIX LOOP EXHAUSTED, report and stop  (verification.md §3.5)
```

If the user asked only for analysis, stop after step 18 - Gates 4 and 5 run 1 and
the Change Proposal still happen, but no approval to implement is requested.

---

## 0-2. Bootstrap, Repository (tentative), Parse Ticket

On the first ticket in a repository, create its memory folder from
`templates/workspace/memory/repositories/_REPO_TEMPLATE/`. Then create this ticket's
own output folder `<workspace>/issue/<Repo>/<Ticket>/` **before writing any file** -
never a loose file directly under `<Repo>/` (`usage.md` -> Output Locations).
Never create `.company-skill/` or touch `.gitignore` / `.git/info/exclude`.

```
Repository Scope: ServiceA          |  Frontend -> ServiceB -> ServiceA -> PartitionedDb
```
A first guess; step 3 may confirm, narrow or replace it. Load only this flow's
repositories and only the `shared/` + `global/` entries it touches. When the
workspace declares a ticket-system CLI (`workspace/PROFILE.md`), fetch a ticket
number / URL with it read-only, including comments - the description is often
empty. Extract only what the ticket contains; a missing field stays blank:

```
Requirement / Current Behavior / Expected Behavior / Issue Type / Domain
Surface / Symptom / HTTP Status / Endpoint / Exception / Identifier
Environment / Acceptance Criteria / Possible Components / Known Constraints
```
A blank field is not blocking (steps 7-9); if the ticket is vague but the intent
is clear, state the assumption and continue.
## 3-6. Ticket Triage

Three or four short shared-memory files read **before any code is opened**, so a
ticket starts with "which repo, which carrier, which known gate" rather than a full-text search. Each is a hint; `current code > memory` once scanning begins.

| Step | Read | When | For |
|---|---|---|---|
| 3 Domain | `shared/domain-entrypoints.md` | always | first repo to inspect, candidate entry point, whether the domain has **multiple carriers**, known cross-repo calls |
| 4 Evidence | `shared/logging-troubleshooting.md` | 500 / 401 / 403 / timeout / exception / 偶發 | which sink holds this failure, whether a trace id exists, whether this path is a known silent failure |
| 5 Auth | `shared/authentication.md` = who is this request; `shared/authorization.md` = is it allowed | login / cookie / token / 401 / 403 / "logged in but blocked" | do not conflate the two; check Account Status -> Technical Access Control -> Business Eligibility -> Role/Permission in that order |
| 6 Repo memory | `repositories/<Repo>/overview.md`, `patterns.md`, `dependencies.md` (+ `database.md` / `routing.md` if sharded) | after 3-5 narrowed the repo | record under `## Memory References` with "memory is advisory only" |

In a multi-carrier domain the ticket's own `Surface` / `Endpoint` / `Exception`
decides the carrier, never "which repo has a same-named Service"; re-verify a memory fact only under `memory-system.md` §2's four conditions.
## 6.5 GATE 1 - Requirement Resolution

Before classifying or scoping. Produces `## Requirement Resolution`, whose rows
come from the **ticket's own** explicit behaviours - never from a reference
document. Three lines when there is no designated baseline and no reference
document (`requirement-evidence-gates.md`).

## 7-9. Classification, Blocking Check, Scope

Classification decides scan depth (`thinking/scoped-scan.md`): **Bug** (root cause mandatory) / **Optimization / Refactor** (flow, bottleneck, dependency, impact, risk) / **Migration** (both sides, coexistence, rollback) / **Feature** (minimal integration scan). State the **risk tier** here too - `L1` / `L2` / `L3` by real risk and reach, never by diff size - because it governs how much of Gate 7 runs and when to stop searching (`thinking/risk-tiers.md`). A trigger found later escalates the tier explicitly, keeping the evidence already gathered.

Blocking means "cannot safely continue without it": a contradictory requirement, a missing business rule the change depends on, an unknown critical data source, a needed product decision, a security risk.

```
STATUS: BLOCKED  -> list what needs confirmation, then STOP | READY FOR ANALYSIS
```
Not blockers: **a needed DB write** (that is the Database Mutation Approval - `database-safety.md` - escalating to BLOCKED only if the user declines, no read-only path exists and root cause needs it) and **a requirement decision** (undecided scope beyond the baseline does not block clear level-1 requirements).

Keep the five categories apart: requirement / baseline / gap / technical blocker / requirement decision (`requirement-evidence-gates.md`). Non-blocking unknowns -> `workspace/memory/unknowns.md`, `Blocking Now: NO`. Write In Scope / Out of Scope - Out of Scope stops the scan spreading; if step 3 flagged a multi-carrier domain, say whether another carrier is in scope.
## 9.5 GATE 2 - Active Carrier Confirmation (conditional)

Triggered by a page / screen / app-flow target, a designated baseline ("比照 X"), a
known multi-carrier domain, or more than one plausible same-named handler. Runs
**before any downstream trace** into Service / DAO / DB, producing a carrier
identity card per involved carrier (`requirement-evidence-gates.md`).

## 10-11. Scoped Scan and Existing Flow

`thinking/scoped-scan.md`. Stop the moment "can I implement this safely?" is yes.

- A stack trace in the ticket **is** the scan: walk it frame by frame against
  current code; do not add a repository-wide architecture scan on top.
- Before calling any Attribute / Filter / Middleware unused, check every
  registration path, not just `[Attribute]` usage.
- Write only this issue's flow. When Gate 2 ran, keep the carriers apart - ticket
  target / designated baseline / legacy-or-alternate / shared dependencies -
  labelling shared dependencies as dependencies, never as proof of the same flow.
- Mermaid only when it earns its place (multiple services / DBs, sync, cache,
  search, legacy-new coexistence, cross-repository).

## 11.5 GATE 3 - Capability Ownership, Reuse & Negative Evidence (conditional)

Triggered when the ticket reuses an existing verification / limit / quota /
counter / state machine / shared mutation, when the analysis is about to call
something missing, or when the change is about to add a method, parameter,
overload or abstraction, or modify shared code. Ask "does the ticket require it?"
**before** tracing the owner, then give each existing capability a `Reuse`
verdict - `SUFFICIENT AS IS` / `CALLER-SIDE` / `EXTENSION NEEDED`, built from a
written seam inventory. Shared code is not modified while a row sits at
`EXTENSION NEEDED` without a user decision (`thinking/capability-reuse.md`).
## 12-13. Root Cause (bug only) and Impact Analysis

```
Root Cause: CONFIRMED | CANDIDATE | UNKNOWN
Evidence:   file / code / config / DB / log / runtime behaviour
```

**Escalate the depth** when the problem came from an E2E run that a user could
notice, or involves data inconsistency, duplicate / lost / overwritten rows, a
cross-system side effect or concurrency - and whenever the user asks for a deep
root cause analysis: run `e2e-investigation.md`'s Phases 1-8 inside these steps and
report on `templates/e2e-bug-report.md` instead of `templates/issue-analysis.md`
(its §九 carries the change proposal). Same gates, same Approval Gate #1 before any
fix. A green E2E signal is not a pass - the business result and the data decide.
Never label a hypothesis `CONFIRMED`. For a bug, also name sibling code with the same defect pattern (other entry paths, twin methods) as Out of scope findings, not fixes. Impact lists actual callers, shared
services, other repositories, DB writes, cached values, indexed fields and jobs -
not every theoretical consumer. In a multi-carrier domain say whether another
active carrier needs a matching change, or why not, from Gate 2's identity cards
rather than a shared Service. Shared code owes P3 (`thinking/engineering-principles.md`):
enumerate callers, `UNKNOWN CALLERS` if it cannot prove there are none.

## 13.5 Convention Baseline + Existing Test Coverage

Before designing the solution, record how this repository already writes this kind of code and what tests it: coding / error handling / logging / testing, each with its source file and level or `UNKNOWN`, plus which tests cover the flow and where you looked. Never infer a convention from the framework; cover only the convention governing this diff (`development-convention.md` §1, `verification.md` §2).

## 13.6 Behavior & Compatibility Pre-Check (before designing the solution)

Quality dimensions 1, 2 and 4 are **design inputs**, not review findings: answering them after the diff exists is how a change that compiles ends up unreachable, or blocks an existing member's edit. Produce three short lines - reachability (chain, caller at `path:line`, the business condition reaching it) · compatibility (which data populations pass the rule today, which the change would start rejecting) · layer parity (every layer computing the same rule, and whether they still agree). A change that would reject existing legal data, or tighten a rule the ticket never asked about, is never implemented quietly: it becomes an explicit decision in the proposal - migration / grace rule / compatibility path (HARD RULE 12, `thinking/code-quality-gates.md` §1, §2, §4).

## 13.7 GATE 7 - Codebase Consistency (before the solution)

Understand the existing design before deciding a new one is needed. At the tier set in steps 7-9: find what already implements this (reuse only when meaning, lifecycle and use case match), confirm no field's meaning is being overloaded, run the identifier lifecycle checks if an ID / GUID / key / index / hash is involved, and trace meaning across the layer contract where the change reaches that far. Output is three lines at L1, four points at L2, the full block plus a verdict at L3 - `PASS` / `PASS WITH CONDITIONS` / `NEEDS HUMAN DECISION` / `BLOCKED`, which feeds §7's Approval Recommendation rather than replacing it (`thinking/consistency-gate.md`).

## 14-17. Solution, Pseudocode, Plan, Test Plan

The plan and test plan are written to `<Ticket>執行計畫.md` in the fixed seven-section format
(`templates/execution-plan.md`: 架構 · 驗收原則 · 執行矩陣 · 待確認矩陣 · 測試矩陣 · 完成矩陣 · 上線順序) and kept
current through implementation; the report digest (§18) draws from it.

Check the solution against `development-convention.md` §7 while designing it: no
accidental complexity added, essential complexity kept and contained, and the design
rationale written into the plan's architecture section.

Bias: small, safe, existing-capability-first (`Understand -> Verify -> Modify`).
**Bug/Feature/Migration**: existing-pattern-first; a SOLID alternative is only an
option presented to the user, per all four `development-convention.md` §3b
preconditions. **Optimization/Refactor**: this step *is* the mandatory Design &
Implementation Strategy (§3a). Neither path adds a method, parameter or
abstraction an existing seam already reaches (Gate 3's `Reuse`), nor a drive-by
rename, upgrade or redesign outside the plan. Each finding is filed Required /
Recommended refactor / Out of scope (`change-proposal.md` §3). A database structure change (`CREATE`/`ALTER TABLE`, column, type, key, index, constraint) also runs `thinking/table-design.md` and reports on `templates/table-review.md`. Test plan minimum:
happy path, bug reproduction (shown failing on the unfixed code), regression, boundary - plus a case per
non-`unchanged` Gate 5 row, each side effect firing once on success and not on
failure. A test needing a DB write goes through the DB Mutation Approval first.

## 17.4-18. GATE 5 run 1, GATE 4, then APPROVAL GATE #1

**Gate 5 run 1** compares the **planned** change against the authoritative baseline (main / the authoritative branch as of the ticket's start - never the feature branch's previous commit) across the seven contract dimensions, after a Side-effect Discovery sweep of the mutation's success **and** failure paths. Every unintended delta is resolved in the plan, or carried to the approval gate as an explicit decision. Table, baseline rules, the six side-effect attributes and risk levels: `thinking/regression-validator.md`.

**Gate 4** is then a recompute, not a rewrite or a rescan: superseded conclusions are **deleted**, not annotated; every plan item traces to a level-1 requirement; every blocker really blocks; every MISSING meets Gate 3's threshold; every load-bearing conclusion carries its `Disproof tried`. Output a short `## Consistency Pass`. Runs for analysis-only requests too (`requirement-evidence-gates.md`).

**The report** is assembled per `change-proposal.md` (shape, regression grade, Manager Summary, Approval Recommendation, Implementation Handoff) from `templates/issue-analysis.md` + `templates/change-proposal.md` appended into one document - except on the escalated E2E / root-cause path (§12-13), which reports on `templates/e2e-bug-report.md` instead, its §九 carrying the proposal. A verdict recommends; it never self-approves.

**Approval Gate #1** happens only when a change was asked for. Present the analysis as the reply digest (`change-proposal.md` §10 - the file holds the full report), then `AWAITING USER APPROVAL TO IMPLEMENT`, plus `AWAITING USER PATTERN CHOICE` if step 14 produced a qualifying option (`development-convention.md` §3). "Looks good" is approval; silence is not; silence on the pattern choice means Option A. No branch before this gate. `NEEDS HUMAN DECISION` / `NOT RECOMMENDED` -> state what must be decided and stop; do not ask for implementation approval.

## 19-20. Branch and Implement

Branch name by the 5-level priority in `git-safety.md` (live repository rule file first, memory second); never branch off or commit onto `develop`/`main`/`master`. Implement existing-pattern-first per the Convention Baseline: smallest reasonable diff, the repository's native error-handling channel, its logger and placeholder rule, no new abstraction or package the ticket does not need (`development-convention.md` §2, §4, §5). Quality dimensions 3, 5, 6 and 7 are written in while typing, not reviewed in afterwards: boundaries and runtime safety, validation order on the native failure channel, naming and no duplicated rule, the tests the new rule needs (`thinking/code-quality-gates.md` §3, §5, §6, §7).

```
DB write needed?          -> DATABASE MUTATION APPROVAL REQUIRED, then wait
No test covers the flow?  -> NO RELEVANT TESTS FOUND, ask the user, wait
```
No local destructive git without approval; no push / MR / PR / remote or production mutation at any point.

## 21. Build / Test / Diff  (`verification.md` §1-§3)

```
<build command>  <relevant test command>  git status  git diff
git add <specific ticket files>           git diff --cached
```
Build is exactly one of `PASS` / `FAILED` / `NOT RUN` with the command run; only `PASS` permits "complete". Run tests **related to this change** - Existing Test Coverage + Impact Scope + one per non-`unchanged` Gate 5 row + what you added - via the runner's filter, not the whole suite. A failure that also fails at the Gate 5 baseline is `PRE-EXISTING FAILURE`, reported not fixed. Existing tests are preserved; never run a deploy/push target; no skill document staged.

A build, test, lint, AC or Gate 5 failure, or a Gate 6 🔴, opens a **Fix Task** (`verification.md` §3.5): diagnose from real output, smallest safe fix, re-verify, resume at the failing step. Never a reason to re-run the analysis, rescan, widen the approved scope or weaken a test.

## 21.5 GATE 5 run 2 - Contract Preservation on the real diff

Re-run the table against `baseline -> final working tree` - not run 1, not the
previous commit - re-applying the five checks (sync -> background; exception
swallowed but success returned; effect lost or duplicated; logging/audit
downgraded; other callers affected). **Calling the same method is not the same
contract.** An unresolved HIGH security, server-side-enforcement, data-integrity,
transaction-atomicity, audit-loss, lost-side-effect or changed-failure-semantics
regression the user has not accepted **blocks Approval Gate #2**: report
`REGRESSION RISK - HIGH - UNRESOLVED` and stop (`thinking/regression-validator.md`, HR 13).

## 21.6 GATE 6 - Self-Review on the real diff

Every implementation, every time, after Gate 5 run 2: read your own diff as a
reviewer would and answer the seven dimensions in one compact block, ending with
the test label `EXECUTED AND PASSING` / `STATIC REVIEW ONLY` / `NOT VERIFIED`
(`thinking/code-quality-gates.md` §8). Seven short lines on a one-line fix. A 🔴 建議修正 is
**fixed now** through the Fix Loop, inside the approved scope - not shipped as a
known defect; if its fix needs unapproved scope, stop and ask (it blocks Approval
Gate #2). 🟡 / 🟢 are listed for the user and a ❓ goes to 待確認事項. Gate 6 never
widens scope, nor repairs a pre-existing defect it merely noticed (HARD RULE 12).

## 22-24. Memory Delta, APPROVAL GATE #2, Local Commit, STOP

Run the admission gate (`memory-admission.md`) - `Memory Delta: NONE` is a normal
result. If something is admitted, report targeted `ADD` / `UPDATE` / `CORRECT` /
`PROMOTE` / `DEMOTE` by file + section, never a regenerated file
(`memory-operations.md` §10-§11). Report with `templates/implementation-result.md`
- build status with its command, test counts, the test-preservation statement, the
convention source, Gate 5 run 2, the Gate 6 self-review block and the one-line
`Thinking Candidate` (default `NONE`, `verification.md` §4) - ending
`AWAITING USER APPROVAL TO LOCAL COMMIT`. Commit format follows the branch's
5-level priority (`git-safety.md`). Then stop: push, MR, PR, merge are the user's.

## 25. Post-Completion Documents (conditional)

Neither is automatic; both are local-only (HARD RULE 3, `verification.md` §4).
`<Ticket>驗收標準.md` only after implementation + a passing build + the user
**explicitly** confirming the feature works (a green build is not confirmation).
`<Ticket>skill待優化項目.md` only when the user asks for a retrospective - and any
rule it proposes goes through "Adding a rule" in `thinking/engineering-principles.md`
before it is written into this skill.
