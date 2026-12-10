# Review Checks - checks 1-9 of the ten a review always runs (10: `code-smells.md`)

Loaded with `../code-review.md` (Mode R), and usable at Gate 6 when a change touches
the same ground. These are **default** checks: a review runs all of them without being
asked for them, and without waiting for the user to name a category.

**Every item is a question, not a verdict.** A check that cannot be answered from
the code in front of you produces a ❓ row (`../code-review.md` §5.5), never an
asserted defect. Depth per category follows the change's blast radius
(`code-quality-gates.md` §0.1) - the questions are always asked, how far you trace
to answer them is not.

**Threshold values are never invented here.** A timeout, a page size, a retry count
or a length limit is judged against *the repository's own rule document* and its
surrounding code. Where that document gives a **recommended** value, it stays a
recommendation in the report - this file never promotes it into a hard standard.
Where it is silent, the finding is "no explicit timeout / limit at all", not "the
value is wrong". This organization's concrete rules (parameter syntax, forbidden
columns, secret locations, business-rule files) live in the workspace, indexed from
`workspace/PROFILE.md` -> Organization-Specific Procedures.

## 1. Correctness

- Business rule: does the code do what the requirement, the ticket or the
  repository's business-rule documents say? A conflict with a recorded business
  rule is a finding, not a style note.
- Boundaries: `null`, empty string, **leading / trailing whitespace**, case
  sensitivity, identifier format (GUID / numeric id / code value), collection
  empty, off-by-one. See `code-quality-gates.md` §3 for the full boundary set.
- **Two validation layers must agree**: a declarative validator (attribute /
  validator class / model binding) and the service's own guard clauses must not
  state different rules for the same field - and the service must still guard even
  when the validator exists, because the validator is not the only caller's path
  (P1: the outer layer is not a security boundary).
- **Environment chosen by matching a host-name substring** (`name.Contains("test")`)
  is fragile: a fragment can appear inside an unrelated production host name and
  silently route it to the wrong target. Read the environment from configuration;
  where a match must stay, compare the whole name or a configured list.
- Was existing behaviour changed unintentionally? That is Gate 5's table
  (`regression-validator.md`), referenced here, not repeated.

## 2. Security

- **SQL**: is every externally-influenced value parameterised? Look for string
  interpolation, `string.Format`, concatenation and dynamic clause building in any
  query - including values that arrive from a header, cookie, query string, route
  value, token claim or an upstream service, not just a form field. Dynamic SQL
  built per-field must follow the parameter-placeholder syntax the repository's own
  rule document mandates for its data-access stack; the wrong placeholder form is
  a defect even when it is parameterised, because the parameters can bind in the
  wrong order.
- **Authorization / IDOR**: is the endpoint actually protected (attribute, filter,
  middleware or global registration - check every registration path), and is the
  acting identity taken from the **verified credential** (token claim, session,
  authenticated principal) rather than from a request parameter the caller can
  change? A request-supplied owner id on a read or write of someone else's data is
  a 🔴 建議修正, and the usual shape is "the id is in the DTO".
- **Output encoding**: can returned content reach an HTML / WebView / template
  renderer unencoded - a hand-rolled serialisation, a raw string or HTML field, a
  path that bypasses the project's global encoder?
- **One-time codes / OTP**: expiry, attempt limit, binding to the same identifier
  that requested it, and a **send-side rate limit**. Missing any one of the four
  makes the code brute-forceable or the sender abusable.
- **Secrets**: is a key, token, authorization code or connection string written in
  source instead of configuration / a secret store? Report the **location only** -
  never copy the value into the report or into memory (HARD RULE 3).
- **Reserved / infrastructure columns**: does the change read or write a column the
  repository's rules forbid using as business data (replication, sync or
  system-maintained columns)? Such a column is not a stable value, so any logic
  keyed on it breaks when the infrastructure feature is turned off.

## 3. Performance and I/O

- Redundant or repeated queries for data already in hand; the same query inside a
  loop (N+1); any I/O inside a loop (DB, cache, HTTP, mail, file).
- A LINQ lookup re-executed per iteration where a dictionary / lookup built once
  would answer it; **materialising too early** (`ToList` / `ToArray` in a
  repository before the filter is pushed to the data store).
- Every external call (mail, SMS, HTTP, cache, search) has an **explicit timeout**
  and a defensive fallback - a logged degradation that returns a predictable
  result instead of failing or hanging the whole request. The value comes from the
  repository's rule document, as above.
- No unbounded wait: a busy-wait, a poll or a retry loop with no timeout and no
  attempt ceiling.
- HTTP client lifetime: a client constructed per call exhausts sockets; the
  project's pooled / factory mechanism is the expected form.
- Independent external calls that could run concurrently but are serialised are
  🟡 建議改善 (an optimisation), not a 🔴.

## 4. Asynchrony, transactions and locking

- **Blocking an async chain** - `.Result`, `.Wait()`, `.GetAwaiter().GetResult()`.
  **Seeing one is not a finding by itself**: never conclude "this deadlocks" from
  the call alone. Read the actual calling context - which runtime hosts it, whether
  a request synchronization context exists there, whether the awaited work can
  complete on another thread, and how hot the path is. Then report what is true
  for *that* context: with a request synchronization context, synchronous waiting
  on async work can deadlock; without one (e.g. ASP.NET Core) the specific risk is
  **thread-pool starvation** - delayed responses and, under load, a stalled
  service. Neither is "harmless", and neither verdict may be copied from another
  repository's conclusion.
- `async void` outside an event handler; a fire-and-forget task that is never
  awaited - its exceptions are lost and any scoped dependency it holds may already
  be disposed.
- Transactions: is the async-flow option set (so the ambient transaction survives
  an `await`), is the isolation level explicit, is there a timeout? Does the scope
  span more than one connection or resource manager - which can escalate to a
  distributed transaction - and does it contain an external HTTP / mail call or
  other slow work that holds locks for the duration?
- Is the transaction boundary wide enough to cover every write that must be atomic,
  and no wider? For a delete-then-insert set, or any path reachable twice, check the
  layered guard - lock, idempotent write, transaction - and which layers are actually
  present (`duplicate-write-defence.md`).

## 5. Exception handling and partial success

Run the five categories of `failure-modes.md` first (every changed write, call, loop or
error handler) and record the outcome on the `On failure:` line of the traced path and
the `Failure modes` line of the Dimension Pass; the points below are the in-process part.

- **Post-write side actions**: when the data write succeeds and a follow-up action
  (mail, push, log, analytics, cache invalidation, a change hook) fails, what
  happens? Three distinct outcomes to separate, each with a different verdict:
  the caller gets an error although the data was committed; a later required step
  is skipped; or the failure is correctly degraded and logged. The first two are
  findings - say which one, with the committed data named.
- Empty `catch`, or a catch that neither logs with context nor rethrows.
- A caught exception that still reports success (Gate 5 check 3).
- Order and specificity of failures - required vs format vs business vs system
  (`code-quality-gates.md` §5).

## 6. Project convention conformance

Checked against the repository's **own** rule document and surrounding code
(`../development-convention.md` §1), never against a generic style preference:

- layering / dependency direction, and whether the change put logic in the right
  layer;
- naming, including the asynchronous-method suffix the project uses;
- dependency registration: is a new service registered at all, and is its
  lifetime sound? **A longer-lived service capturing a shorter-lived dependency**
  (a singleton holding a scoped repository) is a 🔴 建議修正 - it either throws at
  resolution or silently reuses one scope's state for the whole process;
- documentation comments and log messages in the project's required language;
- structured logging with named placeholders, not an interpolated message string;
- nullability annotations and null guards as the project requires;
- tests added or updated where the project requires them, and the project's own
  verification route when it has no automated suite (compile + documented manual
  calls) - report that route honestly rather than claiming tests exist.

## 7. Requirement conformance - does the code do what the text says, word for word

The requirement is the ticket **and** the MR description. A sentence in either is a
commitment the diff must meet; checking only that the code is internally correct
misses the commitments it silently leaves out.

- **Quantifiers are scope.** Pull every "always / all / every / never / only /
  at least" out of the requirement and enumerate what it covers: each branch of
  the code, each caller, each data population, each output path. One branch left on
  the old behaviour is an unmet requirement, not a design choice. Before reading
  the fix, say which branches the sentence reaches.
- **Fixed wording.** Any text, label or code value the requirement fixes is compared
  against what the code emits and against the same wording where the repository
  already shows it. Separate what the finding is about: the **rule** (which cases
  get this output) from the **wording** (the characters). A requirement and an
  existing screen that disagree on wording is a ❓ for the owner, not a verdict.
- **Tests that encode the superseded behaviour.** When the requirement changes an
  output, the old expectation must change in the same diff. A test still asserting
  the old output means either the requirement is unmet or the test is stale; say
  which. Never judge a diff green because its own tests pass if those tests were
  not updated for the new rule.
- **The MR description is also a requirement.** A behaviour it promises (a status
  code, a fallback, "nothing is left half-written") is checked in §8, not assumed.

## 8. Failure contract - the promised failure holds along the whole path

For every failure behaviour the requirement, the MR description or the endpoint's
own contract promises (a status code, a fallback, no partial output), trace it to
the end instead of confirming that a guard exists.

- **Guard coverage.** Find every `await`, I/O and dispose that runs *after* the
  `try` / retry / timeout that is supposed to produce the promised result. A guard
  around only the first call of a multi-step operation lets later steps escape as a
  different status.
- **Deferred or streamed responses.** Once a status line and headers are sent they
  cannot change. Confirm the failure is decided **before the first byte**, or that
  the client can detect truncation (declared length, checksum) and a partial body
  is never presented as complete.
- **A validation that does not validate.** Is the check a full one or a prefix
  check? A decoder that returns normally on truncated or empty input, a header-only
  check, a count without a content check. Show the check rejects truncated, empty
  and corrupt input - by a test, or by the library's documented behaviour. Where
  neither is available, it is a ❓, not a pass.
- **Every exit path releases what it took**: temporary files, handles, locks, on
  success, failure and cancellation. The caller giving up is not the source
  failing and must not be reported or counted as one.

## 9. Operability and maintainability of delivery assets

Scheduled jobs, pipeline jobs, deployment manifests and scripts are code with
callers and failure modes. They are reviewed with the same questions.

- **Re-runnability.** For any job that creates a named resource: what name does a
  retry, a second manual run or an overlapping run get? A name fixed per pipeline or
  per day makes the second attempt fail permanently. Is there a guard against two
  concurrent runs, and does the finished resource expire or get cleaned up?
- **Honest exit.** The job's exit status reflects the real outcome; an outer
  deadline is longer than the waits inside it; a failure inside a background step
  is not swallowed by the script's own exit.
- **Duplicated Code -> Shotgun Surgery.** The same logic block copied into several
  per-environment files means every fix needs N edits and one will be missed.
  Diff the copies first - claim duplication only when they are really the same.
  The remedy is one shared script or template, with each file keeping only its
  parameters and the call. Name the concrete cost ("a fix touches 4 files").
- **Divergent Change.** One class or file with several independent reasons to
  change (authentication, fetching, storage, integrity checking, content
  negotiation, response writing). Count the reasons and name them. Raise it when
  the diff grows a class past one clear responsibility, and propose the split along
  the seams that already change for different reasons. A class with one reason to
  change is not a finding, and a pre-existing large class the diff does not grow is
  `PRE-EXISTING`, not a blocker.
- Use the smell's established name in the finding so the reader can look it up, and
  always attach the edit cost it causes - a name without a cost is taste.

## Lights and labels for checks 7-9

Severity still follows real impact (`../code-review.md` §5). These are the
default placements; a repository's own review chapter may word them differently and
its wording wins for that repository.

| 燈號 | §7 Requirement conformance | §8 Failure contract | §9 Operability / maintainability |
|---|---|---|---|
| 🔴 建議修正 | an explicit requirement sentence is unmet on a path a user or data can reach (a branch the quantifier covers still behaves the old way) | a reachable failure produces a status or output that contradicts the promised one (a 500, or a 200 with a partial body) | a re-run or an overlapping run breaks the only delivery path or can overwrite published data |
| 🟡 建議改善 | wording-only difference from the requirement; a test not updated for a changed rule | the promise holds, but one exit path leaks a resource, or cancellation is logged as a source failure | a retry fails on a non-critical path; the same logic duplicated in three or more files; a class grown past one responsibility with a concrete edit cost |
| 🟢 小問題或備註 | text differs from a neighbouring screen and the requirement is silent | log wording or a missing metric on an already-correct failure path | duplicated in two places; a naming or tidiness point with no concrete cost |
| ❓ 待確認 | the requirement is ambiguous, or it conflicts with an existing screen | a library's behaviour on bad input cannot be shown | whether the copies are really identical, or whether a cleanup exists in the platform |

**類別標籤.** Prefix each finding's 原因／風險 cell with the category it belongs to,
so the reader can filter: `[Spec]` for §1 business rules and §7-§8, `[Correctness]`
for the rest of §1, §4 and §5, `[Security]` for §2, `[Performance]` for §3,
`[Standards]` for §6 and §9. The label sits beside the three axes and replaces none
of them.

