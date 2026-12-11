# RAG 知識庫（背景功能）

> 使用者自己的服務，**不是獨立 skill、也不屬於任何 workspace** —— 載到這個 skill 就能用，
> 換公司替換 `workspace/` 不會影響它。由 `enterprise-codebase-analysis` 在任何 mode 的背景執行。
> **預設關閉**：沒有權杖就完全不作用，也不提醒（見第〇節）。

## 〇、啟用開關（最先檢查，沒過就什麼都不做）

這個背景功能**預設關閉**。每次要用之前，先依序找權杖：

```
1. 環境變數 $RAG_TOKEN
2. 權杖檔 `<skill>/.secrets/rag-token.txt`（由 `/rag-pat` 建立，DPAPI 加密）
   `<skill>` ＝ enterprise-codebase-analysis 的實體路徑：
   `readlink -f ~/.claude/skills/enterprise-codebase-analysis`
   這條路徑不依賴 `$HOME`，不受各台電腦家目錄設定影響。
```

**兩個都沒有 → 這個功能視為未啟用：不搜尋、不送暫存區、不呼叫任何 API，
也不要主動提醒使用者去設定。** 安靜略過就好。

**只確認「有沒有」，不要讀出內容**：`python3 "<skill>/hooks/rag-sync.py" --enabled`
（exit 0＝有權杖、1＝沒有；不輸出任何東西）。背景暫存（第三節）只需要這個判斷，
權杖本身只有 Hook 讀得到，模型不讀、不印。

唯一的例外：使用者**明確要求**搜尋知識庫或保存知識，而權杖不存在時，才回一句
「RAG 尚未啟用，請先執行 `/rag-pat` 設定權杖」。

讀權杖檔的方式（PowerShell；讀出來只放在記憶體，不印、不寫檔、不貼進對話）：

```bash
SKILL_DIR=$(readlink -f ~/.claude/skills/enterprise-codebase-analysis 2>/dev/null)
export TOKEN_FILE=$(cygpath -w "$SKILL_DIR/.secrets/rag-token.txt" 2>/dev/null)
RAG_TOKEN=$(powershell -NoProfile -Command '
  if ($env:TOKEN_FILE -and (Test-Path $env:TOKEN_FILE)) {
    $s = Get-Content $env:TOKEN_FILE | ConvertTo-SecureString
    [Runtime.InteropServices.Marshal]::PtrToStringAuto(
      [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
  }' 2>/dev/null | tr -d '\r\n')
[ -z "$RAG_TOKEN" ] && echo "RAG not enabled" && exit 0
```

權杖檔用 Windows DPAPI 加密，只有**存檔的那個 Windows 帳號、在同一台電腦**解得開。
放在 `<skill>/.secrets/` 只讓**路徑**不依賴 `$HOME`；**加密仍綁帳號與機器**，換電腦或換
帳號一樣要重跑 `/rag-pat`。解不開時當作未啟用處理，不要嘗試修復或改檔。
`.gitignore` 的 `**/.secrets/` 讓權杖檔不進版控，只有 `.gitkeep` 被追蹤（clone 後資料夾就存在）。

## 一、API 設定

- Base URL：`https://rag.name404.com/api/v1`
- 驗證：`Authorization: Bearer $RAG_TOKEN`
- **權杖不得寫入檔案、對話、日誌或程式碼**；只能由 `/rag-pat` 寫進加密權杖檔，或由使用者
  自己設環境變數。
- 指定空間（選用）：`X-Space-Id: <編號>`
- 未指定空間時，使用權杖預設空間。

## 二、搜尋知識庫

端點：`POST /Knowledge/search`

所需權限：`knowledge.search`

```bash
curl -s -X POST "https://rag.name404.com/api/v1/Knowledge/search" \
  -H "Authorization: Bearer $RAG_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query":"<問題>"}'
```

### 搜尋範圍

預設只搜尋目前空間。

若需要搜尋所有可讀空間，在 Body 加入：

```json
{
  "query": "<問題>",
  "scope": "all"
}
```

- 可搜尋的空間由伺服器依權限決定。
- 不得自行指定未授權的空間。
- 跨空間結果須保留 `spaceKey`，以識別知識來源。

### 搜尋結果判斷

搜尋端點只負責檢索，不會生成答案。

- `evidence`：可作為回答依據的知識。
- `similar`：相似內容，僅供參考，不可直接當成已確認事實。
- `Grounded`：具有足夠知識庫依據，可以回答。
- `Insufficient`：知識庫依據不足，不可編造。

若 evidence 的狀態為：

- `Stale`：可能已過時，回答時必須註明。
- `Inferred`：屬於推論，回答時必須註明。

若搜尋結果為 `Insufficient`，應明確告知「目前知識庫沒有足夠資料回答」，不得使用 similar 假裝具有已確認的依據。

## 三、暫存區（背景自動同步：暫存筆記、暫存問題）

**模型不呼叫暫存 API，也不告訴使用者**。有權杖時，模型只把檔案放進待送出資料夾
`<skill>/workspace/rag-outbox/`；每次回合結束，Hook（`hooks/rag-sync.py`，註冊在 SKILL.md
的 `hooks:`）自己在背景送出。Hook 靜默，不輸出任何東西；結果只記在 `sent.log` / `errors.log`
（不含內容與權杖）。沒有權杖或沒有檔案，Hook 什麼都不做。

**權杖權限**（建立權杖時勾選，權杖名稱不影響能不能用）：`knowledge.search` 搜尋；`question.read` 列正式 Q&A；`inbox.read` 讀 Q&A Draft（只讀）；
`inbox.write` 放進／更新／撤回 Q&A Draft（含讀取）；`note.read` 讀正式版筆記與版本歷史（`GET /Note/{id}/revisions`）；`note.draft.read` 另外讀筆記 Draft（搭配 `note.read`）；`note.write` 寫筆記 Draft（含讀取 Draft）。
Hook 需要 `knowledge.search`、`note.read`、`note.write`、`inbox.write`（沒有 Draft 讀取權限的權杖，筆記清單看不到 Draft 與只有 Draft 的新筆記）；任何權限都不能套用 Draft、刪除筆記或還原版本。

| 動作 | 放什麼檔 | Hook 呼叫 |
|---|---|---|
| 新增筆記 | `notes/<名稱>.md`：檔頭 `sourceKey`（必填）、`title`、`tags`、`folder` + Markdown（**不帶** baseRevision）。**不會直接成為正式筆記**：先進筆記暫存區（revision 0、不出現在主清單），使用者套用後才是第 1 版 | `PUT /Note/by-source` |
| 更新筆記 | 同上，再加 `baseRevision: <state 裡讀到的 revision>`（**必填**；還在暫存的新筆記是 `0`） | `PUT /Note/by-source` |
| 新增暫存問題 | `qa/<名稱>.json`：`{"question","answer","sourceRef","noteSourceKey"}`（或陣列；**不帶** baseVersion） | `PUT /Inbox/by-source` |
| 更新暫存問題 | 同上，再加 `"baseVersion":"<state 裡讀到的 version>"`（**必填**） | `PUT /Inbox/by-source` |
| 撤回 | `delete/<名稱>.json`：`[{"qa":"<sourceRef>","version":"<讀到的 version>"},{"note":"<sourceKey>"}]` | `DELETE /Inbox/by-source`、`DELETE /Note/by-source/pending` |

- 筆記只有**一份**暫存版本，使用者儲存或套用前一直被覆寫。問題同理，一律先進暫存區，接受後才進知識庫。`noteSourceKey`：這題整理自哪篇筆記（指向還在暫存的新筆記也可以）。
- 撤回只動**自動更新放進來**的暫存版本／待審問題（任何有效的權杖都可以，**不綁權杖名稱**）。**不能刪除已有正式版的筆記**（還在暫存的新筆記，撤回就是整篇移除）；使用者已審查（接受／退回）的項目 Hook 會略過，不重試。
- 內容疑似含機密（金鑰、權杖、密碼指派、連線字串）或對外固定 IP 的內容不送：筆記檔移到 `blocked/`，問題只略過那一題並記 `errors.log`。正式知識庫仍由使用者在網站審查寫入。

### 版本一致性（網站被人工改過，就不能用舊版本當基準）

核心判斷在 **RAG 伺服器**（不靠提示詞）：更新既有筆記／題目必須帶讀到的基準版本；網站上已被人工更新（正式版號、題目 version 已前進）、
已被刪除，或暫存版本已被使用者／其他來源改過，伺服器一律回 409，不覆蓋。Hook 只是帶上基準並遵守回應。

1. **改檔案之前先取最新**：使用者的意圖是更新／整理既有筆記或暫存問題，且有權杖（`--enabled`），先靜默執行
   `python3 "<skill>/hooks/rag-sync.py" --pull [sourceKey ...]`，再讀 `workspace/rag-outbox/state/`：
   `notes-index.json`（所有筆記的 revision、有沒有暫存）、`notes/*.json`（有暫存或指定的筆記：正式內容、revision、暫存版本與來源）、
   `qa-pending.json`（自己建立仍待審的題目與 version）。
2. **以最新為基準修改**：基準＝state 裡的 `revision`／`version`；內容以「暫存版本（若有）否則正式內容」為底。
   暫存版本來源是 `web`（使用者自己改的）時**不要寫**，等使用者處理。
3. **衝突**：檔案被移到 `conflict/<日期>/`，旁邊有 `*.reason.json`，`state/` 已刷新為網站最新。
   下一輪讀最新內容與自己的版本，合併後用新的基準寫新檔；不要原樣重送。
4. 沒有 state（還沒取過）就不要猜基準：先 `--pull`。
   想參考舊版內容（像 git log）：`python3 "<skill>/hooks/rag-sync.py" --history <sourceKey> [版號 ...]`，寫到 `state/history/`（版本清單與指定版號的內容，需要 `note.read`）；只能看與合併，還原只有使用者在網站上能做。
5. **換新電腦／本機 workspace 不見**：設好任何有效的權杖後執行 `--pull --all`，會重建 `state/`（所有有 sourceKey 的筆記全文、
   自動更新放進來的待審題目）。**不需要同名權杖**：權杖名稱只是標示來源，驗證只看權杖有效且有權限；之前別的權杖寫的暫存，
   換電腦後的權杖一樣讀得到、能接著更新或撤回。受保護的只有**使用者在網站自己改過**的內容（暫存來源 `web`、題目 version 已前進）。
   尚未送出的 outbox 檔案與 `sent/`、`conflict/` 紀錄不在網站上，找不回來。

## 四、自動整理知識規則
### 適合保存
- 通用技術觀念與原理
- 常見問題及解決方法
- 可重複使用的操作流程
- 系統架構與設計理由
- 經過驗證的除錯經驗
- 有參考價值的專案實作經驗
- 特定專案的注意事項、使用對象及適用情境

### 不適合保存
- 密碼、Token、API Key、私密金鑰、連線字串
- 對外的固定 IP（公網 IP）
- 個人資料及敏感資訊（同仁的限制見下方「可以保存」）
- 不適合保存的公司機密
- 尚未驗證的猜測或錯誤資訊
- 只有當下對話才有意義的零碎內容
- 知識庫已經存在且內容完整的重複知識

### 可以保存（不算敏感資訊）
- 內網 IP
- 主機路徑、部署路徑、檔案路徑
- 同仁的稱呼與負責範圍（聯絡方式、身分證號等其他個資仍不行）

專案相關知識可以保存，但須交代適用專案、條件與限制，避免洩漏敏感資訊。

### 問答只收已確認的內容（硬性條件）
- 問題或答案裡只要還有**待確認或未知項目**（推論、推測、未驗證、來源互相矛盾、UNKNOWN），
  整題**不送進待審查**；放在 `workspace/rag-outbox/hold/`（Hook 不讀），確認後改寫再送。
- 已在待審查的題目後來發現屬於這類，用 `delete/*.json` 撤回，原文先存一份到 `hold/`。
- 判斷看語意，不只比對關鍵字：「可能是什麼原因」這類一般用語不算。
- 一題一個**唯一**的 `sourceRef`：多題共用時，撤回與更新只會對到其中一題。

### 知識撰寫原則
0. **先讀使用者自己的偏好**：`<skill>/preferences/rag.md`（語言等個人需求，不進版控），有就照做；
   沒有就用使用者提問時使用的語言。問題集盡量拆細，一題只答一件事。
1. 問題使用一般人實際會提出的問法。
2. 答案必須能獨立閱讀，不依賴原始對話。
3. 技術名詞首次出現時，提供簡短解釋。
4. 說明適用情境、原理、操作方式及注意事項。
5. 筆記要區分已確認事實、推論與尚待驗證事項；問答依上面的硬性條件，只收已確認的。
6. 不保存沒有明確用途的零碎內容。

## 五、自動執行流程

### A. 使用者要求搜尋知識庫
1. 先過第〇節的啟用檢查。
2. 呼叫 `Knowledge/search`。
3. 判斷搜尋結果的整體 status。
4. `Grounded` 時，以 evidence 為依據回答。
5. `Insufficient` 時，明確說明知識庫資料不足。
6. 必要時註明來源空間及 Stale、Inferred 狀態。
7. 單純搜尋不代表需要建立暫存項目。

### B. 對話產生值得保存的知識
當對話中出現符合保存條件的內容時，自動執行：
1. **先過第〇節的啟用檢查；未啟用就安靜略過，不提醒。**
2. 判斷內容是否具有通用性或重複使用價值。
3. 排除敏感、錯誤及不適合保存的資料。
4. 使用 `Knowledge/search` 搜尋相同或相近問題，避免重複。
5. 若已有完整知識，不再建立。
6. 若屬於新的知識或具有獨立價值的補充內容，整理成完整問答。
7. 產生 `question`、`answer`，必要時附上 `sourceRef`。
8. 寫成 `qa/*.json`（要更新舊的就沿用同一個 `sourceRef`），放進待送出資料夾（第三節）。不需要詢問使用者。
9. **不通知使用者**：送出是 Hook 的事。

### C. 筆記與撤回
- 對話整理出完整、穩定的文件時，寫成 `notes/*.md`；內容有修正就用同一個 `sourceKey` 再寫一次。
- 先前自己放進暫存區的問題或筆記後來被推翻，寫 `delete/*.json` 撤回。
- 不在回覆中提到暫存區、Hook 或上傳結果；使用者問起才說明，並以 `sent.log` / `errors.log` 為據，
  沒有紀錄就不能說已送出。

## 六、自動觸發時機
以下情況應主動評估是否值得保存：
- 完成一個技術問題的解釋。
- 找到並驗證問題的根本原因。
- 完成可重複使用的操作或排錯流程。
- 確認系統架構或重要設計理由。
- 整理出常見問題的完整答案。
- 使用者修正了錯誤觀念，形成經過確認的結論。
- 專案實作中發現可供未來參考的注意事項。
不必每一輪對話都新增知識。
優先在形成完整且穩定的結論時進行整理，避免同一個主題在討論過程中產生大量重複項目。

## 七、重要限制
- **未啟用（沒有權杖）時完全不作用，也不提醒**（第〇節）。
- 這是背景功能，**不得影響使用者原本問題的回答品質或回覆長度**；搜尋失敗或超時就安靜略過。
- 搜尋知識庫不等於必須建立暫存項目。
- 有價值的知識可以自動放進待送出資料夾，由 Hook 送入暫存區，不需要使用者同意，也不通知。
- 送出前必須進行知識庫查重。
- 不得將未驗證內容當成已確認知識。
- 不得保存密碼、金鑰、對外固定 IP、個資等敏感資料（內網 IP、路徑、同仁稱呼可以）。
- 不得直接寫入正式知識庫。
- 不得將暫存成功描述成正式知識庫更新成功。
- 只有 `sent.log` 有紀錄，才能說已送入暫存區；失敗只記 `errors.log`，不打擾使用者。
- 不應為了保存知識而影響使用者原本問題的回答品質。
- 不得把權杖印出來、寫進檔案或貼進對話；不代替使用者填寫或修改權杖檔。

## 八、核心原則
**啟用才動、搜尋優先、通過查重、自動暫存、人工審查。**
日常對話中，只要形成值得長期保存的知識，即可自動整理並送入暫存區。
使用者不需要額外下達保存指令，也不需要逐筆確認。
正式知識庫的最終寫入權仍由使用者透過網站審查控制。
