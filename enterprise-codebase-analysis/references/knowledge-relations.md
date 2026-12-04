# Knowledge Relations - follow links between memory units

Load when a question reaches beyond the memory file just read ("who touches X", "what
does changing Y affect", a flow crossing systems), when a cross-system edge is to be
recorded, or when relations are backfilled. A relation is a **retrieval aid**: current
code and evidence win (`memory-system.md` §2, §4).

## 1. Retrieval - locate precisely, read little

Applies when `<skill>/workspace/memory/shared/nodes.md` exists and the question crosses
systems or reaches beyond the file just read. A code search answers only for the code
in front of you; relations also name consumers whose code is not here - check them
**before** concluding who is affected.

There is **no fixed order**. Take whatever reaches the relevant knowledge with bounded
output:

| Starting point | Useful move |
|---|---|
| names in the question | one grep of the names / IDs over `memory/` - it returns node lines (File + Section) and relation rows together |
| a located file A | read A's `## Relations` rows (repository folder = `repo:<FolderName>`, table in `dependencies.md`), then grep the target IDs in `nodes.md` |
| "who uses X / what is hit" | grep the ID(s) across `memory/`, relation rows only (command below) |

```bash
grep -rnE '^\|.*`(<id>|<id>)`' memory/
```

What matters:

- **read sections, not files**: `grep -n '^##' <File>`, then read from the Section to the
  next heading of the same level (offset / limit); grep large units such as
  `unknowns.md` before reading any of them
- **never read `nodes.md` whole**
- keep output bounded: narrow a broad grep by ID, verb, env or status
- do not read the same section twice; stop when the question is answered

**Retrieval budget (a default, not a limit):** 1 hop, up to 4 additional sections.
When the answer needs more evidence, say why in one line and continue. Never return a
less complete answer to save context. Many rows -> narrow by verb, env or status.

| Failure | Fall back to |
|---|---|
| no `nodes.md`, or the name resolves to no node | existing routing, existing path references, then search |
| no relevant relation | the same; **absence of a row is never "no dependency"** |
| File or Section not found | grep the heading text; report the row that needs fixing |
| row is stale, or the conclusion depends on it | verify in current code; propose `OUTDATED` if it disagrees |

## 2. Nodes - `memory/shared/nodes.md`

One node per line; the **only** place a node's document and section are recorded.

| Column | Content |
|---|---|
| Node ID | `type:name` in backticks. Types: `repo` `db` `table` `sp` `queue` `index` `ext` |
| Aliases | other names used for it, `;` separated |
| File | owning memory file, relative to `memory/`; `-` when nothing documents it |
| Section | the exact heading text in that file; `-` for the whole file |

- A node is something another system can point at on its own. Classes, methods and
  ordinary endpoints are not nodes.
- **IDs are stable.** A moved file, a renamed heading or a new nickname changes File,
  Section or Aliases - never the ID. A wrong or merged ID stays, with
  `retired -> <new ID>` in Aliases, and its rows are repointed in the same change.
- Same name, different thing -> qualify (`table:<db>.<table>`). Cannot tell whether two
  names are one thing -> two nodes, note `UNKNOWN`; never merge on a guess.
- Register a node when it first appears in a relation row; create `nodes.md` from
  `templates/memory/shared/nodes.md` with the first one. To add a node: grep its ID and
  aliases for a duplicate, then append one line with a targeted edit (read only the
  last few lines if the editor requires it) - no whole-file read or rewrite.
- No host, address, account or connection value in an ID or alias.

## 3. Relation rows

Under `## Relations`, in the source repository's `dependencies.md`; a source that is
not a repository (a store, a database job) -> in the memory file that owns that flow.

| Source | Verb | Target | Env | Status | Evidence | Last Verified |
|---|---|---|---|---|---|---|

Source and Target are node IDs only - no paths or links (section 2 owns location).
Status: the five of `memory-system.md` §5. A row is the compact entry form of
`memory-system.md` §6. Key = Source + Verb + Target + Env; update, never duplicate.

| Verb | Direction |
|---|---|
| `CALLS` | source sends a request to target |
| `READS` | source reads target's data |
| `WRITES` | source creates, changes or deletes target's data |
| `TRIGGERS` | source causes target to run |
| `REPLICATES_TO` | source's data is copied into target |

A new verb needs the user's approval.

## 4. Consistency between prose and rows

The row is the index of an edge (who, to whom, how sure); prose owns the mechanism.
**Whenever either is updated, check the other in the same change.** Disagreement that
evidence cannot settle -> mark `CONFLICTING`; never leave two confident versions.
Demotion and corrections follow `memory-operations.md` §9, §12.

## 5. Writing - accumulate from work already done

- Only cross-repository or cross-system edges with lasting retrieval value, already
  seen while doing the task. **No extra code scan and no write just to fill a table.**
- A traced edge that rows lack or contradict is reported as a `RELATION` delta
  (`memory-operations.md` §11), or one line `not recorded: <reason>`. Nothing traced ->
  say nothing.
- It passes the admission gate (`memory-admission.md`) like any fact. A confirmed
  cross-repository edge cites both sides (`memory-system.md` §3).
- Mode B fills rows it has evidence for. Mode C, Mode R and analysis-only requests only
  propose rows; they are written when the user asks.

## 6. Backfilling existing memory

Only on the user's request, in batches: repository folders as `repo:` nodes, then
`dependencies.md` files, then the most cross-referenced shared units, then the rest.

- Source is memory text only - no code scan. Add nodes and tables; **do not rewrite the
  original text**. No quota: value and evidence decide.
- Copy Status, Evidence and date as they are; no date -> `-`. Moving is not
  re-verifying. A verb or direction the text does not state -> no row.
- `unknowns.md` and `corrections.md` never produce a confirmed row.
- Each batch is a candidate list outside memory first; write after approval.
