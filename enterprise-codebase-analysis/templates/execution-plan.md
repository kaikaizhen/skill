# <Ticket> 執行計畫

<!-- Fixed format for `<Ticket>執行計畫.md` (`<workspace>/issue/<RepoName>/<Ticket>/`).
     Exactly these seven sections, in this order. Evidence and
     justification live in the issue analysis (`<Ticket>.md`), not here; a row points
     there instead of repeating it. Update the file as work proceeds: ☐ -> ☑ in place,
     never a second copy. Local only, never committed. -->

- 卡片：<Ticket> <title>
- 倉庫／分支：<RepoName>，`<branch>`（基準：<authoritative baseline commit>）
- 狀態：計畫｜實作中｜待驗收｜完成（<date>）
- 標記：CONFIRMED＝已讀程式確認；INFERRED＝推論；UNKNOWN＝無證據

---

## 1. 架構

<!-- The components this change touches and how data / calls flow between them, as a
     Mermaid diagram. Draw only what the change reaches: new or changed parts
     (`:::changed`), existing parts it depends on (`:::existing`), and external
     systems / stores (`:::external`). Label each arrow with what travels (request,
     message, file, row) and its trigger (user, schedule, event). Mark sync vs async
     (solid vs dashed), where a failure leaves state behind (`failure:`; see
     `thinking/failure-modes.md`), and the trust boundary if one is crossed. Use the
     names the code uses, with `path` in a label only where it helps. If the change
     is one method in one class, one line replaces the diagram: `單一元件，無架構變化`. -->

```mermaid
flowchart LR
    U["使用者 / 排程 / 事件"] -->|請求| API["ServiceA API"]:::changed
    API --> SVC["XxxService（新增方法）"]:::changed
    SVC --> REPO["XxxRepository"]:::existing
    REPO --> DB[("資料庫")]:::external
    SVC -.->|非同步：訊息 / 檔案| TGT["下游系統 / 索引 / 快取"]:::external
    SVC -. "failure: 失敗留在佇列，可重送" .-> LOG["失敗清單 / log"]:::changed
    classDef changed fill:#d1e7dd,stroke:#0f5132
    classDef existing fill:#e2e3e5,stroke:#41464b
    classDef external fill:#cfe2ff,stroke:#084298
```

## 2. 驗收原則

<!-- The things that MUST be achieved - the main axis of this ticket. Numbered, 3-5
     items, each one observable and non-negotiable, taken from the ticket's own
     requirement and acceptance criteria (HARD RULE 12), not from our preferences.
     If the work would deviate from any of them (a different outcome, a narrower
     scope, a trade-off that drops one), STOP and ask the user before going on.
     Every principle is covered by at least one row of 完成矩陣 (name the C id). -->

1. <必須達成的結果，可觀察、不可妥協> （對應 C1）
2. <第二項> （對應 C2）
3. <第三項> （對應 C3）

## 3. 執行矩陣

<!-- One row per change. 狀態: 可先做 / 受阻 (say what blocks it). 完成: ☐ / ☑ + what
     was actually verified. 寫時避開 = review points the row touches, as instructions
     (`thinking/explanation-standard.md` §4; failure modes per `thinking/failure-modes.md`:
     goal 1 debuggable / 2 easy to intervene / 3 keeps running). `-` if none. -->

| ID | 項目 | 修改位置 | 寫時避開 | 狀態 | 完成 | 受阻原因／要先確認的東西 | 對應待確認 |
|---|---|---|---|---|---|---|---|
| E1 | <what changes> | `<path:line>` / <method> | <failure / quantifier / callers / boundary / re-run, or `-`> | 可先做 | ☐ | 無 | |

## 4. 待確認矩陣

<!-- Every ❓ / ❌ row of the plan becomes a row here with who answers and what it
     blocks. 目前暫定假設 is what the work assumes until answered. Resolved rows stay,
     marked `已決議（誰、何時）`, with the answer. -->

| ID | 問題 | 問誰 | 擋住 | 目前暫定假設 |
|---|---|---|---|---|
| Q1 | <one concrete question, with the exact command / SQL / file that would settle it> | <owner> | E1 | <assumption> |

## 5. 測試矩陣

<!-- 類型: 單元 / 整合 / 本機腳本 / 手動. 可先做: ✓ or 受阻 (<Q id>). Include a case per
     non-`unchanged` Gate 5 row, per failure path in 寫時避開, and each side effect
     firing once on success and not on failure. A case that needs a DB write goes
     through the DB Mutation Approval first. -->

| ID | 對象 | 情境 | 預期 | 類型 | 可先做 |
|---|---|---|---|---|---|
| T01 | <unit / endpoint / job> | <input or state> | <observable result> | 單元 | ✓ |

## 6. 完成矩陣

<!-- The ticket is done when every row is ☑. 完成條件 is observable; 驗證方式 names the
     test id, command or person. Always include: build passes, related tests pass,
     every 待確認 row answered or accepted by the user, self-review (Gate 6) done,
     local commit after Approval Gate #2 (never push). -->

| ID | 完成條件 | 驗證方式 | 狀態 |
|---|---|---|---|
| C1 | <observable condition> | <T01 / command / person> | ☐ |

## 7. 上線順序

<!-- The order things reach each environment, as a Mermaid flowchart. One node per
     step, the E / C / Q ids from the matrices in the label, arrows = "must finish
     before". Show what only a person can do (secrets, config, DB or infra changes,
     approvals) as a distinct node, a blocking 待確認 as a dashed edge, and the
     rollback point of each risky step. Order matters when something must exist
     before the code runs (config, secret, schema, data load) or when two parts must
     go together. No step here that is not in 執行矩陣. -->

```mermaid
flowchart TD
    A["E1 程式合併、CI 通過 (C1)"] --> B["qa 部署"]
    B --> C["qa 驗證 (T01-T05)"]
    C --> D["stg 部署"]
    X(["人工：建立 Secret / 設定 (E8)"]):::manual --> D
    Q1{{"Q1 待確認：<blocking question>"}}:::block -.->|答覆後才能做| D
    D --> E["stg 全流程驗證 (C8)"]
    E --> F["prod 部署"]
    F --> G["prod 驗證與觀察 (C10)"]
    F -. "失敗：回滾點 = 前一版映像" .-> R["回滾"]
    classDef manual fill:#fff3cd,stroke:#b58900
    classDef block fill:#f8d7da,stroke:#b02a37
```
