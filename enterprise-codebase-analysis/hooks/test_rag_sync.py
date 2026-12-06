"""rag-sync.py 的單元測試：本機假伺服器，不需要真權杖也不連外。  python3 -m unittest hooks/test_rag_sync.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HOOK = Path(__file__).with_name("rag-sync.py")
TOKEN = "rag_pat_UNITTEST_0123456789"


class Mock(BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *a):
        pass

    def _send(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        st = Mock.state
        st["calls"].append((self.command, self.path))
        if self.headers.get("Authorization") != "Bearer " + st["token"]:
            return self._send(401, {"message": "no"})
        if st.get("force"):
            return self._send(st["force"], {"message": "forced"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        path = self.path.split("?")[0]
        q = self.path.split("?", 1)[1] if "?" in self.path else ""
        if self.command == "PUT" and path.endswith("/Note/by-source"):
            created = body["sourceKey"] not in st["notes"]
            st["notes"][body["sourceKey"]] = body
            return self._send(201 if created else 200, {"id": 7})
        if self.command == "PUT" and path.endswith("/Inbox/by-source"):
            if body.get("noteSourceKey") and body["noteSourceKey"] not in st["notes"]:
                return self._send(404, {"message": "note"})
            if st["reviewed"] == body["sourceRef"]:
                return self._send(409, {"message": "reviewed"})
            created = body["sourceRef"] not in st["qa"]
            st["qa"][body["sourceRef"]] = body
            return self._send(201 if created else 200, {"id": 9})
        if self.command == "DELETE" and path.endswith("/Inbox/by-source"):
            st["qa"].pop(q.split("=", 1)[1].replace("%3A", ":"), None)
            return self._send(204)
        if self.command == "DELETE" and path.endswith("/Note/by-source/pending"):
            st["pending_deleted"].append(q)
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
        Mock.state = {"token": TOKEN, "calls": [], "notes": {}, "qa": {}, "pending_deleted": [], "reviewed": None}
        self.tmp = tempfile.TemporaryDirectory()
        self.box = Path(self.tmp.name)
        for d in ("notes", "qa", "delete"):
            (self.box / d).mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, token=TOKEN, extra=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("RAG_")}
        env.update(RAG_OUTBOX=str(self.box), RAG_BASE_URL="http://127.0.0.1:%d" % self.server.server_port)
        if token:
            env["RAG_TOKEN"] = token
        env.update(extra or {})
        p = subprocess.run([sys.executable, str(HOOK)], input='{"hook_event_name":"Stop"}', capture_output=True, text=True, env=env, timeout=60)
        return p

    def logs(self, name):
        f = self.box / name
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def sent(self):
        return list((self.box / "sent").rglob("*.*")) if (self.box / "sent").exists() else []

    def test_no_token_is_silent_and_untouched(self):
        (self.box / "notes" / "a.md").write_text("# T\nbody", encoding="utf-8")
        p = self.run_hook(token=None, extra={"HOME": self.tmp.name})
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(Mock.state["calls"], [])
        self.assertTrue((self.box / "notes" / "a.md").exists())

    def test_empty_outbox_makes_no_calls(self):
        p = self.run_hook()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(Mock.state["calls"], [])

    def test_note_create_then_update_is_idempotent(self):
        f = self.box / "notes" / "a.md"
        f.write_text("---\nsourceKey: kb/a\ntitle: 標題\ntags: [後端, api]\nfolder: 後端/API\n---\n# 內文\nv1", encoding="utf-8")
        p = self.run_hook()
        self.assertEqual((p.stdout, p.stderr), ("", ""))
        self.assertEqual(Mock.state["notes"]["kb/a"]["tags"], ["後端", "api"])
        self.assertEqual(Mock.state["notes"]["kb/a"]["folderPath"], "後端/API")
        self.assertFalse(f.exists())
        self.assertIn('"op": "created"', self.logs("sent.log"))
        f.write_text("---\nsourceKey: kb/a\ntitle: 標題\n---\nv2", encoding="utf-8")
        self.run_hook()
        self.assertIn("v2", Mock.state["notes"]["kb/a"]["content"])
        self.assertEqual(len(Mock.state["notes"]), 1)
        self.assertIn('"op": "staged"', self.logs("sent.log"))

    def test_qa_with_note_link_update_and_reviewed(self):
        (self.box / "notes" / "a.md").write_text("---\nsourceKey: kb/a\ntitle: T\n---\nx", encoding="utf-8")
        (self.box / "qa" / "q.json").write_text(json.dumps([{"question": "Q?", "answer": "A", "sourceRef": "qa:1", "noteSourceKey": "kb/a"}]), encoding="utf-8")
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["noteSourceKey"], "kb/a")
        (self.box / "qa" / "q2.json").write_text(json.dumps({"question": "Q?", "answer": "A2", "sourceRef": "qa:1"}), encoding="utf-8")
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["answer"], "A2")
        Mock.state["reviewed"] = "qa:1"
        (self.box / "qa" / "q3.json").write_text(json.dumps({"question": "Q?", "answer": "A3", "sourceRef": "qa:1"}), encoding="utf-8")
        self.run_hook()
        self.assertEqual(Mock.state["qa"]["qa:1"]["answer"], "A2")  # 已審查：不改
        self.assertIn("skipped-reviewed", self.logs("sent.log"))
        self.assertFalse((self.box / "qa" / "q3.json").exists())  # 不重試

    def test_qa_without_ref_uses_content_hash_no_duplicates(self):
        body = json.dumps({"question": "同一題", "answer": "同答案"})
        for n in ("a", "b"):
            (self.box / "qa" / (n + ".json")).write_text(body, encoding="utf-8")
        self.run_hook()
        self.assertEqual(len(Mock.state["qa"]), 1)

    def test_qa_pointing_to_missing_note_is_kept_for_retry(self):
        (self.box / "qa" / "q.json").write_text(json.dumps({"question": "Q", "answer": "A", "sourceRef": "r", "noteSourceKey": "nope"}), encoding="utf-8")
        self.run_hook()
        self.assertTrue((self.box / "qa" / "q.json").exists())
        self.assertIn("404", self.logs("errors.log"))
        self.assertNotIn("r", Mock.state["qa"])

    def test_delete_ops(self):
        Mock.state["qa"]["qa:1"] = {}
        (self.box / "delete" / "d.json").write_text(json.dumps([{"qa": "qa:1"}, {"note": "kb/a"}]), encoding="utf-8")
        p = self.run_hook()
        self.assertEqual((p.stdout, p.stderr), ("", ""))
        self.assertNotIn("qa:1", Mock.state["qa"])
        self.assertEqual(len(Mock.state["pending_deleted"]), 1)
        self.assertFalse((self.box / "delete" / "d.json").exists())
        self.assertNotIn("DELETE /Note/kb", str(Mock.state["calls"]))  # 只撤回暫存，不刪筆記

    def test_secret_is_blocked_and_never_sent(self):
        (self.box / "notes" / "s.md").write_text("# T\npassword = hunter2hunter2", encoding="utf-8")
        (self.box / "qa" / "s.json").write_text(json.dumps({"question": "Q", "answer": "key AKIAABCDEFGHIJKLMNOP"}), encoding="utf-8")
        self.run_hook()
        self.assertEqual(Mock.state["notes"], {})
        self.assertEqual(Mock.state["qa"], {})
        self.assertTrue(list((self.box / "blocked").rglob("s.md")))
        self.assertNotIn("hunter2", self.logs("errors.log"))
        self.assertNotIn("AKIA", self.logs("errors.log"))

    def test_auth_failure_keeps_files_stops_and_never_leaks_token(self):
        (self.box / "notes" / "a.md").write_text("# T\nx", encoding="utf-8")
        (self.box / "notes" / "b.md").write_text("# T2\ny", encoding="utf-8")
        p = self.run_hook(token="rag_pat_WRONG_TOKEN_VALUE")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertTrue((self.box / "notes" / "a.md").exists() and (self.box / "notes" / "b.md").exists())
        self.assertEqual(len(Mock.state["calls"]), 1)  # 第一個 401 就停
        self.assertNotIn("WRONG_TOKEN", self.logs("errors.log"))

    def test_server_down_does_not_fail_or_print(self):
        (self.box / "notes" / "a.md").write_text("# T\nx", encoding="utf-8")
        p = self.run_hook(extra={"RAG_BASE_URL": "http://127.0.0.1:1"})
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertTrue((self.box / "notes" / "a.md").exists())

    def test_kill_switch_and_enabled_probe(self):
        (self.box / "notes" / "a.md").write_text("# T\nx", encoding="utf-8")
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
