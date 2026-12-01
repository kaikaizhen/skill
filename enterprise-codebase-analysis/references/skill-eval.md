# Skill Eval - does the skill still catch what it should?

A regression check **of this skill**, not part of any ticket. Edits to `SKILL.md`,
`references/` or `templates/` can quietly make the skill miss a problem it used to
find, or flag one that is fine; the existing gates cannot see that, because they
judge a ticket, not the skill. This file measures it from the organization's own
closed tickets and reviews.

**Zero cost to daily work.** It never runs inside a ticket, review or explanation, is
never loaded by them, and nothing in Modes A / B / C / R refers to its results. It
loads only when the skill itself is being edited or the user asks to evaluate it
(routing row in `../SKILL.md`).

## 1. Cases - real, owned, local

A case is one closed piece of work with a known outcome. Cases are organization data:
`<workspace>/evals/cases/<id>.md`, local only, never in the engine, never in a
repository (HARD RULE 3), and sanitised on entry - no credential, host or connection
value (HARD RULE 17).

```
Case        <id>      Mode  A-analysis | R
Input       the ticket text, or the diff range, plus the repository commit it applies to
Must-catch  <m1..mn>  each a real problem later confirmed (a defect found afterwards,
                      a review comment that was right, a corrections.md entry)
Must-not    <f1..fk>  each something that looks wrong but is accepted, or a finding a
                      human already refuted
Expected    the tier, the gates that should fire, the verdict
```

- **The ground truth belongs to the user.** The agent may draft a case from history;
  the user confirms every must-catch and must-not. A case is never invented from
  imagination, and a finding the skill produced is not ground truth for itself.
- A case is never edited to make a run pass (HARD RULE 11's spirit); an edit is
  recorded with its reason.
- **No cases yet** -> say so and stop. Do not substitute synthetic ones.

## 2. Running

- **Read-only.** Mode R, or Mode A **analysis-only**, against the case's repository
  commit read from a scratch copy outside the repository (`git archive` / `git show`).
  No DB access, no file change, no branch, no commit.
- **Select by what changed**, not the whole set: only cases whose mode, gates or
  references the edit touches. The full set runs only when the user names a release.
- Each selected case runs **K times** to measure stability; K is the user's choice
  (stability needs at least 2). Each run starts from the case input alone - no earlier
  run's output, no memory written by a run.
- Record the declared runtime profile id (`workspace/references/runtime.yaml`) with
  the results. Results are compared **only within the same profile**; a profile change
  is reported as such, never blamed on the skill edit (`runtime-contract.md`).

## 3. Metrics - definitions only

| Metric | Definition |
|---|---|
| **Miss rate** | must-catch items not reported in a run / must-catch items |
| **False-positive rate** | reported findings that match a must-not, or that current code refutes / reported findings |
| **Overclaim count** | defects stated as fact without evidence, where the case needed `❓ 待確認` (HARD RULE 16) |
| **Stability** | across the K runs: the share of must-catch items found in every run, and whether the verdict agrees |

A finding is matched to a must-catch by the problem it identifies, not by wording.

## 4. Judging - no invented threshold

The skill defines no pass mark. The **first run of a case set is its baseline**, stored
as `<workspace>/evals/results/<date>-<skill version>.md`. A later run is compared with
that baseline, per case and pooled:

| Result | Meaning |
|---|---|
| no metric worse | the edit is safe to keep |
| a metric worse | name the case and the rule that probably caused it; the **user** decides to fix, accept or revert the edit |
| a metric better | note it; one run is not proof |

The sample is small and the runs are not deterministic: report counts next to the
rates, never a rate alone, and treat a one-case difference as a signal to look at, not
a verdict. Any threshold ("miss rate must stay under ...") is set by the user, in
writing, and lives in the workspace.

## 5. Report

```
Skill eval   version <v> vs baseline <v0>   profile <id>   K = <k>   cases: <n of N, why these>
| case | miss (n/m) | false-positive (n/r) | overclaim | stable (n/m) | vs baseline |
Worse:  <case -> rule suspected>   |   NONE
Not run: <case -> reason>
```

The report is local, short, and stops there: it does not edit the skill. Changing the
skill because of it is an ordinary edit with the user's approval, and the cases the
edit was meant to fix are re-run afterwards.
