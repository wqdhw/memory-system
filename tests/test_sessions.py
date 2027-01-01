"""只使用临时合成日志，不读取本机真实会话。"""
import contextlib
import io
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import frontmatter

import apply_review as review
import curator
import dashboard
import harvest
import recall
from lib import config, sessions, vault, logminers


class WorkSessions(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.log = self.root / "rollout-demo.jsonl"
        self.notes = self.root / "notes"
        self.notes.mkdir()
        self.now = int(time.time()*1000) - 10000
        self.sources = {"codex_sessions": dict(enabled=True, path=str(self.root))}
        self.cfg = dict(memory_dir=str(self.notes), memory_index_file="MEMORY.md",
                        curator=dict(embed_max_chars=100, volatile_stale_days=30),
                        harvest=dict(sources=self.sources, max_chars_per_msg=500))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: self.root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.chat = stack.enter_context(patch.object(harvest.llm, "chat_json",
                                                    side_effect=AssertionError("不可调用外部模型")))
        self.addCleanup(self.chat.assert_not_called)

    def write(self, text, offset=0, role="user", path=None):
        self.add("response_item", dict(type="message", role=role, content=[
            {"type": "input_text", "text": text}, {"type": "input_image", "text": "不读取附件"}]),
            offset, path)

    def add(self, kind, payload, offset=0, path=None):
        obj = dict(type=kind, payload=payload, timestamp=self.now+offset)
        with (path or self.log).open("a", encoding="utf8") as fp:
            fp.write(json.dumps(obj, ensure_ascii=False)+"\n")

    def test_codex_dialects_and_exclusions(self):
        self.write("采集试验部署日志")
        self.add("event_msg", dict(type="user_message", message="采集试验部署日志"), 80)
        self.add("event_msg", dict(type="UserMessage", content=[dict(text="请验证集群节点")]), 90)
        self.write("只需要蓝色标记", 100)
        self.write("模拟助手消息", role="assistant")
        self.write("模拟系统消息", role="developer")
        self.write("<environment_context>忽略这些内容")
        self.write("# AGENTS.md instructions for demo")
        self.write("已超过有效期的信息", -31*86400000)
        self.write("未来时间的信息", 86400000)
        with self.log.open("a", encoding="utf8") as fp:
            fp.write("{truncated")
        result = sessions.query({})
        self.assertEqual(result["total"], 1)
        card = result["cards"][0]
        self.assertEqual(card["count"], 3)
        self.assertEqual([m["text"] for m in card["items"]],
                         ["只需要蓝色标记", "请验证集群节点", "采集试验部署日志"])
        self.assertNotIn(self.log.stem, str(result))
        self.assertFalse((self.root / "state").exists())

    def test_query_topic_order_and_group(self):
        self.write("优先部署 Test-A")
        self.write("优先部署 Test-A", 200)
        self.write("优先部署 Test-B", 100, path=self.root / "rollout-other.jsonl")
        self.write("这次只做测试", 300)
        self.assertEqual(sessions.query({})["cards"][0]["count"], 2)
        self.assertEqual(sessions.query({"q": "TEST-A 测试"})["total"], 0)
        r = sessions.query(dict(q="Test-A 优先", source="codex_sessions", topic="部署环境"))
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["cards"][0]["items"][0]["ts"], self.now+200)
        self.assertEqual(sessions.query({"q": "Test-B", "topic": "实验验证"})["total"], 0)

    def test_missing_source_and_invalid_filters(self):
        self.write("请记录今天的试验")
        self.sources["opencode_db"] = dict(enabled=True, path=str(self.root / "missing"))
        r = sessions.query({})
        self.assertEqual(r["total"], 1)
        self.assertTrue(r["sources"][2]["issue"])
        self.assertFalse((self.root / "missing").exists())
        for data in (dict(q="x"*121), dict(source="../"), dict(page=0), dict(topic=[])):
            with self.assertRaises(ValueError):
                sessions.query(data)

    def test_sqlite_sources_and_shared_external_ids(self):
        db = self.root / "test #1.sqlite"
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.executescript("""
                CREATE TABLE session(id, title);
                CREATE TABLE message(id, data);
                CREATE TABLE part(id, message_id, session_id, time_created, data);
                CREATE TABLE input_history(id, session_id, time_created, text);
                INSERT INTO session VALUES(1,'不要返回标题');
                INSERT INTO message VALUES(1,'{"role":"user"}'), (2,'{"role":"assistant"}');
            """)
            con.execute("INSERT INTO input_history VALUES(1,1,?,?)", (self.now, "整理会议记录"))
            for i in (1, 2):
                data = json.dumps(dict(type="text", text="整理会议记录" if i == 1 else "助手的内容"))
                con.execute("INSERT INTO part VALUES(?,?,1,?,?)", (i, i, self.now, data))
            con.commit()
        raw = db.read_bytes()
        for key in ("zcode_db", "opencode_db"):
            self.sources[key] = dict(enabled=True, path=str(db))
        result = sessions.query({})
        self.assertEqual(result["total"], 2)
        self.assertNotIn("不要返回标题", str(result))
        self.assertNotIn("助手的内容", str(result))
        self.assertEqual(db.read_bytes(), raw)

    def test_secret_and_noise_filter(self):
        for text in ("继续", "好的，继续", "可以继续优化", "这段是密码提示", "token = fake",
                     "Bearer fake-value", "x"*2001, "请给 demo@example.org 发邮件"):
            self.assertFalse(sessions.excerpt(text))
        text = sessions.excerpt(r"部署 192.0.2.1:8080 到 C:\Demo\app 后访问 https://example.org")
        self.assertEqual(text.count("〔地址已隐藏〕"), 3)
        self.assertNotIn("Demo", text)

    def test_local_does_not_advance_harvest(self):
        self.write("核实本周项目状态")
        for flag in (None, True):
            if flag is not None:
                self.sources["codex_sessions"]["local_only"] = flag
            with patch.object(logminers, "iter_codex_sessions") as reader:
                self.assertEqual(logminers.collect(apply_caps=False), [])
                self.assertEqual(logminers.collect.new_max, {})
                reader.assert_not_called()
        self.assertEqual(sessions.query({})["total"], 1)

    def test_recheck_source_before_capture(self):
        self.write("采集原始的实验基线")
        entry = sessions.query({})["cards"][0]["items"][0]
        data = dict(type="project", title="测试记录", body="已核实", session_source="codex_sessions",
                    session_ref=entry["ref"])
        self.sources["codex_sessions"]["enabled"] = False
        with self.assertRaises(ValueError):
            dashboard.capture(data)
        self.sources["codex_sessions"]["enabled"] = True
        self.log.write_text("", encoding="utf8")
        self.write("原始的记录已经改变")
        with self.assertRaises(ValueError):
            dashboard.capture(data)
        self.assertFalse((self.root / "inbox").exists())

    def test_manual_capture_local_after_approval(self):
        self.write("实验部署需要先验证")
        entry = sessions.query({})["cards"][0]["items"][0]
        data = dict(type="project", title="手动核实", body="先测试后发布", session_source="codex_sessions",
                    session_ref=entry["ref"], evidence=["客户端伪造的证据"])
        pid = dashboard.capture(data)["id"]
        _, prop = review.find_proposal(pid)
        self.assertEqual(prop["evidence"], ["实验部署需要先验证"])
        self.assertEqual(prop["status"], "pending")
        note = self.notes / "手动核实.md"
        self.assertFalse(note.exists())
        review.decide(pid, "approve", review.preview(prop)["version"])
        self.assertTrue(vault.metadata(frontmatter.load(note))["local_only"])
        self.assertNotIn("实验部署需要先验证", note.read_text("utf8"))
        other = self.notes / "公开.md"
        other.write_text("# 普通笔记", encoding="utf8")
        self.assertEqual([m["file"] for m in harvest.load_existing_memories()], [other.name])
        self.assertEqual(curator.check_similarity(curator.load_memories(), .8), [])
        pair = self.root / "pair.json"
        vault.write_json(pair, dict(kind="merge", status="awaiting_draft", target_files=[str(note), str(other)]))
        self.assertEqual(harvest.draft_merge_pairs([pair]), [])

    def test_pages_and_all_sources(self):
        for i in range(14):
            self.write("请验证预订时间", i, path=self.root / f"rollout-{i}.jsonl")
        first, second = sessions.query({}), sessions.query({"page": 2})
        self.assertEqual((len(first["cards"]), len(second["cards"])), (12, 2))
        refs = [c["items"][0]["ref"] for c in first["cards"] + second["cards"]]
        self.assertEqual(len(set(refs)), 14)

    def test_cli_uses_session_path_only(self):
        self.write("请查阅最新项目规划")
        out = io.StringIO()
        with (patch("sys.argv", ["recall.py", "--sessions", "--source", "codex", "项目"]),
              contextlib.redirect_stdout(out), patch.object(recall.monitor, "track_search") as monitor):
            recall.main()
            monitor.assert_not_called()
        self.assertIn("最新项目规划", out.getvalue())
        self.assertIn("Codex", out.getvalue())
