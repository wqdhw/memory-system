"""全部写操作使用临时目录，外部模型、索引刷新均使用测试替身。"""
import contextlib
import datetime as dt
import io
import json
import tempfile
import sqlite3
import sys
import time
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
import recall
from lib import index_health, monitor, hybrid, semantic, benchmark, fetch_model
from lib import config, logminers, vault, lifecycle
from lib.check import measure


def note(name, body):
    return f"---\nname: {name}\nmetadata:\n  type: user\n  status: active\n---\n# {name}\n{body}"


def fake_encoder():
    import numpy as np
    from unittest.mock import Mock
    engine=Mock()
    engine.tokenizer.encode.return_value.ids=[1,2]
    engine.slices.side_effect=lambda header,body: [(0,len(body))]
    def vec(text):
        v=np.zeros(semantic.DIM,dtype="<f4")
        v[int(text=="unknownthing")]=1
        return v
    engine.embed.side_effect=vec
    return engine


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

        def fail_index(path, body, **kwargs):
            if path == self.index:
                raise OSError("simulated")
            original(path, body, **kwargs)

        with patch.object(vault, "atomic_write", side_effect=fail_index), self.assertRaises(OSError):
            review.decide(pid, "approve", version)
        self.assertFalse((self.mem / "example.md").exists())
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.decide(pid, "approve", version)

    def test_rollback_preserves_externally_edited_new_note(self):
        pid, version = self.pending()
        target = self.mem / "example.md"
        original = vault.atomic_write

        def fail_index(path, body, **kwargs):
            if path == self.index:
                target.write_bytes(b"external edit")
                raise OSError("simulated")
            original(path, body, **kwargs)

        with patch.object(vault, "atomic_write", side_effect=fail_index), self.assertRaisesRegex(
                ValueError, "applied-backups"):
            review.decide(pid, "approve", version)
        self.assertEqual(target.read_bytes(), b"external edit")
        self.assertEqual(self.index.read_bytes(), b"# Index\n")
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.reindex.assert_not_called()

    def test_rollback_preserves_edited_index_and_removes_unchanged_new_note(self):
        pid, version = self.pending()

        def fail_status(*args, **kwargs):
            self.index.write_bytes(b"outside index")
            raise OSError("simulated")

        with patch.object(vault, "write_json", side_effect=fail_status), self.assertRaisesRegex(
                ValueError, "applied-backups"):
            review.decide(pid, "approve", version)
        self.assertEqual(self.index.read_bytes(), b"outside index")
        self.assertFalse((self.mem / "example.md").exists())
        failed, = config.path("inbox/applied-backups").glob(pid + "-failed-*")
        self.assertEqual((failed / self.index.name).read_bytes(), b"# Index\n")
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.reindex.assert_not_called()

    def test_rollback_rechecks_note_before_approving(self):
        pid, version = self.pending()
        original = vault.atomic_write
        target = self.mem / "example.md"

        def edit_after_index(path, body, **kwargs):
            original(path, body, **kwargs)
            if path == self.index:
                target.write_bytes(b"changed during approval")

        with patch.object(vault, "atomic_write", side_effect=edit_after_index), self.assertRaisesRegex(
                ValueError, "applied-backups"):
            review.decide(pid, "approve", version)
        self.assertEqual(target.read_bytes(), b"changed during approval")
        self.assertEqual(self.index.read_bytes(), b"# Index\n")
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.reindex.assert_not_called()

    def test_rollback_rechecks_proposal_before_approving(self):
        pid, version = self.pending()
        pf, proposal = review.find_proposal(pid)
        changed = {**proposal, "reason": "changed during approval"}
        original = vault.atomic_write

        def edit_proposal(path, body, **kwargs):
            original(path, body, **kwargs)
            if path == self.index:
                pf.write_text(json.dumps(changed), encoding="utf-8")

        with patch.object(vault, "atomic_write", side_effect=edit_proposal), self.assertRaisesRegex(
                ValueError, "提议"):
            review.decide(pid, "approve", version)
        self.assertEqual(review.find_proposal(pid)[1], changed)
        self.assertFalse((self.mem / "example.md").exists())
        self.assertEqual(self.index.read_bytes(), b"# Index\n")
        review.reindex.assert_not_called()

    def test_rollback_rechecks_destination_after_temp_flush(self):
        pid, version = self.pending()
        target = self.mem / "example.md"
        flush = vault.os.fsync

        def save_during_flush(fd):
            flush(fd)
            if target.exists() and self.index.read_bytes() == b"# Index\n":
                self.index.write_bytes(b"external save")

        with patch.object(vault.os, "fsync", side_effect=save_during_flush), self.assertRaisesRegex(
                ValueError, "索引已变动"):
            review.decide(pid, "approve", version)
        self.assertEqual(self.index.read_bytes(), b"external save")
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.rglob("*.tmp")))
        self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
        review.reindex.assert_not_called()

    def test_rollback_skips_deleted_or_edited_original(self):
        target = self.mem / "old.md"
        previous = note("old", "before").encode()
        target.write_bytes(previous)
        update = dict(op="UPDATE", target_file=target.name, content_markdown=note("old", "after"))
        written, _ = harvest.write_action_proposals([update], [])
        pid = written[0][0]
        version = review.preview(review.find_proposal(pid)[1])["version"]
        original = vault.atomic_write

        def fail_index(path, body, **kwargs):
            if path == self.index:
                if external is None:
                    target.unlink()
                else:
                    target.write_bytes(external)
                raise OSError("simulated")
            original(path, body, **kwargs)

        for external in (None, b"external edit"):
            with self.subTest(external=external):
                target.write_bytes(previous)
                with patch.object(vault, "atomic_write", side_effect=fail_index), self.assertRaisesRegex(
                        ValueError, "applied-backups"):
                    review.decide(pid, "approve", version)
                self.assertEqual(target.read_bytes() if target.exists() else None, external)
                self.assertEqual(review.find_proposal(pid)[1]["status"], "pending")
                review.reindex.assert_not_called()
        failed = list(config.path("inbox/applied-backups").glob(pid + "-failed-*"))
        self.assertEqual(len(failed), 2)
        for folder in failed:
            self.assertEqual((folder / target.name).read_bytes(), previous)

    def test_rollback_continues_after_one_restore_fails(self):
        a, b = self.mem / "a.md", self.mem / "b.md"
        a.write_bytes(note("a", "original").encode())
        b.write_bytes(note("b", "original").encode())
        old_a, old_b = a.read_bytes(), b.read_bytes()
        prop = dict(id="merge-fail", kind="merge", status="pending", target_files=[a.name, b.name],
                    proposed_content=note("a", "merged"), detail=dict(keep_file=a.name, stub_file=b.name,
                    stub_content=note("b", "[[a]]")))
        vault.write_json(config.inbox_dir("merges") / "merge-fail.json", prop)
        version = review.preview(prop)["version"]
        original = vault.atomic_write

        def fail_twice(path, body, **kwargs):
            if path == self.index or (path == b and body == old_b):
                raise PermissionError("simulated")
            original(path, body, **kwargs)

        with patch.object(vault, "atomic_write", side_effect=fail_twice), self.assertRaisesRegex(
                ValueError, "applied-backups"):
            review.decide(prop["id"], "approve", version)
        self.assertEqual(a.read_bytes(), old_a)
        self.assertEqual(b.read_bytes(), prop["detail"]["stub_content"].encode())
        failed, = config.path("inbox/applied-backups").glob("merge-fail-failed-*")
        self.assertEqual((failed / "b.md").read_bytes(), old_b)
        self.assertEqual(review.find_proposal(prop["id"])[1]["status"], "pending")
        review.reindex.assert_not_called()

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

    def test_single_dashboard_listener_and_restart(self):
        with dashboard.DashboardServer(("127.0.0.1", 0), dashboard.Handler) as first:
            addr = first.server_address
            with (patch.object(dashboard, "PORT", first.server_port),
                  patch.object(dashboard.DashboardServer, "serve_forever"),
                  self.assertRaisesRegex(SystemExit, f"{first.server_port} 已被占用")):
                dashboard.main()
            # 旧版的默认服务也不能占用新版正在使用的端口。
            with self.assertRaises(OSError):
                with dashboard.ThreadingHTTPServer(addr, dashboard.Handler):
                    self.fail("旧版服务重复绑定了同一端口")
        with dashboard.DashboardServer(addr, dashboard.Handler) as restarted:
            self.assertEqual(restarted.server_address, addr)

    def test_http_boundary_and_review(self):
        with dashboard.DashboardServer(("127.0.0.1", 0), dashboard.Handler) as srv:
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
                self.assertEqual(request("repair",{})[0],403)
                for route in ("compare","semantic","lifecycle"):
                    self.assertEqual(request(route,{})[0],403)
                with patch.object(semantic,"build",return_value={"ready":True}):
                    self.assertEqual(request("semantic",{},headers),(200,{"ready":True}))
                self.assertEqual(request("compare",{},headers)[0],400)
                self.assertEqual(request("search",{"q":"a","mode":"untrusted"},headers)[0],400)
                self.assertEqual(request("feedback",{})[0],403)
                self.assertEqual(request("observations")[0],200)
                with patch.object(index_health,"run_repair",return_value={"ready":1}):
                    self.assertEqual(request("repair",{},headers),(200,{"ready":1}))
                _, record = request("capture", dict(title="Example",type="user",body="demo"), headers)
                _, plan = request("proposal?id="+record["id"])
                res, _ = request("decide", dict(id=record["id"], action="approve", version=plan["version"]), headers)
                self.assertEqual(res,200)
                self.assertEqual(request("stats")[1]["total"],1)
                self.assertEqual(request("version?file=..%2Fsecret.md&key=bad")[0],400)
                (self.mem/"sample.md").write_bytes(note("sample","test").replace("active","volatile").encode())
                _,view=request("note?file=sample.md")
                payload=dict(file="sample.md",version=view["version"],action="verify")
                self.assertEqual(request("lifecycle",payload,headers)[0],200)
                self.assertEqual(request("lifecycle",payload,headers)[0],400)
                self.assertEqual(request("note?file=sample.md")[1]["version"],view["version"])
            finally:
                srv.shutdown()
                worker.join()

    def test_index_health_and_pending_journal(self):
        path = self.root / "test.db"
        with contextlib.closing(sqlite3.connect(path)) as db, patch.object(index_health, "database", return_value=path):
            db.executescript("""
                CREATE TABLE project(id, name, path, is_active);
                CREATE TABLE entity(id, project_id, file_path, checksum);
                CREATE TABLE search_index(entity_id, project_id);
                CREATE TABLE search_vector_chunks(id, entity_id, project_id);
                CREATE TABLE search_vector_embeddings_rowids(rowid INTEGER PRIMARY KEY);
                INSERT INTO search_index VALUES (1,1);
                INSERT INTO search_vector_chunks VALUES (11,1,1),(12,1,1);
                INSERT INTO search_vector_embeddings_rowids VALUES (11),(12);
                INSERT INTO entity VALUES (2,1,'elsewhere.md','old');
            """)
            db.execute("INSERT INTO project VALUES (1,'demo',?,1)",(str(self.mem),))
            db.execute("INSERT INTO entity VALUES (1,1,'MEMORY.md',?)",(vault.digest(self.index.read_bytes()),))
            db.commit()
            ok = index_health.inspect_index()
            self.assertEqual((ok["ready"],ok["extra"],ok["vectors"]),(1,["elsewhere.md"],2))
            with patch.object(index_health.subprocess,"run") as proc:
                self.assertEqual(index_health.run_repair(),ok)
                proc.assert_not_called()
            self.index.write_bytes(b"# Index\r\n")
            self.assertEqual(index_health.inspect_index()["ready"],1)
            index_health.remember(["MEMORY.md"])
            self.assertIn("上次同步未完成",index_health.inspect_index()["issues"][0]["reasons"])
            self.assertEqual(index_health.inspect_index(ignore_pending=True)["ready"],1)
            index_health.remember([])
            self.index.write_bytes(b"# Updated\n")
            (self.mem/"new.md").write_bytes(b"new")
            db.execute("DELETE FROM search_vector_embeddings_rowids WHERE rowid=11")
            db.execute("DELETE FROM search_index")
            db.commit()
            bad = index_health.inspect_index()
            self.assertNotEqual(ok["signature"],bad["signature"])
            self.assertEqual(bad["ready"],0)
            reasons = {r["file"]:r["reasons"] for r in bad["issues"]}
            self.assertEqual(reasons["MEMORY.md"],["内容版本落后","无全文索引","向量不完整"])
            self.assertEqual(reasons["new.md"],["缺少实体"])
            db.execute("UPDATE project SET path='wrong'")
            db.commit()
            self.assertIn("error",index_health.run_repair())

    def test_repeat_query_feedback_is_version_bound(self):
        for k in ("red", "blue", "green"):
            (self.mem/f"{k}.md").write_text(note(k, "repeatword sample"), "utf8")
        res = dashboard.api_search(dict(q="repeatword", trace=True))
        base = res["rows"]
        self.assertGreaterEqual(len(base), 3)
        target = base[2]["file"]
        monitor.feedback(res["event"], 2, "useful")
        self.assertEqual(monitor.adaptive(" REPEATWORD ", base)[0]["file"], target)
        self.assertEqual(monitor.adaptive("another", base), base)
        monitor.feedback(res["event"], 2, "clear")
        self.assertEqual(monitor.adaptive("repeatword", base), base)
        monitor.feedback(res["event"], 0, "irrelevant")
        self.assertEqual(monitor.adaptive("repeatword", base)[-1]["file"], base[0]["file"])
        (self.mem / base[0]["file"]).write_text(note("other", "changed"), "utf8")
        self.assertEqual(monitor.adaptive("repeatword", base), base)
        self.assertNotIn(b"repeatword", (config.state_dir()/"observations.sqlite3").read_bytes())

    def test_semantic_breaks_a_close_lexical_tie(self):
        lex = [dict(file=name, fields=["title"], score=score, snippet="text")
               for name, score in [("a",20), ("b",19.8)]]
        sem = [dict(file=name, score=score, matched="summary", cosine=score, fields=["semantic"], snippet="")
               for name, score in [("b",.66), ("a",.64)]]
        self.assertEqual(hybrid.fuse(lex, sem)[0]["file"], "b")
        lex[1]["score"] = 12
        self.assertEqual(hybrid.fuse(lex, sem)[0]["file"], "a")

    def test_trace_privacy_feedback_and_expiry(self):
        (self.mem/"private-name.md").write_text(note("不可记录标题","privatephrase 正文"),"utf-8")
        self.assertIsInstance(dashboard.api_search({"q":"privatephrase"}),list)
        self.assertEqual(monitor.fetch("search",7),[])
        r = dashboard.api_search({"q":"privatephrase","trace":True})
        self.assertIn("body",r["rows"][0]["fields"])
        key = r["event"]
        monitor.feedback(key,0,"opened")
        monitor.feedback(key,0,"useful")
        monitor.feedback(key,0,"irrelevant")
        with self.assertRaises(ValueError):
            monitor.feedback(key,-1,"useful")
        monitor.track_search([],"cli",12345)
        stats = monitor.trace_summary(r["rows"])
        self.assertEqual((stats["count"],stats["opened"],stats["empty"],stats["p95"]),(2,1,1,12345))
        self.assertEqual((stats["useful"],stats["irrelevant"]),(0,1))
        monitor.feedback(key,0,"clear")
        self.assertEqual(monitor.trace_summary([])["irrelevant"],0)
        raw = (config.state_dir()/"observations.sqlite3").read_bytes()
        for secret in ("privatephrase","private-name.md","不可记录标题","正文"):
            self.assertNotIn(secret.encode(),raw)
        self.cfg["basic_memory_project"]="other"
        self.assertEqual(monitor.fetch("search",7),[])
        with self.assertRaises(ValueError):
            monitor.feedback(key,0,"opened")
        self.cfg["basic_memory_project"]="demo"
        with patch.object(monitor.time,"time",return_value=time.time()+31*monitor.DAY):
            monitor.track_search([],"web",1)
            self.assertEqual(len(monitor.fetch("search",90)),1)

    def test_cli_opt_out_and_logging_failure(self):
        with patch.object(sys,"argv",["recall.py","privatephrase","--no-log"]):
            recall.main()
        self.assertEqual(monitor.fetch("search",7),[])
        with patch.object(monitor,"save",side_effect=sqlite3.OperationalError):
            self.assertIsNone(dashboard.api_search(dict(q="test",trace=True))["event"])

    def test_health_suite_matching_and_privacy(self):
        cases = [dict(q="sensitive-question",expect="target.md")]
        result = dict(total=1,errors=0,local1=100,results=[dict(q="sensitive-question",expect="target",
                      local_hit=True,hit=False,rank_in_real=2)])
        path = config.path("eval_golden.json")
        vault.write_json(path,cases)
        monitor.save_health(result,cases,dict(signature="hash",ready=2,total=2),1.5)
        row, = monitor.health_history()
        self.assertEqual(row["cases"][0]["q"], cases[0]["q"])
        self.assertEqual(row["cases"][0]["rank"], 2)
        self.assertEqual(row["index"],"hash")
        cases[0]["q"]="different"
        vault.write_json(path,cases)
        row, = monitor.health_history()
        self.assertFalse(row["same_suite"])
        self.assertNotIn("q",row["cases"][0])
        with self.assertRaises(ValueError):
            monitor.save_health(result,cases,{})
        raw=(config.state_dir()/"observations.sqlite3").read_bytes()
        self.assertNotIn(b"sensitive-question",raw)
        self.assertNotIn(b"target.md",raw)

    def test_evidence_matched_only_in_current_batch(self):
        rows=[dict(source=src,session="same",sid=sid,mid=mid,text=text,ts=1000)
              for src,sid,mid,text in (("zcode_db","A","1","重复证据 A 证据原句"),
                                       ("zcode_db","B","2","重复证据 B"),
                                       ("opencode_db","C","3","第三条消息"))]
        batch=harvest.group_sessions(rows)
        self.assertEqual(len(batch),3)
        action=dict(evidence=["重复证据","第三条消息","凭空捏造","证据原句","[REDACTED]"])
        harvest.bind_evidence(action,batch)
        self.assertEqual([(e["evidence_index"],e["session"],e["message"]) for e in action["_refs"]],
                         [(1,"C","3"),(3,"A","1")])
        self.assertNotIn("text",action["_refs"][0])
        action["evidence_ids"]=["M2"]
        harvest.bind_evidence(action,batch)
        self.assertEqual(action["_refs"][0]["session"],"B")
        harvest.bind_evidence(action,batch[1:2])
        self.assertEqual(len(action["_refs"]),1)

    def test_update_preserves_original_and_blocks_drift(self):
        old=self.mem/"old.md"
        old.write_text(note("old","已有正文"),"utf-8")
        actions=[dict(op="UPDATE",target_file="old.md",addition_markdown="补充内容",content_markdown="丢弃")]
        written,_=harvest.write_action_proposals(actions,[])
        pid=written[0][0]
        _,p=review.find_proposal(pid)
        for line in ("已有正文","补充内容"):
            self.assertIn(line,p["proposed_content"])
        self.assertNotIn("丢弃",p["proposed_content"])
        old.write_text(note("old","外部编辑"),"utf-8")
        plan=review.preview(p)
        self.assertIn("起草后",plan["warning"])
        with self.assertRaises(ValueError):
            review.decide(pid,"approve",plan["version"])
        review.decide(pid,"reject",plan["version"])
        self.assertIn("外部编辑",old.read_text("utf-8"))

    def test_rejected_merge_not_recreated(self):
        for name in ("a","b"):
            (self.mem/f"{name}.md").write_text(note(name,"正文"),"utf-8")
        prop=dict(id="merge-ab",kind="merge",status="awaiting_draft",reason="",target_files=["a.md","b.md"])
        path=config.inbox_dir("merges")/"merge-ab.json"
        vault.write_json(path,prop)
        def reject_during_drafting(*args):
            review.decide("merge-ab","reject",review.preview(prop)["version"])
            return dict(op="NOOP")
        with patch.object(harvest.llm,"chat_json",side_effect=reject_during_drafting):
            self.assertEqual(harvest.draft_merge_pairs([path]),[])
        self.assertFalse(path.exists())
        self.assertTrue((config.inbox_dir("rejected")/path.name).exists())

    def test_edit_time_does_not_verify_snapshot(self):
        self.assertIsNone(vault.snapshot_age({"updated":"2020-01-01"},curator.TODAY))
        text=note("snap","正文").replace("active","volatile\n  updated: 2020-01-01")
        (self.mem/"snap.md").write_text(text,"utf-8")
        self.assertEqual(curator.check_volatile(curator.load_memories(),30),[])

    def test_bilingual_fields_and_word_boundaries(self):
        (self.mem/"guide.md").write_text(note("Guide","Backup and recovery steps"),"utf-8")
        (self.mem/"related.md").write_text(note("Place","A backupped file"),"utf-8")
        result=dashboard.api_search({"q":"备份和恢复","trace":True})
        self.assertFalse(result["has_id"])
        self.assertEqual([n["file"] for n in result["rows"]],["guide.md"])
        self.assertIn("related",result["rows"][0]["fields"])
        self.assertIn("related",monitor.fetch("search",7)[0]["top"][0]["fields"])
        (self.mem/"howto.md").write_text(note("手册","服务器配置与网络"),"utf-8")
        self.assertEqual(dashboard.search("server settings")[0]["file"],"howto.md")
        self.assertEqual(dashboard.search("serverless"),[])

    def test_identifiers_do_not_fall_back_to_topic(self):
        (self.mem/"topic.md").write_text(note("项目","部署说明，目录，服务器配置"),"utf-8")
        (self.mem/"cases.md").write_text(note("条目","QA-9381 或者 项目鹤山-529"),"utf-8")
        for query in ("QA-938 部署说明","QA-93812 服务器配置","部署项目鹤山-572 放在哪个目录"):
            result=dashboard.api_search({"q":query,"trace":True})
            self.assertTrue(result["has_id"])
            self.assertEqual(result["rows"],[])
        for query in ("qa-9381 部署说明","QA‑9381 和 ABC-200 的配置","项目鹤山-529 部署目录"):
            self.assertEqual([r["file"] for r in dashboard.search(query)],["cases.md"])
        self.assertEqual(dashboard.search("部署说明")[0]["file"],"topic.md")

    def test_model_receives_batch_tags_and_local_ids_stay_local(self):
        self.cfg["harvest"]["llm_batch_sessions"]=2
        bundles=harvest.group_sessions([dict(source="zcode_db",session="private-title",sid="private-session",
                                          mid="private-message",ts=1000,text="长期使用的工作习惯")])
        with patch.object(harvest.llm,"chat_json",return_value={"actions":[dict(op="ADD",
                          evidence=["长期使用的工作习惯"],evidence_ids=["M1"])]}) as model:
            action,=harvest.distill(bundles,[])
        self.assertEqual(action["_refs"][0]["message"],"private-message")
        prompt=model.call_args.args[0][0]["content"]
        self.assertIn("[M1 ",prompt)
        self.assertNotIn("private-",prompt)
        with patch.object(harvest.llm,"chat_json",return_value={"actions":[dict(op="UPDATE",
                          target_file="old.md",content_markdown="rewrite everything")]}):
            with self.assertRaises(ValueError):
                harvest.distill(bundles,[])

    def test_semantic_incremental_rebuild_and_expiry(self):
        paths=[self.mem/f"private-{i}.md" for i in range(2)]
        for i,file in enumerate(paths):
            file.write_text(note(str(i),"unsent-body"),"utf-8")
        with patch.object(semantic,"encoder",return_value=fake_encoder()) as enc:
            self.assertEqual(semantic.build()["rebuilt"],2)
            index_file=semantic.index_path()
            payload=index_file.read_bytes()
            self.assertNotIn(b"unsent-body",payload)
            self.assertNotIn(b"private-0",payload)
            self.assertEqual(semantic.build()["rebuilt"],0)
            rows,mode,_=hybrid.run("unsent-body","hybrid")
            self.assertEqual((mode,len(rows)),("hybrid",2))
            paths[0].write_text(note("edited","newvalue"),"utf-8")
            rows,mode,warning=hybrid.run("newvalue","hybrid")
            self.assertEqual((mode,rows[0]["file"]),("lexical",paths[0].name))
            self.assertIn("未同步",warning)
            with patch.object(semantic,"encoder",side_effect=RuntimeError):
                self.assertFalse(semantic.refresh_if_enabled())
                self.assertEqual(index_file.read_bytes(),payload)
            self.assertEqual(semantic.build()["rebuilt"],1)
            paths[0].unlink()
            self.assertEqual(semantic.build()["rebuilt"],0)
            self.assertEqual(len(semantic.read_index()),1)
            self.cfg["basic_memory_project"]="other"
            self.assertFalse(semantic.index_path().is_file())

    def test_rebuild_interrupted_by_new_draft(self):
        (self.mem/"first.md").write_text(note("first","original"),"utf-8")
        with patch.object(semantic,"encoder",return_value=fake_encoder()):
            semantic.build()
            before=semantic.index_path().read_bytes()
            docs=semantic.snapshot()
            with patch.object(semantic,"snapshot",side_effect=[docs,{}]):
                with self.assertRaises(semantic.Unavailable):
                    semantic.build()
            self.assertEqual(semantic.index_path().read_bytes(),before)

    def test_vector_filter_and_empty_queries(self):
        (self.mem/"item.md").write_text(note("item","RZ-789 工单"),"utf-8")
        (self.mem/"unrelated.md").write_text(note("other","工单"),"utf-8")
        with patch.object(semantic,"encoder",return_value=fake_encoder()):
            semantic.build()
            for mode in ("hybrid","semantic"):
                rows,used,warning=hybrid.run("RZ-789 工单",mode)
                self.assertEqual((used,warning),(mode,None))
                self.assertEqual([r["file"] for r in rows],["item.md"])
                self.assertFalse(hybrid.run("RZ-7899 工单",mode)[0])
                self.assertFalse(hybrid.run("   ",mode)[0])
            self.assertFalse(hybrid.run("unknownthing","semantic")[0])
            index=semantic.index_path()
            index.write_bytes(b"invalid-json")
            self.assertEqual(hybrid.run("工单","hybrid")[1],"lexical")
            self.assertEqual(semantic.build()["rebuilt"],2)
        with self.assertRaises(ValueError):
            hybrid.run("abc","unrecognized")

    def test_low_confidence_and_hybrid_ranks(self):
        weak=dict(file="weak.md",score=1,fields=["body"],snippet="abc")
        exact=dict(weak,fields=["exact"])
        strong=dict(weak,score=13)
        other=dict(file="other.md",score=.7,cosine=.7,fields=["semantic"],matched="summary",snippet="other")
        self.assertEqual(hybrid.fuse([weak],[]),[])
        self.assertTrue(hybrid.fuse([exact],[]))
        self.assertEqual(hybrid.fuse([weak],[other])[0]["file"],"other.md")
        sem=dict(other,file=strong["file"])
        first,=hybrid.fuse([strong],[sem])
        self.assertEqual((first["lexical_rank"],first["semantic_rank"]),(1,1))
        self.assertEqual(strong["fields"],["body"])
        self.assertIn("semantic",first["fields"])

    def test_missing_model_falls_back_without_logging_content(self):
        (self.mem/"example.md").write_text(note("demo","lasttext"),"utf-8")
        with patch.object(semantic, "encoder", return_value=fake_encoder()):
            semantic.build()
        out=dashboard.api_search(dict(q="lasttext",trace=True,mode="hybrid"))
        self.assertEqual(out["mode"],"lexical")
        self.assertTrue(out["warning"])
        self.assertEqual(monitor.trace_summary([])["fallbacks"],1)
        self.assertNotIn(b"lasttext",(config.state_dir()/"observations.sqlite3").read_bytes())

    def test_comparison_stats_and_suite_privacy(self):
        (self.mem/"private-file.md").write_text(note("A","sensitivealpha"),"utf-8")
        golden=[dict(q="sensitivealpha",expect="private-file.md")]
        extra=dict(base=monitor.suite_id(golden),cases=[
            dict(group="other",q="unknownthing",expect=None)])
        vault.write_json(config.path("eval_golden.json"),golden)
        vault.write_json(config.path("eval_challenge.json"),extra)
        with patch.object(semantic,"encoder",return_value=fake_encoder()):
            semantic.build()
            result=benchmark.compare()
        self.assertEqual(result["total"]["modes"]["hybrid"],dict(top1=1,top3=1,empty=1))
        self.assertEqual(monitor.fetch("search",30),[])
        status=dict(ready=True,signature=result["signature"])
        self.assertTrue(benchmark.latest(status)["current"])
        self.assertEqual(benchmark.latest(status)["rows"][0]["q"],golden[0]["q"])
        raw=(config.state_dir()/"observations.sqlite3").read_bytes()
        for term in (b"sensitivealpha",b"private-file.md",b"unknownthing"):
            self.assertNotIn(term,raw)
        golden[0]["q"]="revised"
        vault.write_json(config.path("eval_golden.json"),golden)
        self.assertTrue(benchmark.suite()[1])
        self.assertNotIn("q",benchmark.latest(status)["rows"][0])
        self.assertFalse(benchmark.latest(status)["current"])

    def test_failed_download_is_not_installed(self):
        dest=config.path("state/weights.bin")
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(b"old")
        fake=io.BytesIO(b"malformed")
        fake.geturl=lambda:"https://example.test/weights"
        with patch.object(fetch_model,"ASSETS",{"demo":(9,"invalid")}), \
                patch.object(fetch_model,"model_path",return_value=dest), \
                patch.object(fetch_model.urllib.request,"urlopen",return_value=fake):
            with self.assertRaises(ValueError):
                fetch_model.install("hf")
        self.assertEqual(dest.read_bytes(),b"old")

    def test_snapshot_windows_and_conflicting_targets(self):
        day=dt.date(2027,1,1)
        expected={None:"unknown",-1:"future",0:"fresh",22:"fresh",23:"soon",30:"soon",31:"expired"}
        for age,state in expected.items():
            self.assertEqual(lifecycle.window(age,30,day)["state"],state)
        self.assertEqual(lifecycle.window(30,30,day)["until"],day.isoformat())
        items=[dict(file=str(i)+".md",status="volatile",age=age) for i,age in enumerate(expected)]
        rows=[dict(id=i,status="pending",files=["0.md","0.md"]) for i in ("a","b")]
        rows.append(dict(id="c",status="applied",files=["0.md"]))
        self.assertEqual(lifecycle.annotate(items,rows,30,day),dict(due=3,soon=2,conflict=1))
        self.assertEqual(items[0]["pending"],["a","b"])

    def test_verify_exact_content_and_nested_date(self):
        day=dt.date(2027,1,1)
        raw=("\ufeff---\r\nname: sample\r\nmetadata:\r\n  status: volatile\r\n"
             "  last_verified: '2026-04-12'  # retained\r\n---\r\n# 文本  \r\nlast_verified: 例子\r\n")
        result=lifecycle.verification(raw.encode(),day)
        self.assertEqual(result,raw.replace("'2026-04-12'",day.isoformat()))
        for head in ("metadata:\n  status: volatile", "status: volatile", "status: volatile\nlast_verified:"):
            doc=f"---\n{head}\n---\n# doc\n"
            new=lifecycle.verification(doc.encode(),day)
            self.assertEqual(vault.metadata(frontmatter.loads(new))["last_verified"],day)
            with self.assertRaises(ValueError):
                lifecycle.verification(new.encode(),day)
        with self.assertRaises(ValueError):
            lifecycle.verification(note("x","content").encode(),day)
        with self.assertRaises(ValueError):
            lifecycle.verification(raw.replace("name: sample","last_verified: 2026-04-04").encode(),day)

    def test_verify_restore_and_backup(self):
        old=self.mem/"snap.md"
        original=note("snap","正文不变").replace("active","volatile\n  last_verified: 2020-01-01")
        old.write_bytes(original.encode())
        view=lifecycle.note(old.name)
        req=dict(file=old.name,version=view["version"],action="verify")
        created=lifecycle.propose(req)
        with self.assertRaisesRegex(ValueError,"已有待审批"):
            lifecycle.propose(req)
        self.assertEqual(old.read_bytes(),original.encode())
        pid=created["id"]
        _,prop=review.find_proposal(pid)
        plan=review.preview(prop)
        self.assertIsNone(plan["warning"])
        review.decide(pid,"approve",plan["version"])
        updated=old.read_bytes()
        self.assertNotEqual(updated,original.encode())
        self.assertEqual(lifecycle.note(old.name)["body"],view["body"])
        snapshot,=lifecycle.note(old.name)["history"]
        self.assertEqual(snapshot["side"],"before")
        version=lifecycle.compare(old.name,snapshot["key"])
        self.assertEqual(version["body"],original)
        self.assertIn("+  last_verified: 2020",version["diff"])
        request=dict(action="restore",file=old.name,version=version["version"],key=snapshot["key"])
        restore=lifecycle.propose(request)["id"]
        self.assertEqual(old.read_bytes(),updated)
        plan=review.preview(review.find_proposal(restore)[1])
        review.decide(restore,"approve",plan["version"])
        self.assertEqual(old.read_bytes(),original.encode())
        self.assertEqual((config.path("inbox/applied-backups")/restore/old.name).read_bytes(),updated)
        self.assertEqual(len(lifecycle.note(old.name)["history"]),1)

    def test_verify_blocks_read_drift_and_forged_draft(self):
        old=self.mem/"snap.md"
        old.write_bytes(note("snap","first").replace("active","volatile").encode())
        req=dict(file=old.name,version=lifecycle.note(old.name)["version"],action="verify")
        old.write_bytes(old.read_bytes()+b"changed")
        with self.assertRaisesRegex(ValueError,"阅读后"):
            lifecycle.propose(req)
        req["version"]=lifecycle.note(old.name)["version"]
        pid=lifecycle.propose(req)["id"]
        path,prop=review.find_proposal(pid)
        prop["proposed_content"]+="forged"
        vault.write_json(path,prop)
        plan=review.preview(prop)
        self.assertTrue(plan["warning"])
        with self.assertRaises(ValueError):
            review.decide(pid,"approve",plan["version"])
        self.assertNotIn(b"forged",old.read_bytes())
        review.decide(pid,"reject",plan["version"])
        self.assertEqual(lifecycle.note(old.name)["history"],[])

    def test_restore_is_scoped_and_rechecks_history(self):
        one=self.mem/"one.md"
        two=self.mem/"two.md"
        one.write_bytes(note("one","current").encode())
        two.write_bytes(note("two","other").encode())
        p=dict(id="prior",status="applied",kind="new",target_files=["one.md"],
               proposed_content=note("one","prior"))
        pf=config.inbox_dir("new-notes")/"prior.json"
        vault.write_json(pf,p)
        v=lifecycle.note(one.name)
        key=v["history"][0]["key"]
        with self.assertRaises(ValueError):
            lifecycle.compare(two.name,key)
        for name in ("MEMORY.md","../one.md",str(one),"file.txt"):
            with self.assertRaises(ValueError):
                lifecycle.note(name)
        pid=lifecycle.propose(dict(action="restore",file=one.name,key=key,version=v["version"]))["id"]
        plan=review.preview(review.find_proposal(pid)[1])
        vault.write_json(pf,{**p,"proposed_content":note("one","modified")})
        with self.assertRaises(ValueError):
            review.decide(pid,"approve",plan["version"])
        self.assertIn("current",one.read_text("utf-8"))

    def test_history_keeps_merge_targets_separate(self):
        for f in ("a","b"):
            (self.mem/f"{f}.md").write_bytes(note(f,"edited").encode())
        p=dict(id="joined",kind="merge",status="applied",target_files=["a.md","b.md"],
               proposed_content=note("b","keep-only"),detail=dict(keep_file="b.md",stub_file="a.md",
               stub_content=note("a","stub-only")))
        vault.write_json(config.inbox_dir("merges")/"joined.json",p)
        for name,allowed,forbidden in (("a.md","stub-only","keep-only"),("b.md","keep-only","stub-only")):
            v,=lifecycle.note(name)["history"]
            actual=lifecycle.compare(name,v["key"])["body"]
            self.assertIn(allowed,actual)
            self.assertNotIn(forbidden,actual)
