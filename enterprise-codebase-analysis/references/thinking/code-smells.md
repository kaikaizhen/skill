# Review Check 10 - Code Smells

Loaded with `code-review-checks.md`; part of every review. Judge **what the diff
introduces or makes worse**. A smell the diff does not touch is `PRE-EXISTING`.

| Smell | Ask of the diff |
|---|---|
| Duplicated Code | is the same logic now in two or more places that must change together? |
| Long Method / Large Class | did it grow past one responsibility, or need a comment per section to be followed? |
| Long Parameter List / Data Clumps | do the same values travel together through several signatures? |
| Boolean / Flag Argument | does a flag make one method do two different things? |
| Divergent Change / Shotgun Surgery | one unit with several reasons to change, or one change spread over many units? |
| Feature Envy / Inappropriate Intimacy | does the code mostly work on another type's data, or reach into its internals? |
| Primitive Obsession / Magic Values | a domain concept carried as a bare string or number (`encoded-values.md`)? |
| Repeated Switches | the same branching on one type or status repeated elsewhere? |
| Deep Nesting / Complex Condition | can the reader tell which cases reach a line? |
| Dead Code / Speculative Generality | unused members, commented-out code, abstraction with no second user? |
| Mysterious Name | does a name say something other than what the code does? |
| Message Chains / Middle Man | long navigation chains, or a layer that only forwards? |
| Accidental Complexity | is there indirection, state or configuration the problem itself does not require? |

Reporting:

- Use the smell's established name, label `[Standards]`, and **state the concrete cost**
  (what a future change must touch, or what a reader gets wrong). No cost -> taste, drop it.
- Severity: 🟡 when the cost is concrete, 🟢 when minor. Never 🔴 for the smell alone; if it
  causes a defect, report the defect under its own check.
- The repository's own convention wins: an established local pattern is not a finding.
- Suggest the smallest remedy; never ask for a refactor outside the ticket's scope.
