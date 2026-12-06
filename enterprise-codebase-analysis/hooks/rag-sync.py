#!/usr/bin/env python3
"""
RAG 暫存區背景同步 Hook（Claude Code 的 Stop 事件）。

偵測到權杖就自己在背景把「暫存筆記」與「暫存問題」的新增、更新、撤回送到 RAG 暫存區；
完全靜默：不輸出任何東西給使用者（stdout / stderr 都是空的），結果只寫在待送出資料夾的日誌裡。
沒有權杖、或沒有待送出的檔案，就什麼都不做。任何錯誤都只記錄，exit 0，絕不阻擋 Claude。

權杖只有這支腳本讀得到：模型不讀、不印，也不會出現在對話與日誌；上傳是 Hook 事件觸發的，不是模型自己呼叫 API。

  <skill>/workspace/rag-outbox/        （環境變數 RAG_OUTBOX 可改位置）
    notes/<名稱>.md   新增或更新筆記：檔頭（sourceKey、title、tags、folder）+ Markdown 內文
    qa/<名稱>.json    新增或更新暫存問題：{"question","answer","sourceRef","noteSourceKey"}（或這種物件的陣列）
    delete/<名稱>.json 撤回：[{"qa":"<sourceRef>"}, {"note":"<sourceKey>"}]
    sent/ blocked/    處理完的檔案 / 疑似含機密而不送出的檔案（依日期分資料夾）
    sent.log errors.log   一行一筆的紀錄（不含內容、不含權杖）

  筆記   PUT    /Note/by-source          沒有這個 sourceKey 就建立；已經有就只寫那一篇唯一的暫存版本，
                                        使用者儲存或套用之前不會變成正式版
  問題   PUT    /Inbox/by-source         以 sourceRef 為固定識別：沒有就建立，有就更新；使用者已審查過的不再動
  撤回   DELETE /Inbox/by-source?ref=    只撤回自己（同一把權杖）建立、仍待審的那一題
         DELETE /Note/by-source/pending?key=   只撤回自己寫入的暫存版本；不會刪除筆記本身

  python3 rag-sync.py --enabled     只檢查有沒有可用的權杖（exit 0 = 有、1 = 沒有），不輸出、不讀出權杖內容

環境變數：RAG_TOKEN | RAG_BASE_URL | RAG_SPACE_ID | RAG_OUTBOX | RAG_HOOK_DISABLED=1
只用標準函式庫（Python 3.8+），Windows / macOS / Linux 都能跑。
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASE = "https://rag.name404.com/api/v1"
SKILL_DIR = Path(__file__).resolve().parent.parent
MAX_TITLE, MAX_NOTE, MAX_QUESTION, MAX_ANSWER, MAX_KEY, MAX_FILES = 200, 200_000, 500, 20_000, 200, 50

# 疑似機密：只用「標籤」回報，絕不把比對到的內容寫進日誌
SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("rag-token", re.compile(r"\brag_pat_[A-Za-z0-9_-]{8,}")),
    ("credential-assignment", re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token)\b\s*[:=]\s*[\"']?[^\s\"']{6,}")),
    ("connection-string", re.compile(r"(?i)\b(pwd|password)\s*=\s*[^;\s]{3,}")),
]


class Stop(Exception):
    """這一輪不要再送了（未授權、被限流、服務不可用）：檔案保留，下次 Stop 再試"""


def now():
    return datetime.datetime.now()


def outbox_dir():
    return Path(os.environ.get("RAG_OUTBOX") or (SKILL_DIR / "workspace" / "rag-outbox"))


def log(outbox, name, entry):
    entry = dict(entry, time=now().isoformat(timespec="seconds"))
    with open(outbox / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_token():
    token = os.environ.get("RAG_TOKEN", "").strip()
    if token:
        return token
    path = SKILL_DIR / ".secrets" / "rag-token.txt"
    if not path.is_file():
        return ""
    if os.name == "nt":
        # Windows：/rag-pat 以 DPAPI 加密存放，只有同一個帳號、同一台電腦解得開
        script = (
            "$s = Get-Content -LiteralPath $env:RAG_TOKEN_FILE | ConvertTo-SecureString;"
            "[Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))"
        )
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=20, env=dict(os.environ, RAG_TOKEN_FILE=str(path)))
            return out.stdout.strip() if out.returncode == 0 else ""
        except Exception:
            return ""
    # macOS / Linux：純文字檔，只有擁有者能讀才接受（其他人讀得到的權杖檔視為不安全，不使用）
    try:
        if path.stat().st_mode & 0o077:
            return ""
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def secret_labels(*texts):
    return [label for label, pattern in SECRET_PATTERNS if any(pattern.search(t or "") for t in texts)]


class Api:
    def __init__(self, base, token, space):
        self.base, self.token, self.space = base.rstrip("/"), token, space

    def call(self, method, path, body=None):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json"}
        if self.space:
            headers["X-Space-Id"] = str(self.space)
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(raw) if raw.strip() else None)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = None
            return e.code, payload
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Stop("無法連到 RAG 服務：" + type(e).__name__)


def error_text(payload):
    if isinstance(payload, dict):
        for key in ("message", "error", "title", "detail"):
            if isinstance(payload.get(key), str):
                return payload[key][:200]
    return ""


def classify(status, payload):
    """成功 -> 'ok'；使用者已審查或不是自己的 -> 'terminal'（不重試）；其他錯誤 -> 'error'；整輪都該停 -> 丟 Stop"""
    if 200 <= status < 300:
        return "ok", ""
    if status in (401, 403):
        raise Stop("權杖無效或沒有權限（%d）：需要 note.write 與 inbox.write" % status)
    if status in (429, 502, 503, 504):
        raise Stop("服務忙碌或限流（%d），下次再送" % status)
    return ("terminal" if status == 409 else "error"), "%d %s" % (status, error_text(payload))


def parse_note(path):
    text = path.read_text(encoding="utf-8")
    meta, body = {}, text
    m = re.match(r"\A---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)\Z", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body = m.group(2)
    tags = [t.strip().strip("\"'") for t in meta.get("tags", "").strip("[]").split(",") if t.strip().strip("\"'")]
    heading = re.search(r"^#\s+(.+)$", body, re.M)
    title = meta.get("title") or (heading.group(1) if heading else path.stem)
    return {"sourceKey": (meta.get("sourceKey") or "notes/" + path.name).strip(), "title": title.strip(), "content": body, "tags": tags, "folderPath": meta.get("folder", "").strip() or None}


def finish(outbox, path, bucket):
    dest = outbox / bucket / now().strftime("%Y%m%d")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / path.name
    if target.exists():
        target = dest / (path.stem + "." + now().strftime("%H%M%S%f") + path.suffix)
    shutil.move(str(path), str(target))


def send_note(api, outbox, path):
    note = parse_note(path)
    problems = []
    if not note["title"] or len(note["title"]) > MAX_TITLE:
        problems.append("標題必須 1~%d 字" % MAX_TITLE)
    if not note["sourceKey"] or len(note["sourceKey"]) > MAX_KEY:
        problems.append("sourceKey 必須 1~%d 字" % MAX_KEY)
    if len(note["content"]) > MAX_NOTE:
        problems.append("內文超過 %d 字" % MAX_NOTE)
    labels = secret_labels(note["title"], note["content"])
    if labels:
        finish(outbox, path, "blocked")
        log(outbox, "errors.log", {"kind": "note", "file": path.name, "blocked": labels})
        return
    if problems:
        log(outbox, "errors.log", {"kind": "note", "file": path.name, "invalid": problems})
        return
    body = {"sourceKey": note["sourceKey"], "title": note["title"], "content": note["content"]}
    if note["tags"]:
        body["tags"] = note["tags"]
    if note["folderPath"]:
        body["folderPath"] = note["folderPath"]
    status, payload = api.call("PUT", "/Note/by-source", body)
    outcome, problem = classify(status, payload)
    if outcome != "ok":
        log(outbox, "errors.log", {"kind": "note", "file": path.name, "status": status, "error": problem})
        return
    finish(outbox, path, "sent")
    log(outbox, "sent.log", {"kind": "note", "op": "created" if status == 201 else "staged", "sourceKey": note["sourceKey"], "noteId": (payload or {}).get("id")})


def send_qa(api, outbox, path):
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        log(outbox, "errors.log", {"kind": "qa", "file": path.name, "invalid": ["不是有效的 JSON"]})
        return
    items = items if isinstance(items, list) else [items]
    remaining = []
    for item in items:
        if not isinstance(item, dict):
            continue
        q, a = str(item.get("question", "")).strip(), str(item.get("answer", "")).strip()
        digest = hashlib.sha256((q + "\n" + a).encode("utf-8")).hexdigest()[:12]
        ref = str(item.get("sourceRef") or "").strip() or "auto:" + digest  # 沒給識別：以內容雜湊（同一題重送不會重複）
        note_key = str(item.get("noteSourceKey") or "").strip() or None
        labels = secret_labels(q, a)
        if labels:
            log(outbox, "errors.log", {"kind": "qa", "file": path.name, "ref": ref[:60], "blocked": labels})
            continue
        if not q or not a or len(q) > MAX_QUESTION or len(a) > MAX_ANSWER or len(ref) > 500:
            log(outbox, "errors.log", {"kind": "qa", "file": path.name, "ref": ref[:60], "invalid": ["問題 1~%d 字、答案 1~%d 字" % (MAX_QUESTION, MAX_ANSWER)]})
            continue
        body = {"sourceRef": ref, "question": q, "answer": a}
        if note_key:
            body["noteSourceKey"] = note_key
        status, payload = api.call("PUT", "/Inbox/by-source", body)
        outcome, problem = classify(status, payload)
        if outcome == "ok":
            log(outbox, "sent.log", {"kind": "qa", "op": "created" if status == 201 else "updated", "ref": ref[:80], "draftId": (payload or {}).get("id")})
        elif outcome == "terminal":
            log(outbox, "sent.log", {"kind": "qa", "op": "skipped-reviewed", "ref": ref[:80], "note": problem})
        else:
            log(outbox, "errors.log", {"kind": "qa", "file": path.name, "ref": ref[:80], "status": status, "error": problem})
            remaining.append(item)  # 例如來源筆記還沒送出（404）：下次再試
    if remaining:
        path.write_text(json.dumps(remaining, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        finish(outbox, path, "sent")


def send_delete(api, outbox, path):
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        log(outbox, "errors.log", {"kind": "delete", "file": path.name, "invalid": ["不是有效的 JSON"]})
        return
    items = items if isinstance(items, list) else [items]
    remaining = []
    for item in items:
        if isinstance(item, dict) and item.get("qa"):
            kind, key = "qa", str(item["qa"]).strip()
            status, payload = api.call("DELETE", "/Inbox/by-source?ref=" + urllib.parse.quote(key, safe=""))
        elif isinstance(item, dict) and item.get("note"):
            kind, key = "note-staging", str(item["note"]).strip()
            status, payload = api.call("DELETE", "/Note/by-source/pending?key=" + urllib.parse.quote(key, safe=""))
        else:
            continue
        outcome, problem = classify(status, payload)
        if outcome == "ok":
            log(outbox, "sent.log", {"kind": kind, "op": "withdrawn", "key": key[:80]})
        elif outcome == "terminal" or status == 404:
            # 已被使用者審查、不是自己寫的、或根本沒有：不能（也不需要）撤回，不重試
            log(outbox, "sent.log", {"kind": kind, "op": "skipped", "key": key[:80], "note": problem})
        else:
            log(outbox, "errors.log", {"kind": kind, "file": path.name, "key": key[:80], "status": status, "error": problem})
            remaining.append(item)
    if remaining:
        path.write_text(json.dumps(remaining, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        finish(outbox, path, "sent")


def run():
    if os.environ.get("RAG_HOOK_DISABLED") == "1":
        return 0
    outbox = outbox_dir()

    def files(sub, pattern):
        return sorted((outbox / sub).glob(pattern))[:MAX_FILES] if (outbox / sub).is_dir() else []

    notes, qas, deletes = files("notes", "*.md"), files("qa", "*.json"), files("delete", "*.json")
    if not (notes or qas or deletes):
        return 0
    token = read_token()
    if not token:
        return 0  # 沒有權杖 = 功能未啟用：安靜略過
    api = Api(os.environ.get("RAG_BASE_URL") or DEFAULT_BASE, token, os.environ.get("RAG_SPACE_ID"))
    try:
        for path in notes:
            send_note(api, outbox, path)  # 先送筆記：問題可以指向剛送出的筆記
        for path in qas:
            send_qa(api, outbox, path)
        for path in deletes:
            send_delete(api, outbox, path)  # 撤回最後做：同一輪裡先新增再撤回，結果就是撤回
    except Stop as stop:
        log(outbox, "errors.log", {"kind": "stop", "error": str(stop)})
    except Exception as exc:  # 任何預期外的錯誤都不能影響 Claude
        log(outbox, "errors.log", {"kind": "unexpected", "error": type(exc).__name__})
    return 0


if __name__ == "__main__":
    if "--enabled" in sys.argv[1:]:
        sys.exit(0 if (os.environ.get("RAG_HOOK_DISABLED") != "1" and read_token()) else 1)
    try:
        sys.stdin.read()  # Stop 事件的 JSON（用不到；讀掉避免上游寫入時中斷）
    except Exception:
        pass
    try:
        run()
    except Exception:
        pass
    sys.exit(0)
