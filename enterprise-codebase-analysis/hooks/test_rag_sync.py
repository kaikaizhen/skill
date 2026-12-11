"""rag-sync.py 的單元測試：本機假伺服器（版本規則與 RAG 伺服器一致），不需要真權杖也不連外。
   python3 -m unittest hooks/test_rag_sync.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOOK = Path(__file__).with_name("rag-sync.py")
TOKEN = "rag_pat_UNITTEST_0123456789"


def new_state():
    return {"token": TOKEN, "calls": [], "notes": {}, "qa": {}, "next": 1, "force": None}


class Mock(BaseHTTPRequestHandler):
    state = new_state()

    def log_message(self, *a):
        pass

    def _send(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    @staticmethod
    def note_vm(n):
        return {k: n[k] for k in ("id", "sourceKey", "title", "content", "revision", "version", "pending")} | {"hasPending": n["pending"] is not None, "updateAt": "t"}

    def _handle(self):
        st = Mock.state
        u = urlparse(self.path)
        path, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        st["calls"].append((self.command, path))
        if self.headers.get("Authorization") != "Bearer " + st["token"]:
            return self._send(401, {"message": "no"})
        if st["force"]:
            return self._send(st["force"], {"message": "forced"})
        if st.get("quota") is not None:
            if st["quota"] <= 0:
                return self._send(429, {"message": "busy"})
            st["quota"] -= 1
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        notes, qa = st["notes"], st["qa"]

        if self.command == "GET" and path.endswith("/Note"):
            return self._send(200, [self.note_vm(x) for x in notes.values()])
        if self.command == "GET" and path.endswith("/Note/by-source"):
            return self._send(200, self.note_vm(notes[q["key"]])) if q["key"] in notes else self._send(404, {"message": "none"})
        if self.command == "GET" and "/revisions" in path:
            nid = int(path.split("/Note/")[1].split("/")[0])
            note = next((x for x in notes.values() if x["id"] == nid), None)
            if note is None:
                return self._send(404, {})
            revs = note.get("revisions", [])
            if path.endswith("/revisions"):
                return self._send(200, [{k: r[k] for k in ("revision", "title", "source", "kind", "createAt", "contentLength", "isCurrent")} for r in sorted(revs, key=lambda r: -r["revision"])])
            one = next((r for r in revs if r["revision"] == int(path.rsplit("/", 1)[1])), None)
            return self._send(200, one) if one else self._send(404, {})
        if self.command == "PUT" and path.endswith("/Note/by-source"):
            cur, base = notes.get(body["sourceKey"]), body.get("baseRevision")
            if cur is None:
                if base is not None:
                    return self._send(409, {"message": "已被刪除"})
                st["next"] += 1
                # 沒有這篇：先建立成「尚未有正式版」的暫存筆記（revision 0），使用者套用後才是第 1 版
                notes[body["sourceKey"]] = dict(id=st["next"], sourceKey=body["sourceKey"], title=body["title"], content="", revision=0, version="v1",
                                                pending={"title": body["title"], "content": body["content"], "source": "unit", "baseRevision": 0, "sequence": 1})
                return self._send(201, self.note_vm(notes[body["sourceKey"]]))
            if base is None:
                return self._send(400, {"message": "更新既有筆記必須帶 baseRevision"})
            if base != cur["revision"]:
                return self._send(409, {"message": "網站上的正式版已經更新"})
            if cur["pending"] and cur["pending"]["source"] == "web":  # 只有使用者在網站編輯過的才擋，不綁權杖名稱
                return self._send(409, {"message": "暫存版本已被使用者修改過"})
            cur["pending"] = {"title": body["title"], "content": body["content"], "source": "unit", "baseRevision": base, "sequence": (cur["pending"] or {"sequence": 0})["sequence"] + 1}
            return self._send(200, self.note_vm(cur))
        if self.command == "DELETE" and path.endswith("/Note/by-source/pending"):
            st.setdefault("pending_deleted", []).append(q["key"])
            return self._send(204)

        if self.command == "GET" and path.endswith("/Inbox/mine"):
            return self._send(200, [d for d in qa.values() if d["status"] == "Pending"])
        if self.command == "GET" and path.endswith("/Inbox/by-source"):
            return self._send(200, qa[q["ref"]]) if q["ref"] in qa else self._send(404, {"message": "none"})
        if self.command == "PUT" and path.endswith("/Inbox/by-source"):
            ref, cur, base = body["sourceRef"], qa.get(body["sourceRef"]), body.get("baseVersion")
            if body.get("noteSourceKey") and body["noteSourceKey"] not in notes:
                return self._send(404, {"message": "note"})
            if cur is None:
                if base is not None:
                    return self._send(409, {"message": "已被刪除"})
                st["next"] += 1
                qa[ref] = dict(id=st["next"], sourceRef=ref, question=body["question"], answer=body["answer"], version="d1", status="Pending", noteID=None)
                return self._send(201, qa[ref])
            if cur["status"] != "Pending":
                return self._send(409, {"message": "已經被審查過了"})
            if base is None:
                return self._send(400, {"message": "必須帶 baseVersion"})
            if base != cur["version"]:
                return self._send(409, {"message": "網站上已被修改"})
            cur.update(question=body["question"], answer=body["answer"], version=cur["version"] + "+")
            return self._send(200, cur)
        if self.command == "DELETE" and path.endswith("/Inbox/by-source"):
            cur = qa.get(q["ref"])
            if cur is None:
                return self._send(204)
            if cur["status"] != "Pending" or (q.get("version") and q["version"] != cur["version"]):
                return self._send(409, {"message": "不能撤回"})
            del qa[q["ref"]]
            return self._send(204)
        self._send(404, {})

    do_PUT = do_DELETE = do_POST = do_GET = _handle


class HookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Mock.state = new_state()
        self.tmp = tempfile.TemporaryDirectory()
        self.box = Path(self.tmp.name)
        for d in ("notes", "qa", "delete"):
            (self.box / d).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, token=TOKEN, extra=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("RAG_")}
        env.update(RAG_OUTBOX=str(self.box), RAG_BASE_URL="http://127.0.0.1:%d" % self.server.server_port)
        if token:
            env["RAG_TOKEN"] = token
        env.update(extra or {})
        return env

    def run_hook(self, token=TOKEN, extra=None, args=()):
        return subprocess.run([sys.executable, str(HOOK), *args], input='{"hook_event_name":"Stop"}', capture_output=True, text=True, env=self.env(token, extra), timeout=60)

    def logs(self, name):
        f = self.box / name
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def files(self, bucket):
        return sorted(p.name for p in (self.box / bucket).rglob("*.*")) if (self.box / bucket).exists() else []

    def note_file(self, name, key, body, base=None, title="T"):
        extra = "baseRevision: %d\n" % base if base is not None else ""
        (self.box / "notes" / name).write_text("---\nsourceKey: %s\ntitle: %s\n%s---\n%s" % (key, title, extra, body), encoding="utf-8")

    def qa_file(self, name, item):
        (self.box / "qa" / name).write_text(json.dumps(item), encoding="utf-8")

    def apply_note(self, key):
        """模擬使用者在網站套用暫存：成為正式版 +1"""
        n = Mock.state["notes"][key]
        n.update(content=n["pending"]["content"], revision=n["revision"] + 1, version=n["version"] + "+", pending=None)

    def state(self, rel):
        return json.loads((self.box / "state" / rel).read_text(encoding="utf-8"))

    def state_note(self, key):
        return next(json.loads(p.read_text(encoding="utf-8")) for p in (self.box / "state" / "notes").glob("*.json") if json.loads(p.read_text(encoding="utf-8"))["sourceKey"] == key)

    # ---- 沒有權杖／沒有檔案：什麼都不做 ----

    def test_no_token_is_silent_and_untouched(self):
        self.note_file("a.md", "kb/a", "x")
        p = self.run_hook(token=None, extra={"HOME": self.tmp.name})
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(Mock.state["calls"], [])
        self.assertTrue((self.box / "notes" / "a.md").exists())

    def test_empty_outbox_makes_no_calls(self):
        p = self.run_hook()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(Mock.state["calls"], [])

    # ---- 筆記：新增、更新（帶基準）、衝突 ----

    def test_note_create_then_update_with_base_and_state_refresh(self):
        self.note_file("a.md", "kb/a", "v1")
        p = self.run_hook()
        self.assertEqual((p.stdout, p.stderr), ("", ""))
        self.assertIn('"op": "staged-new"', self.logs("sent.log"))
        self.assertEqual(Mock.state["notes"]["kb/a"]["revision"], 0)  # 沒有直接建立正式版：先進暫存
        self.assertEqual(Mock.state["notes"]["kb/a"]["content"], "")
        self.assertEqual(self.state("notes-index.json")["notes"][0]["revision"], 0)  # 推送後自動刷新

        self.note_file("a2.md", "kb/a", "v2", base=0)
        self.run_hook()
        self.assertEqual(Mock.state["notes"]["kb/a"]["pending"]["content"].strip(), "v2")
        self.assertEqual(self.files("conflict"), [])
        self.assertEqual(self.state_note("kb/a")["pending"]["content"].strip(), "v2")  # 有暫存版本的筆記，全文已取回

    def test_stale_base_after_manual_update_is_parked_not_overwritten(self):
        self.note_file("a.md", "kb/a", "v1")
        self.run_hook()
        self.apply_note("kb/a")  # 使用者套用 → 正式版 1
        # 使用者在網站上儲存：正式版 2、內容被人工改過
        n = Mock.state["notes"]["kb/a"]
        n.update(revision=2, content="使用者人工修改", version="v2")
        self.note_file("b.md", "kb/a", "我的舊基準版本", base=1)
        p = self.run_hook()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertIsNone(n["pending"])  # 沒寫入
        self.assertEqual(n["content"], "使用者人工修改")
        self.assertFalse((self.box / "notes" / "b.md").exists())
        self.assertEqual(self.files("conflict").__len__(), 2)  # 檔案 + reason
        reason = json.loads(next((self.box / "conflict").rglob("*.reason.json")).read_text(encoding="utf-8"))
        self.assertEqual((reason["kind"], reason["status"], reason["key"]), ("note", 409, "kb/a"))
        self.assertIn("conflict", self.logs("errors.log"))
        self.assertEqual(self.state_note("kb/a")["revision"], 2)  # 本機快取已更新成最新，模型下一輪能重新合併
        self.assertEqual(self.state_note("kb/a")["content"], "使用者人工修改")

    def test_missing_base_for_existing_note_is_parked(self):
        self.note_file("a.md", "kb/a", "v1")
        self.run_hook()
        self.note_file("b.md", "kb/a", "沒帶基準")
        self.run_hook()
        self.assertEqual(Mock.state["notes"]["kb/a"]["pending"]["content"].strip(), "v1")  # 沒被改動
        self.assertTrue(any(f.endswith(".reason.json") for f in self.files("conflict")))

    def test_user_edited_pending_is_not_overwritten(self):
        self.note_file("a.md", "kb/a", "v1")
        self.run_hook()
        Mock.state["notes"]["kb/a"]["pending"] = {"title": "T", "content": "使用者改的暫存", "source": "web", "baseRevision": 0, "sequence": 5}
        self.note_file("b.md", "kb/a", "hook 想蓋", base=0)
        self.run_hook()
        self.assertEqual(Mock.state["notes"]["kb/a"]["pending"]["content"], "使用者改的暫存")
        self.assertTrue(any(f.endswith(".reason.json") for f in self.files("conflict")))
        self.assertEqual(self.state_note("kb/a")["pending"]["source"], "web")

    def test_note_deleted_on_website_is_not_recreated(self):
        self.note_file("a.md", "kb/a", "想重建", base=1)
        self.run_hook()
        self.assertEqual(Mock.state["notes"], {})
        self.assertTrue(any(f.endswith(".reason.json") for f in self.files("conflict")))

    # ---- 暫存問題：新增、更新、衝突、已審查、撤回 ----

    def test_qa_with_note_link_update_and_reviewed(self):
        self.note_file("a.md", "kb/a", "x")
        self.qa_file("q.json", [{"question": "Q?", "answer": "A", "sourceRef": "qa:1", "noteSourceKey": "kb/a"}])
        self.run_hook()
        self.assertEqual(self.state("qa-pending.json")["items"][0]["version"], "d1")
        self.qa_file("q2.json", {"question": "Q?", "answer": "A2", "sourceRef": "qa:1", "baseVersion": "d1"})
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["answer"], "A2")
        Mock.state["qa"]["qa:1"]["status"] = "Accepted"
        self.qa_file("q3.json", {"question": "Q?", "answer": "A3", "sourceRef": "qa:1", "baseVersion": "d1+"})
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["answer"], "A2")  # 已審查：不改
        self.assertIn("skipped-reviewed", self.logs("sent.log"))
        self.assertEqual(self.files("conflict"), [])  # 已審查不算衝突
        self.assertFalse((self.box / "qa" / "q3.json").exists())

    def test_qa_stale_base_after_manual_edit_is_parked(self):
        self.qa_file("q.json", {"question": "Q?", "answer": "A", "sourceRef": "qa:1"})
        self.run_hook()
        Mock.state["qa"]["qa:1"].update(answer="使用者改過", version="d9")
        self.qa_file("q2.json", {"question": "Q?", "answer": "hook 想蓋", "sourceRef": "qa:1", "baseVersion": "d1"})
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["answer"], "使用者改過")
        parked = next(p for p in (self.box / "conflict").rglob("*.json") if not p.name.endswith(".reason.json"))
        self.assertEqual(json.loads(parked.read_text(encoding="utf-8"))["answer"], "hook 想蓋")  # 內容保留，供模型合併
        self.assertEqual(self.state("qa-pending.json")["items"][0]["version"], "d9")  # 快取已是最新

    def test_qa_without_ref_uses_content_hash_no_duplicates(self):
        body = {"question": "同一題", "answer": "同答案"}
        self.qa_file("a.json", body)
        self.run_hook()
        self.qa_file("b.json", body)  # 已存在、沒帶 baseVersion → 伺服器要求基準；內容雜湊相同 → 同一題
        self.run_hook()
        self.assertEqual(len(Mock.state["qa"]), 1)

    def test_qa_pointing_to_missing_note_is_kept_for_retry(self):
        self.qa_file("q.json", {"question": "Q", "answer": "A", "sourceRef": "r", "noteSourceKey": "nope"})
        self.run_hook()
        self.assertTrue((self.box / "qa" / "q.json").exists())
        self.assertIn("404", self.logs("errors.log"))
        self.assertNotIn("r", Mock.state["qa"])

    def test_delete_ops_and_version_guard(self):
        Mock.state["qa"]["qa:1"] = {"id": 2, "sourceRef": "qa:1", "question": "q", "answer": "a", "version": "d1", "status": "Pending", "noteID": None}
        Mock.state["qa"]["qa:2"] = {"id": 3, "sourceRef": "qa:2", "question": "q", "answer": "a", "version": "d7", "status": "Pending", "noteID": None}
        (self.box / "delete" / "d.json").write_text(json.dumps([{"qa": "qa:1", "version": "d1"}, {"qa": "qa:2", "version": "d1"}, {"note": "kb/a"}]), encoding="utf-8")
        p = self.run_hook()
        self.assertEqual((p.stdout, p.stderr), ("", ""))
        self.assertNotIn("qa:1", Mock.state["qa"])  # version 對 → 撤回
        self.assertIn("qa:2", Mock.state["qa"])  # 使用者改過（version 不同）→ 不撤回
        self.assertTrue(any(f.endswith(".reason.json") for f in self.files("conflict")))
        self.assertEqual(Mock.state["pending_deleted"], ["kb/a"])
        self.assertNotIn(("DELETE", "/Note/kb"), Mock.state["calls"])

    # ---- 讀取最新狀態 ----

    def test_pull_writes_latest_state_and_is_silent(self):
        Mock.state["notes"]["kb/a"] = dict(id=2, sourceKey="kb/a", title="T", content="正式", revision=3, version="v3", pending={"title": "T", "content": "暫存", "source": "unit", "baseRevision": 3, "sequence": 2})
        Mock.state["notes"]["kb/b"] = dict(id=3, sourceKey="kb/b", title="B", content="沒暫存", revision=1, version="v1", pending=None)
        Mock.state["qa"]["qa:1"] = {"id": 9, "sourceRef": "qa:1", "question": "q", "answer": "a", "version": "d4", "status": "Pending", "noteID": None}
        p = self.run_hook(args=["--pull"])
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        index = {n["sourceKey"]: n for n in self.state("notes-index.json")["notes"]}
        self.assertEqual((index["kb/a"]["revision"], index["kb/a"]["hasPending"], index["kb/b"]["hasPending"]), (3, True, False))
        self.assertEqual(self.state_note("kb/a")["pending"]["content"], "暫存")
        self.assertEqual(len(list((self.box / "state" / "notes").glob("*.json"))), 1)  # 只有有暫存的才取全文
        p = self.run_hook(args=["--pull", "kb/b"])  # 指定的也取
        self.assertEqual(len(list((self.box / "state" / "notes").glob("*.json"))), 2)
        self.assertEqual(self.state("qa-pending.json")["items"][0]["version"], "d4")
        # 網站上刪掉後，下次取回就移除本機快取
        del Mock.state["notes"]["kb/b"]
        self.run_hook(args=["--pull"])
        self.assertEqual(len(list((self.box / "state" / "notes").glob("*.json"))), 1)

    def test_pull_all_rebuilds_everything_from_an_empty_machine_with_any_valid_token(self):
        # 新電腦：本機什麼都沒有，權杖名稱也不同。--all 把所有有 sourceKey 的筆記取全文；別的名稱寫的暫存與題目一樣讀得到、也能接著更新
        for i, pending in enumerate((None, {"title": "T", "content": "別的權杖寫的暫存", "source": "old-name", "baseRevision": 1, "sequence": 1})):
            Mock.state["notes"]["k%d" % i] = dict(id=i + 2, sourceKey="k%d" % i, title="T", content="正式", revision=1, version="v1", pending=pending)
        Mock.state["qa"]["r"] = {"id": 9, "sourceRef": "r", "source": "old-name", "question": "q", "answer": "a", "version": "d1", "status": "Pending", "noteID": None}
        self.run_hook(args=["--pull"])
        self.assertEqual(len(list((self.box / "state" / "notes").glob("*.json"))), 1)  # 預設只取有暫存的
        __import__("shutil").rmtree(self.box / "state")
        p = self.run_hook(args=["--pull", "--all"])
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(len(list((self.box / "state" / "notes").glob("*.json"))), 2)  # 全部重建
        self.assertEqual(self.state("qa-pending.json")["items"][0]["sourceRef"], "r")
        self.assertFalse((self.box / "state" / "warnings.json").exists())  # 不因為權杖名稱不同而警告
        self.assertNotIn("warning", self.logs("errors.log"))
        # 用新電腦的權杖接著更新別的名稱留下的暫存與題目
        self.note_file("n.md", "k1", "接著改", base=1)
        self.qa_file("q.json", {"question": "q", "answer": "新答案", "sourceRef": "r", "baseVersion": "d1"})
        self.run_hook()
        self.assertEqual(Mock.state["notes"]["k1"]["pending"]["content"].strip(), "接著改")
        self.assertEqual(Mock.state["qa"]["r"]["answer"], "新答案")
        self.assertEqual(self.files("conflict"), [])

    def test_history_writes_the_version_list_and_requested_old_versions(self):
        revs = [dict(revision=n, title="T", source="web", kind="edit", createAt="t", contentLength=3, isCurrent=n == 3, content="內容 v%d" % n) for n in (1, 2, 3)]
        Mock.state["notes"]["kb/h"] = dict(id=7, sourceKey="kb/h", title="T", content="內容 v3", revision=3, version="v3", pending=None, revisions=revs)
        p = self.run_hook(args=["--history", "kb/h", "1"])
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        files = {f.name for f in (self.box / "state" / "history").glob("*.json")}
        self.assertEqual(len(files), 2)
        listing = next(json.loads(f.read_text(encoding="utf-8")) for f in (self.box / "state" / "history").glob("*.json") if "-v" not in f.name)
        self.assertEqual([r["revision"] for r in listing["revisions"]], [3, 2, 1])
        self.assertEqual(listing["currentRevision"], 3)
        old = next(json.loads(f.read_text(encoding="utf-8")) for f in (self.box / "state" / "history").glob("*-v1.json"))
        self.assertEqual(old["content"], "內容 v1")
        # 沒有權杖 / 沒有這篇：什麼都不做
        before = len(Mock.state["calls"])
        self.run_hook(token=None, extra={"HOME": self.tmp.name}, args=["--history", "kb/h"])
        self.assertEqual(len(Mock.state["calls"]), before)
        self.assertEqual(self.run_hook(args=["--history", "kb/none"]).stdout, "")

    def test_pull_without_token_does_nothing(self):
        p = self.run_hook(token=None, extra={"HOME": self.tmp.name}, args=["--pull"])
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(Mock.state["calls"], [])
        self.assertFalse((self.box / "state").exists())

    # ---- 機密、錯誤、開關 ----

    def test_secret_is_blocked_and_never_sent(self):
        (self.box / "notes" / "s.md").write_text("# T\npassword = hunter2hunter2", encoding="utf-8")
        self.qa_file("s.json", {"question": "Q", "answer": "key AKIAABCDEFGHIJKLMNOP"})
        self.run_hook()
        self.assertEqual(Mock.state["notes"], {})
        self.assertEqual(Mock.state["qa"], {})
        self.assertTrue(list((self.box / "blocked").rglob("s.md")))
        self.assertNotIn("hunter2", self.logs("errors.log"))
        self.assertNotIn("AKIA", self.logs("errors.log"))

    def test_auth_failure_keeps_files_stops_and_never_leaks_token(self):
        self.note_file("a.md", "kb/a", "x")
        self.note_file("b.md", "kb/b", "y")
        p = self.run_hook(token="rag_pat_WRONG_TOKEN_VALUE")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertTrue((self.box / "notes" / "a.md").exists() and (self.box / "notes" / "b.md").exists())
        self.assertEqual(len(Mock.state["calls"]), 1)
        self.assertNotIn("WRONG_TOKEN", self.logs("errors.log"))

    def test_rate_limit_keeps_only_unsent_items_so_later_runs_progress(self):
        self.qa_file("many.json", [{"sourceRef": "r%d" % i, "question": "q%d" % i, "answer": "a"} for i in range(5)])
        left = lambda: [i["sourceRef"] for i in json.loads((self.box / "qa" / "many.json").read_text(encoding="utf-8"))]
        Mock.state["quota"] = 2
        self.run_hook()
        self.assertEqual(left(), ["r2", "r3", "r4"])
        Mock.state["quota"] = 2
        self.run_hook()
        self.assertEqual(left(), ["r4"])
        Mock.state["quota"] = None
        self.run_hook()
        self.assertEqual(len(Mock.state["qa"]), 5)
        self.assertEqual(len([c for c in Mock.state["calls"] if c[0] == "PUT"]), 7)  # 5 題 + 2 次 429
        self.assertFalse((self.box / "qa" / "many.json").exists())

    def test_rate_limit_on_delete_keeps_only_unsent_items(self):
        (self.box / "delete" / "d.json").write_text(json.dumps([{"qa": "a"}, {"qa": "b"}, {"qa": "c"}]), encoding="utf-8")
        Mock.state["quota"] = 1
        self.run_hook()
        self.assertEqual(json.loads((self.box / "delete" / "d.json").read_text(encoding="utf-8")), [{"qa": "b"}, {"qa": "c"}])

    def test_server_down_does_not_fail_or_print(self):
        self.note_file("a.md", "kb/a", "x")
        p = self.run_hook(extra={"RAG_BASE_URL": "http://127.0.0.1:1"})
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertTrue((self.box / "notes" / "a.md").exists())

    def test_kill_switch_and_enabled_probe(self):
        self.note_file("a.md", "kb/a", "x")
        self.run_hook(extra={"RAG_HOOK_DISABLED": "1"})
        self.assertEqual(Mock.state["calls"], [])
        env = dict(os.environ, RAG_TOKEN=TOKEN)
        p = subprocess.run([sys.executable, str(HOOK), "--enabled"], capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        env = {k: v for k, v in os.environ.items() if k != "RAG_TOKEN"}
        env["HOME"] = self.tmp.name
        p = subprocess.run([sys.executable, str(HOOK), "--enabled"], capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, p.stdout), (1, ""))


if __name__ == "__main__":
    unittest.main()
