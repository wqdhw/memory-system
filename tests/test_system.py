"""全部写操作使用临时目录，外部模型、索引刷新均使用测试替身。"""
import contextlib
import io
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import frontmatter

import apply_review as review
import curator
import dashboard
import harvest
from lib import config, logminers, vault
from lib.check import measure


def note(name, body):
    return f"---\nname: {name}\nmetadata:\n  type: user\n  status: active\n---\n# {name}\n{body}"


class MemorySystem(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.mem = self.root / "notes"
        self.mem.mkdir()
        self.index = self.mem / "MEMORY.md"
        self.index.write_bytes(b"# Index\n")
        self.cfg = dict(memory_dir=str(self.mem), memory_index_file=self.index.name, basic_memory_project="demo",
                        curator=dict(embed_max_chars=500, volatile_stale_days=30),
                        harvest=dict(sources={"zcode_db": {"enabled": True}}, max_chars_per_msg=500,
                                     max_session_chars=80, max_total_chars=120, max_user_msgs_per_session=2))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: self.root / p))
        stack.enter_context(patch.object(dashboard, "db_counts", return_value={}))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def pending(self, name="example"):
        pid = dashboard.capture(dict(title=name, body="记忆正文", type="project"))["id"]
        _, p = review.find_proposal(pid)
        return pid, review.preview(p)["version"]

    def test_nested_snapshot(self):
        text = note("demo", "doc").replace("active", "volatile\n  last_verified: 2020-01-01")
        (self.mem / "example.md").write_text(text, encoding="utf-8")
        stats = dashboard.api_stats()
        self.assertEqual((stats["total"], stats["freshness"]["fresh"]), (1, 0))
        self.assertEqual(harvest.load_existing_memories()[0]["status"], "volatile")
        prop, = curator.check_volatile(curator.load_memories(), 30)
        post = frontmatter.loads(prop["proposed_content"])
        self.assertEqual(post["metadata"]["status"], "archived")
        self.assertEqual(len(curator.write_proposals("archive-proposals", [prop])), 1)
        self.assertFalse(curator.write_proposals("archive-proposals", [{**prop, "id": "tomorrow"}]))

    def test_add_update_and_dedup(self):
        old = self.mem / "old.md"
        old.write_text(note("old", "正文"), encoding="utf-8")
        add = dict(op="ADD", title="New", content_markdown=note("new", "新内容"))
        update = dict(op="UPDATE", target_file="old.md", content_markdown=note("old", "修改"))
        actions = [add, update, add, dict(op="NOOP")]
        written, skipped = harvest.write_action_proposals(actions, [])
        self.assertEqual((len(written), skipped), (2, 2))
        self.assertIn("ADD 2 / UPDATE 1 / NOOP 1", harvest.build_report([], actions, written, skipped, []))
        self.assertFalse(harvest.write_action_proposals(actions, [])[0])
        self.assertIn("正文", old.read_text("utf-8"))
        self.assertFalse((self.mem / "new.md").exists())
        pid = written[1][0]
        plan = review.preview(review.find_proposal(pid)[1])
        self.assertIn("+修改", plan["changes"][0]["diff"])
        review.decide(pid, "approve", plan["version"])
        self.assertIn("修改", old.read_text("utf-8"))
        self.assertIn("正文", (config.path("inbox/applied-backups") / pid / old.name).read_text("utf-8"))

    def test_cursors_limited_then_resume(self):
        rows = [dict(source="zcode_db", session="s", text="message", ts=i) for i in (1, 2, 2, 3, 4)]
        with patch.object(logminers, "iter_zcode_db", side_effect=lambda since: iter(rows)):
            self.assertEqual([r["ts"] for r in logminers.collect()], [1, 2, 2])
            self.assertEqual(logminers.collect.new_max, {"zcode_db": 2})
            logminers.save_cursors(logminers.collect.new_max.copy())
            self.assertEqual([r["ts"] for r in logminers.collect()], [3, 4])
            self.cfg["harvest"]["max_total_chars"] = 8
            self.assertEqual([r["ts"] for r in logminers.collect()], [3])
            self.assertEqual(logminers.collect.new_max, {"zcode_db": 3})

    def test_failed_extraction_does_not_advance(self):
        rows = [dict(source="zcode_db", session="s", text="message", ts=1600000000000)]
        with (patch.object(logminers, "collect", return_value=rows),
              patch.object(harvest, "distill", side_effect=ValueError("invalid JSON")),
              patch.object(logminers, "save_cursors") as save,
              patch("sys.argv", ["harvest.py"]), self.assertRaises(SystemExit) as ex):
            harvest.main()
        self.assertEqual(ex.exception.code, 1)
        save.assert_not_called()

    def test_session_splits_preserve_text(self):
        rows = [dict(source="zcode_db", session="s", text=str(i)*50, ts=i) for i in range(3)]
        parts = harvest.group_sessions(rows)
        self.assertEqual(len(parts), 3)
        self.assertTrue(parts[-1]["text"].endswith("2"*50))

    def test_new_then_replay(self):
        pid, version = self.pending()
        target = self.mem / "example.md"
        self.assertFalse(target.exists())
        review.decide(pid, "approve", version)
        self.assertTrue(target.exists())
        self.assertIn("(example.md)", self.index.read_text("utf-8"))
        self.assertEqual((config.path("inbox/applied-backups") / pid / self.index.name).read_bytes(), b"# Index\n")
        with self.assertRaises(ValueError):
            review.decide(pid, "approve", version)

    def test_reject(self):
        pid, version = self.pending()
        review.decide(pid, "reject", version, "无需记录")
        self.assertEqual(dashboard.inbox_summary()["rejected"], 1)
        self.assertEqual(review.find_proposal(pid)[1]["reject_reason"], "无需记录")
        self.assertEqual(list(self.mem.iterdir()), [self.index])

    def test_conflicts(self):
        pid, version = self.pending()
        self.index.write_text("changed", encoding="utf-8")
        with self.assertRaises(ValueError):
            review.decide(pid, "approve", version)
        self.assertFalse((self.mem / "example.md").exists())
        (self.mem / "example.md").write_text("unrelated", encoding="utf-8")
        with self.assertRaises(ValueError):
            review.decide(pid, "approve", version)
        self.assertEqual((self.mem / "example.md").read_text("utf-8"), "unrelated")

    def test_rollback(self):
        pid, version = self.pending()
        original = vault.atomic_write

        def fail_index(path, body):
            if path == self.index:
                raise OSError("simulated")
            original(path, body)

        with patch.object(vault, "atomic_write", side_effect=fail_index), self.assertRaises(OSError):
            review.decide(pid, "approve", version)
        self.assertFalse((self.mem / "example.md").exists())
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.decide(pid, "approve", version)

    def test_paths(self):
        for target in ("../other.md", "MEMORY.md", "file.txt", "data:stream.md", str(self.root/"a.md")):
            with self.assertRaises(ValueError):
                vault.note_path(target)
        with self.assertRaises(ValueError):
            harvest.write_action_proposals([dict(title="../other.md", op="ADD")], [])

    def test_merge_both_targets(self):
        for name in ("a", "b"):
            (self.mem / (name+".md")).write_text(note(name, name), encoding="utf-8")
        prop = dict(id="merge-ab", kind="merge", status="pending", target_files=["a.md", "b.md"],
                    proposed_content=note("b", "合并内容"), detail=dict(keep_file="b.md", stub_file="a.md",
                    stub_content=note("a", "[[b]]").replace("active", "archived")))
        vault.write_json(config.inbox_dir("merges") / "merge-ab.json", prop)
        plan = review.preview(prop)
        self.assertEqual([c["file"] for c in plan["changes"]], ["b.md", "a.md"])
        review.decide("merge-ab", "approve", plan["version"])
        self.assertIn("合并内容", (self.mem/"b.md").read_text("utf-8"))
        self.assertEqual(dashboard.api_stats()["statuses"]["archived"], 1)

    def test_search_and_links(self):
        for name, text in (("first", "本地记忆 [[second.md|第二条]]"), ("second", "本地记忆 资料备份")):
            (self.mem / (name+".md")).write_text(note(name, text), encoding="utf-8")
        self.assertEqual(dashboard.search("记忆 备份")[0]["file"], "second.md")
        self.assertEqual(dashboard.search("xyz-none"), [])
        self.assertIn(["second.md"], [r["targets"] for r in dashboard.load_memories()[0]])
        row = measure(dict(q="test", expect="second.md"), [{"file_path":f} for f in
                      ("MEMORY.md","first.md","first.md","first.md","second.md")])
        self.assertEqual(row["rank_in_real"], 2)

    def test_scheduler_log(self):
        (config.reports_dir() / "scheduler.log").write_bytes(
            "--- curator exit 0 at 2026/12/31 周四 15:54:20.57 --- ".encode("gbk"))
        self.assertEqual(dashboard.last_runs()["curator"]["at"], "2026-12-31 15:54:20")

    def test_http_boundary_and_review(self):
        with dashboard.ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler) as srv:
            worker = threading.Thread(target=srv.serve_forever, daemon=True)
            worker.start()
            try:
                def request(route, data=None, headers=None):
                    conn = HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                    conn.request("POST" if data is not None else "GET", "/api/"+route,
                                 json.dumps(data) if data is not None else None, headers or {})
                    res = conn.getresponse()
                    body = json.loads(res.read())
                    conn.close()
                    return res.status, body
                status, stats = request("stats")
                self.assertEqual(status, 200)
                self.assertEqual(request("stats", headers={"Host":"other.test"})[0], 403)
                self.assertEqual(request("stats", headers={"Origin":"https://other.test"})[0], 403)
                self.assertEqual(request("note?file=..%2Fsecret.md")[0],400)
                self.assertEqual(request("capture", {})[0],403)
                headers = {"Content-Type":"application/json", "X-Memory-Token":stats["token"]}
                _, record = request("capture", dict(title="Example",type="user",body="demo"), headers)
                _, plan = request("proposal?id="+record["id"])
                res, _ = request("decide", dict(id=record["id"], action="approve", version=plan["version"]), headers)
                self.assertEqual(res,200)
                self.assertEqual(request("stats")[1]["total"],1)
            finally:
                srv.shutdown()
                worker.join()
