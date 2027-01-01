"""独立临时库验证跨会话接续、项目环境隔离和审批。"""
import contextlib
import datetime as dt
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import frontmatter

import apply_review as review
import harvest
import recall
from lib import config, lifecycle, projects, sessions


class Projects(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.notes = self.root / "notes"
        self.notes.mkdir()
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.cfg = dict(memory_dir=str(self.notes), memory_index_file="MEMORY.md",
                        curator=dict(volatile_stale_days=30),
                        harvest=dict(sources=dict(codex_sessions=dict(path=str(self.logs), enabled=True))))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: self.root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.input = dict(project="图书馆", environment="A", confirmed=True, progress="完成排期", next_step="预约测试")
        self.file = self.notes / projects.filename("图书馆", "A")
        self.now = int(time.time() * 1000) - 90000

    def add(self, name, text, offset):
        with (self.logs / ("rollout-"+name+".jsonl")).open("a", encoding="utf8") as out:
            row = dict(type="event_msg", timestamp=self.now + offset,
                       payload=dict(type="user_message", message=text))
            print(json.dumps(row), file=out)

    def pending(self, **updates):
        pid = projects.propose({**self.input, **updates})["id"]
        _, p = review.find_proposal(pid)
        self.assertEqual(p["status"], "pending")
        return p

    def approve(self, p):
        review.decide(p["id"], "approve", review.preview(p)["version"])

    def test_create_pending_reject_and_duplicate(self):
        p = self.pending()
        self.assertEqual(projects.list_profiles()["cards"], [])
        with self.assertRaises(ValueError):
            projects.brief("图书馆", "A")
        with self.assertRaises(ValueError):
            self.pending()
        review.decide(p["id"], "reject", review.preview(p)["version"])
        self.assertFalse(self.file.exists())
        self.approve(self.pending())
        self.assertTrue(self.file.exists())
        self.assertEqual(harvest.load_existing_memories(), [])
        self.assertEqual(projects.list_profiles()["cards"][0]["validity"]["state"], "fresh")

    def test_exact_scope_and_no_fallback(self):
        self.approve(self.pending(baseline="42 毫秒", settings="三轮", result="32 毫秒"))
        self.approve(self.pending(environment="B", progress="另一套进展"))
        self.approve(self.pending(project="其他", progress="另一个项目"))
        self.assertEqual(len(projects.list_profiles()["cards"]), 3)
        c = projects.brief("图书馆", "A")
        self.assertIn("32 毫秒", c["text"])
        self.assertNotIn("另一", c["text"])
        self.assertNotIn("32 毫秒", projects.brief("图书馆", "B")["text"])
        for env in ("", "a", "C", None):
            with self.assertRaises(ValueError):
                projects.brief("图书馆", env)

    def test_update_preserves_approved_state_until_commit(self):
        self.approve(self.pending())
        c = projects.brief("图书馆", "A")
        with self.assertRaises(ValueError):
            self.pending()
        with self.assertRaises(ValueError):
            self.pending(version=c["version"])
        p = self.pending(progress="验收通过", version=c["version"])
        old = projects.brief("图书馆", "A")
        self.assertTrue(old["pending"])
        self.assertNotIn("验收通过", old["text"])
        self.approve(p)
        self.assertIn("验收通过", projects.brief("图书馆", "A")["text"])
        self.assertEqual(lifecycle.note(self.file.name)["history"][0]["key"], c["version"])
        with self.assertRaises(ValueError):
            self.pending(progress="迟来的更新", version=c["version"])

    def test_manual_change_and_changed_scope_rejected(self):
        self.approve(self.pending())
        card = projects.brief("图书馆", "A")
        with self.assertRaises(ValueError):
            self.pending(environment="B", version=card["version"])
        p = self.pending(version=card["version"], progress="已验证")
        version = review.preview(p)["version"]
        self.file.write_bytes(self.file.read_bytes()+b"\n## Additional\ncustom")
        self.assertTrue(review.preview(p)["warning"])
        with self.assertRaises(ValueError):
            review.decide(p["id"], "approve", version)
        self.assertEqual(projects.list_profiles()["skipped"], 1)
        self.assertIn("custom", self.file.read_text("utf8"))

    def test_stale_future_and_archived(self):
        self.approve(self.pending())
        today = dt.date.today()
        for age in (30, 31, -1, None):
            post = frontmatter.load(self.file)
            post["last_verified"] = (today-dt.timedelta(days=age)).isoformat() if age is not None else ""
            self.file.write_text(frontmatter.dumps(post, sort_keys=False), encoding="utf8")
            if age == 30:
                self.assertEqual(projects.brief("图书馆", "A")["validity"]["state"], "soon")
            else:
                with self.assertRaises(ValueError):
                    projects.brief("图书馆", "A")
        post["status"] = "archived"
        post["last_verified"] = today.isoformat()
        self.file.write_text(frontmatter.dumps(post, sort_keys=False), encoding="utf8")
        with self.assertRaises(ValueError):
            projects.brief("图书馆", "A")
        card = projects.list_profiles()["cards"][0]
        self.assertEqual(card["validity"]["state"], "archived")
        self.approve(self.pending(version=card["version"]))
        self.assertEqual(projects.brief("图书馆", "A")["validity"]["state"], "fresh")

    def test_validation_and_recheck_before_approval(self):
        for update in ({"confirmed": False}, {"project": " "}, {"environment": "x\ny"},
                       {"next_step": ""}, {"progress": "ok\n## 未识别字段"},
                       {"baseline": "x"*2001}, {"result": ["无效"]}):
            with self.assertRaises(ValueError):
                self.pending(**update)
        p = self.pending()
        p["proposed_content"] = p["proposed_content"].replace("local_only: true", "local_only: false")
        self.assertTrue(review.preview(p)["warning"])

    def test_full_session_pages_and_selected_evidence_only(self):
        for i in range(26):
            self.add("one", f"验收预约系统 第{i:02d}批", i)
        self.add("one", "验收另一种需求", 31)
        self.add("one", "验收预约系统 密码略过", 32)
        self.add("two", "验收预约系统 其他会话", 1)
        spec = dict(q="预约系统 验收", source="codex_sessions")
        card = sessions.query(spec)["cards"][0]
        self.assertEqual(len(card["items"]), 3)
        items = []
        for page in range(1, 4):
            r = sessions.query(dict(spec, thread=card["thread"], page=page))
            self.assertEqual(r["total"], 26)
            items.extend(r["items"])
        self.assertEqual(len(set(item["ref"] for item in items)), 26)
        self.assertEqual(items[12]["text"], "验收预约系统 第13批")
        for key in ("bad", "0"*64):
            with self.assertRaises(ValueError):
                sessions.query(dict(spec, thread=key))
        p = self.pending(session_source=spec["source"], session_ref=items[12]["ref"])
        self.assertEqual(p["evidence"], [items[12]["text"]])
        self.approve(p)
        self.assertNotIn("第13批", self.file.read_text("utf8"))

    def test_cli_scope_does_not_use_general_search(self):
        self.approve(self.pending())
        out = io.StringIO()
        with (patch("sys.argv", ["recall.py", "--project", "图书馆", "--env", "A"]),
              contextlib.redirect_stdout(out), patch.object(recall.hybrid, "run") as rank):
            recall.main()
            rank.assert_not_called()
        self.assertIn("预约测试", out.getvalue())
        with (patch("sys.argv", ["recall.py", "--project", "图书馆"]),
              contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit)):
            recall.main()
