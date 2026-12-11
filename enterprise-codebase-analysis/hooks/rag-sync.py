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
    sent/ blocked/ conflict/   處理完的檔案 / 疑似含機密而不送出的檔案 / 與網站最新版本衝突而沒送出的檔案（依日期分資料夾）
    state/            --pull 取回的網站最新狀態
    sent.log errors.log   一行一筆的紀錄（不含內容、不含權杖）

  筆記   PUT    /Note/by-source          沒有這個 sourceKey：先建立成「尚未有正式版」的暫存筆記（revision 0），使用者套用後才成為第 1 版；
                                        已經有：只寫那一篇唯一的暫存版本，使用者儲存或套用之前不會變成正式版
  問題   PUT    /Inbox/by-source         以 sourceRef 為固定識別：沒有就建立，有就更新；使用者已審查過的不再動
  撤回   DELETE /Inbox/by-source?ref=    撤回自動更新放進來、仍待審的那一題（不綁權杖名稱）
         DELETE /Note/by-source/pending?key=   撤回暫存版本（不綁權杖名稱）；不會刪除已有正式版的筆記

  python3 rag-sync.py --enabled     只檢查有沒有可用的權杖（exit 0 = 有、1 = 沒有），不輸出、不讀出權杖內容
  python3 rag-sync.py --pull [--all] [sourceKey ...]
                                    從網站取回最新狀態到 <outbox>/state/（模型改檔案之前先讀它，才不會用過時的版本當基準；
                                    --all＝所有有 sourceKey 的筆記都取全文，換新電腦重建本機狀態用）：
                                      state/notes-index.json   所有筆記的 sourceKey / revision / 有沒有暫存版本
                                      state/notes/<key>.json   有暫存版本、指定、或先前取過的筆記：正式內容、revision、暫存版本（內容 / 來源 / sequence）
                                      state/qa-pending.json    自動更新放進來、仍待審的題目與目前的 version（不綁權杖名稱，換電腦、換權杖都讀得到）
                                    每次推送之後也會自動刷新
  python3 rag-sync.py --history <sourceKey> [版號 ...]
                                    往回看一篇筆記的版本歷史（像 git log，只含正式版）：
                                      state/history/<key>.json          每個正式版的版號、來源、種類（建立／儲存／套用 Draft／還原）、時間
                                      state/history/<key>-v<版號>.json  指定版號的完整內容（可帶多個）
                                    需要 note.read；舊版內容只用來參考與合併，不能由 Hook 還原（還原只有使用者在網站上能做）

版本一致性（核心邏輯在 RAG 伺服器，這裡只是帶上基準並遵守回應）：
  筆記 front matter 的 baseRevision、題目的 baseVersion 必須是「讀到的最新值」；網站上已被人工更新（版號 / version 已前進）、
  已被刪除、或暫存版本已被使用者改過，伺服器回 409，這裡不重試、不覆蓋：檔案移到 conflict/ 並附 <名稱>.reason.json，
  同時刷新 state/，讓模型下一輪根據最新內容重新合併再寫新檔。

環境變數：RAG_TOKEN | RAG_BASE_URL | RAG_SPACE_ID | RAG_OUTBOX | RAG_HOOK_DISABLED=1
只用標準函式庫（Python 3.8+），Windows / macOS / Linux 都能跑。
"""
import datetime
import hashlib
import ipaddress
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


IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)")
VERSION_PREFIX = re.compile(r"(?i)(version|版本)\s*[=:：]?\s*\Z")


def has_public_ip(text):
    """對外的固定 IP 不能送；內網、loopback、link-local、文件保留網段可以。前面標明是版本號的四段數字不算"""
    for m in IPV4.finditer(text):
        try:
            ip = ipaddress.ip_address(m.group())
        except ValueError:
            continue
        if ip.is_global and not ip.is_multicast and not VERSION_PREFIX.search(text[max(0, m.start() - 12):m.start()]):
            return True
    return False


def secret_labels(*texts):
    labels = [label for label, pattern in SECRET_PATTERNS if any(pattern.search(t or "") for t in texts)]
    if any(has_public_ip(t or "") for t in texts):
        labels.append("public-ip")
    return labels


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
        raise Stop("權杖無效，或沒有這個動作需要的權限（%d）：寫入筆記 Draft 需要 note.write、寫入 Q&A Draft 需要 inbox.write、讀取最新狀態需要 note.read / inbox.read" % status)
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
    base = meta.get("baseRevision", "").strip()
    return {"sourceKey": (meta.get("sourceKey") or "notes/" + path.name).strip(), "title": title.strip(), "content": body, "tags": tags, "folderPath": meta.get("folder", "").strip() or None, "baseRevision": int(base) if base.isdigit() else None}


def finish(outbox, path, bucket):
    dest = outbox / bucket / now().strftime("%Y%m%d")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / path.name
    if target.exists():
        target = dest / (path.stem + "." + now().strftime("%H%M%S%f") + path.suffix)
    shutil.move(str(path), str(target))
    return target


def park(outbox, path, kind, key, status, message, item=None):
    """與網站最新版本衝突：不送、不重試。整個檔案（或其中一項）移到 conflict/，旁邊留下原因，下一輪由模型根據最新內容重新合併"""
    reason = {"kind": kind, "key": key[:200], "status": status, "message": message, "time": now().isoformat(timespec="seconds")}
    if item is None:
        target = finish(outbox, path, "conflict")
    else:
        dest = outbox / "conflict" / now().strftime("%Y%m%d")
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / (path.stem + "." + now().strftime("%H%M%S%f") + ".json")
        target.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    target.with_name(target.stem + ".reason.json").write_text(json.dumps(reason, ensure_ascii=False, indent=2), encoding="utf-8")
    log(outbox, "errors.log", {"kind": kind, "conflict": True, "key": key[:80], "status": status})


def safe_name(key):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", key)[:80] + "-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


def write_state(outbox, rel, data):
    target = outbox / "state" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(target))


def pull_note(api, outbox, key):
    status, payload = api.call("GET", "/Note/by-source?key=" + urllib.parse.quote(key, safe=""))
    target = outbox / "state" / "notes" / (safe_name(key) + ".json")
    if status == 404:
        if target.exists():
            target.unlink()  # 網站上已經沒有這篇
        return
    outcome, _ = classify(status, payload)
    if outcome != "ok" or not isinstance(payload, dict):
        return
    keep = ("id", "sourceKey", "title", "content", "revision", "version", "hasPending", "pending", "tags", "folderPath", "updateAt")
    data = {k: payload.get(k) for k in keep}
    data["fetchedAt"] = now().isoformat(timespec="seconds")
    write_state(outbox, "notes/" + safe_name(key) + ".json", data)


def pull(api, outbox, keys=(), everything=False):
    """取回網站最新狀態到 state/：筆記索引、有暫存版本（或指定、先前取過）的筆記全文、自己建立仍待審的題目"""
    try:
        pull_qa(api, outbox)
    except Stop as stop:
        log(outbox, "errors.log", {"kind": "pull-qa", "error": str(stop)})
    try:
        pull_notes(api, outbox, keys, everything)
    except Stop as stop:  # 沒有 note.read 等：只略過這一部分
        log(outbox, "errors.log", {"kind": "pull-notes", "error": str(stop)})


def pull_history(api, outbox, key, revisions):
    """往回看一篇筆記的正式版歷史：版本清單，加上指定版號的完整內容"""
    status, note = api.call("GET", "/Note/by-source?key=" + urllib.parse.quote(key, safe=""))
    base = safe_name(key)
    if status == 404:
        return
    outcome, _ = classify(status, note)
    if outcome != "ok" or not isinstance(note, dict):
        return
    note_id = note.get("id")
    status, rows = api.call("GET", "/Note/%s/revisions" % note_id)
    outcome, _ = classify(status, rows)
    if outcome != "ok" or not isinstance(rows, list):
        return
    keep = ("revision", "title", "source", "kind", "createAt", "contentLength", "isCurrent")
    write_state(outbox, "history/%s.json" % base, {"sourceKey": key, "noteId": note_id, "currentRevision": note.get("revision"), "fetchedAt": now().isoformat(timespec="seconds"), "revisions": [{k: r.get(k) for k in keep} for r in rows]})
    for rev in revisions:
        status, one = api.call("GET", "/Note/%s/revisions/%d" % (note_id, rev))
        outcome, _ = classify(status, one)
        if outcome == "ok" and isinstance(one, dict):
            write_state(outbox, "history/%s-v%d.json" % (base, rev), {k: one.get(k) for k in keep + ("content",)})


def pull_notes(api, outbox, keys, everything=False):
    status, items = api.call("GET", "/Note")
    outcome, _ = classify(status, items)
    if outcome == "ok" and isinstance(items, list):
        index = [{k: n.get(k) for k in ("id", "sourceKey", "title", "revision", "hasPending", "updateAt")} for n in items]
        write_state(outbox, "notes-index.json", {"fetchedAt": now().isoformat(timespec="seconds"), "notes": index})
        present = {n.get("sourceKey") for n in items if n.get("sourceKey")}
        wanted = {n["sourceKey"] for n in items if n.get("sourceKey") and (everything or n.get("hasPending"))} | {k for k in keys if k in present}
        cached = outbox / "state" / "notes"
        if cached.is_dir():
            for f in cached.glob("*.json"):  # 先前取過的也一併刷新；網站上已刪除的就移除
                try:
                    key = json.loads(f.read_text(encoding="utf-8")).get("sourceKey")
                except ValueError:
                    key = None
                if key in present:
                    wanted.add(key)
                else:
                    f.unlink()
        for key in sorted(wanted):
            pull_note(api, outbox, key)


def pull_qa(api, outbox):
    status, mine = api.call("GET", "/Inbox/mine")
    outcome, _ = classify(status, mine)
    if outcome == "ok" and isinstance(mine, list):
        keep = ("id", "sourceRef", "question", "answer", "version", "noteID", "qaItemTypeID", "createAt")
        write_state(outbox, "qa-pending.json", {"fetchedAt": now().isoformat(timespec="seconds"), "items": [{k: d.get(k) for k in keep} for d in mine]})


def reviewed(api, ref):
    """這題是不是已經被使用者接受／拒絕（已審查的不再動，也不算衝突）"""
    status, payload = api.call("GET", "/Inbox/by-source?ref=" + urllib.parse.quote(ref, safe=""))
    return status == 200 and isinstance(payload, dict) and payload.get("status") not in (None, "Pending")


def send_note(api, outbox, path, touched):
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
    if note["baseRevision"] is not None:
        body["baseRevision"] = note["baseRevision"]
    status, payload = api.call("PUT", "/Note/by-source", body)
    outcome, problem = classify(status, payload)
    if outcome == "terminal" or (status == 400 and "baseRevision" in error_text(payload)):
        # 網站上已被更新／刪除、暫存已被使用者改過，或沒帶基準版號：不覆蓋，等模型讀最新內容後重新合併
        park(outbox, path, "note", note["sourceKey"], status, error_text(payload))
        touched.add(("note", note["sourceKey"]))
        return
    if outcome != "ok":
        log(outbox, "errors.log", {"kind": "note", "file": path.name, "status": status, "error": problem})
        return
    touched.add(("note", note["sourceKey"]))
    finish(outbox, path, "sent")
    log(outbox, "sent.log", {"kind": "note", "op": "staged-new" if status == 201 else "staged", "sourceKey": note["sourceKey"], "noteId": (payload or {}).get("id")})


def keep_unsent(path, items):
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def send_qa(api, outbox, path, touched):
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        log(outbox, "errors.log", {"kind": "qa", "file": path.name, "invalid": ["不是有效的 JSON"]})
        return
    items = items if isinstance(items, list) else [items]
    remaining = []
    index = 0
    try:
        for index, item in enumerate(items):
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
            if item.get("baseVersion"):
                body["baseVersion"] = str(item["baseVersion"])
            status, payload = api.call("PUT", "/Inbox/by-source", body)
            outcome, problem = classify(status, payload)
            touched.add(("qa", ref))
            if outcome == "ok":
                log(outbox, "sent.log", {"kind": "qa", "op": "created" if status == 201 else "updated", "ref": ref[:80], "draftId": (payload or {}).get("id")})
            elif outcome == "terminal" or (status == 400 and "baseVersion" in error_text(payload)):
                if reviewed(api, ref):
                    log(outbox, "sent.log", {"kind": "qa", "op": "skipped-reviewed", "ref": ref[:80], "note": problem})
                else:
                    park(outbox, path, "qa", ref, status, error_text(payload), item=item)  # 網站上已被修改／刪除：不覆蓋
            else:
                log(outbox, "errors.log", {"kind": "qa", "file": path.name, "ref": ref[:80], "status": status, "error": problem})
                remaining.append(item)  # 例如來源筆記還沒送出（404）：下次再試
    except Stop:
        keep_unsent(path, remaining + items[index:])  # 送過的拿掉，下次接著送
        raise
    if remaining:
        path.write_text(json.dumps(remaining, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        finish(outbox, path, "sent")


def send_delete(api, outbox, path, touched):
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        log(outbox, "errors.log", {"kind": "delete", "file": path.name, "invalid": ["不是有效的 JSON"]})
        return
    items = items if isinstance(items, list) else [items]
    remaining = []
    index = 0
    try:
        for index, item in enumerate(items):
            if isinstance(item, dict) and item.get("qa"):
                kind, key = "qa", str(item["qa"]).strip()
                version = "&version=" + urllib.parse.quote(str(item["version"]), safe="") if item.get("version") else ""
                status, payload = api.call("DELETE", "/Inbox/by-source?ref=" + urllib.parse.quote(key, safe="") + version)
            elif isinstance(item, dict) and item.get("note"):
                kind, key = "note-staging", str(item["note"]).strip()
                status, payload = api.call("DELETE", "/Note/by-source/pending?key=" + urllib.parse.quote(key, safe=""))
            else:
                continue
            outcome, problem = classify(status, payload)
            touched.add(("qa" if kind == "qa" else "note", key))
            if outcome == "ok":
                log(outbox, "sent.log", {"kind": kind, "op": "withdrawn", "key": key[:80]})
            elif outcome == "terminal" and kind == "qa" and not reviewed(api, key):
                park(outbox, path, "delete", key, status, error_text(payload), item=item)  # 使用者在網站上改過這題：不撤回
            elif outcome == "terminal" or status == 404:
                # 已被使用者審查、不是自己寫的、或根本沒有：不能（也不需要）撤回，不重試
                log(outbox, "sent.log", {"kind": kind, "op": "skipped", "key": key[:80], "note": problem})
            else:
                log(outbox, "errors.log", {"kind": kind, "file": path.name, "key": key[:80], "status": status, "error": problem})
                remaining.append(item)
    except Stop:
        keep_unsent(path, remaining + items[index:])  # 送過的拿掉，下次接著送
        raise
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
    touched = set()
    try:
        for path in notes:
            send_note(api, outbox, path, touched)  # 先送筆記：問題可以指向剛送出的筆記
        for path in qas:
            send_qa(api, outbox, path, touched)
        for path in deletes:
            send_delete(api, outbox, path, touched)  # 撤回最後做：同一輪裡先新增再撤回，結果就是撤回
        if touched:
            pull(api, outbox, keys=[k for kind, k in touched if kind == "note"])  # 推送後刷新本機的網站最新狀態
    except Stop as stop:
        log(outbox, "errors.log", {"kind": "stop", "error": str(stop)})
    except Exception as exc:  # 任何預期外的錯誤都不能影響 Claude
        log(outbox, "errors.log", {"kind": "unexpected", "error": type(exc).__name__})
    return 0


if __name__ == "__main__":
    if "--enabled" in sys.argv[1:]:
        sys.exit(0 if (os.environ.get("RAG_HOOK_DISABLED") != "1" and read_token()) else 1)
    if "--history" in sys.argv[1:]:
        # 往回看一篇筆記的版本歷史；沒有權杖就什麼都不做；不輸出任何東西
        try:
            args = [a for a in sys.argv[1:] if not a.startswith("--")]
            if os.environ.get("RAG_HOOK_DISABLED") != "1" and args:
                tok = read_token()
                if tok:
                    ob = outbox_dir()
                    ob.mkdir(parents=True, exist_ok=True)
                    pull_history(Api(os.environ.get("RAG_BASE_URL") or DEFAULT_BASE, tok, os.environ.get("RAG_SPACE_ID")), ob, args[0], [int(a) for a in args[1:] if a.isdigit()])
        except Exception as exc:
            try:
                log(outbox_dir(), "errors.log", {"kind": "history", "error": type(exc).__name__ if not isinstance(exc, Stop) else str(exc)})
            except Exception:
                pass
        sys.exit(0)
    if "--pull" in sys.argv[1:]:
        # 模型在改檔案前呼叫：沒有權杖就什麼都不做；不輸出任何東西
        try:
            if os.environ.get("RAG_HOOK_DISABLED") != "1":
                tok = read_token()
                if tok:
                    ob = outbox_dir()
                    ob.mkdir(parents=True, exist_ok=True)
                    pull(Api(os.environ.get("RAG_BASE_URL") or DEFAULT_BASE, tok, os.environ.get("RAG_SPACE_ID")), ob,
                         keys=[a for a in sys.argv[1:] if not a.startswith("--")], everything="--all" in sys.argv[1:])
        except Exception as exc:
            try:
                log(outbox_dir(), "errors.log", {"kind": "pull", "error": type(exc).__name__ if not isinstance(exc, Stop) else str(exc)})
            except Exception:
                pass
        sys.exit(0)
    try:
        sys.stdin.read()  # Stop 事件的 JSON（用不到；讀掉避免上游寫入時中斷）
    except Exception:
        pass
    try:
        run()
    except Exception:
        pass
    sys.exit(0)
