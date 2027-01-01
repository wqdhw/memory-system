"""故障经验仅用合成会话和隔离的临时目录。"""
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
import curator
import harvest
import recall
from lib import config, incidents, projects, sessions, vault


class IncidentTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = root
        self.notes = root / "notes"
        self.notes.mkdir()
        source = dict(enabled=True, path=str(root))
        self.cfg = dict(memory_dir=str(self.notes), memory_index_file="MEMORY.md",
                        curator=dict(volatile_stale_days=30, embed_max_chars=200),
                        harvest=dict(sources=dict(codex_sessions=source)))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.case = dict(project="预约服务", environment="测试区", title="导出连接超时",
                         symptom="导出服务请求超时，网关返回 HTTP 504", conditions="大批次导出",
                         solution="分批导出", verification="重新导出后总数一致", confirmed=True)

    def submit(self, **updates):
        result = incidents.propose({**self.case, **updates})
        return review.find_proposal(result["id"])[1]

    @staticmethod
    def approve(p):
        review.decide(p["id"], "approve", review.preview(p)["version"])

    def query(self, q="HTTP 504", env="测试区"):
        return incidents.suggest("预约服务", env, q)

    def project(self, **updates):
        data = dict(project="预约服务", environment="测试区", progress="已完成 HTTP 504 排查",
                    next_step="继续测试", blockers="导出报错 HTTP 504", confirmed=True)
        pid = projects.propose({**data, **updates})["id"]
        self.approve(review.find_proposal(pid)[1])

    def test_approval_local_and_scope(self):
        p = self.submit()
        self.assertFalse(self.query())
        with self.assertRaises(ValueError):
            self.submit()
        self.approve(p)
        self.approve(self.submit(environment="其他", solution="独立处理"))
        self.approve(self.submit(project="其他", solution="其他项目"))
        self.assertEqual(len(self.query()), 1)
        self.assertEqual(self.query()[0]["fields"]["solution"], "分批导出")
        self.assertFalse(self.query(env="未知"))
        self.assertEqual(harvest.load_existing_memories(), [])
        self.assertEqual(curator.check_similarity(curator.load_memories(), .9), [])
        self.assertTrue(incidents.library()["cards"][0]["eligible"])

    def test_matching_and_false_positives(self):
        self.approve(self.submit())
        for query in ("导出超时", "网关返回 HTTP504", "HTTP/1.1 504", "504", "导出连接超时 504", "504 Gateway Timeout", "导出服务请求超时"):
            self.assertTrue(self.query(query), query)
        for query in ("导出服务请求超时 HTTP 502", "导出连接超时 E9031", "故障", "失败",
                      "服务启动失败", "订单支付请求超时", "导出连接超时 502", "HTTP",
                      "导出连接超时 502 Bad Gateway", "分批导出", "导出服务 Test-3304"):
            self.assertFalse(self.query(query), query)

    def test_batch_size_is_not_a_status_code(self):
        self.approve(self.submit(symptom="导出 500 条数据时延迟超过一分钟"))
        self.assertFalse(self.query("HTTP 500"))
        self.assertTrue(self.query("导出连接超时"))

    def test_rank_limit_and_distinct_error_codes(self):
        for i in range(4):
            self.approve(self.submit(title=f"检查路径{i}", symptom="写入失败 ENOSPC"))
        self.assertEqual(len(self.query("ENOSPC")), 3)
        self.assertFalse(self.query("写入失败 ENOENT"))
        self.assertFalse(self.query("ENOSPC ECONNRESET"))
        self.assertIn("enospc", self.query("ENOSPC")[0]["reason"])

    def test_archive_expiry_and_external_edit(self):
        self.approve(self.submit())
        path = self.notes / self.query()[0]["file"]
        raw = path.read_bytes()
        post = frontmatter.load(path)
        post["status"] = "archived"
        vault.atomic_write(path, frontmatter.dumps(post))
        self.assertFalse(self.query())
        vault.atomic_write(path, raw.replace("分批导出".encode(), "不同正文".encode()))
        self.assertFalse(self.query())
        self.assertFalse(incidents.library()["cards"][0]["approved"])
        vault.atomic_write(path, raw)
        today = dt.date.today()
        with patch("lib.incidents.dt.date", wraps=dt.date) as clock:
            clock.today.return_value = today + dt.timedelta(days=30)
            self.assertTrue(self.query())
            clock.today.return_value = today + dt.timedelta(days=31)
            self.assertFalse(self.query())

    def test_update_pending_and_rejection(self):
        self.approve(self.submit())
        c = self.query()[0]
        p = self.submit(version=c["version"], verification="更新验证条件")
        self.assertFalse(self.query())
        review.decide(p["id"], "reject", review.preview(p)["version"])
        self.assertEqual(self.query()[0]["version"], c["version"])
        self.approve(self.submit(version=c["version"], verification="第二次验证"))
        with self.assertRaises(ValueError):
            self.submit(version=c["version"], verification="过时操作")

    def test_proposal_rechecks_source_and_body(self):
        for field in ("title", "symptom", "conditions", "solution", "verification", "confirmed"):
            with self.assertRaises(ValueError):
                self.submit(**{field: ""})
        p = self.submit()
        junk = p["proposed_content"].replace("local_only: true", "local_only: false")
        self.assertTrue(review.preview(dict(p, proposed_content=junk))["warning"])
        self.approve(p)
        c = self.query()[0]
        update = self.submit(version=c["version"], verification="新结论")
        version = review.preview(update)["version"]
        path = self.notes / c["file"]
        vault.atomic_write(path, path.read_bytes()+b"\nnew")
        with self.assertRaises(ValueError):
            review.decide(update["id"], "approve", version)

    def test_project_recall_only_for_current_blocker(self):
        self.approve(self.submit())
        self.project()
        c = projects.brief("预约服务", "测试区")
        self.assertIn("分批导出", c["text"])
        self.assertEqual(len(projects.list_profiles()["cards"][0]["incidents"]), 1)
        self.project(version=c["version"], blockers="")
        self.assertNotIn("分批导出", projects.brief("预约服务", "测试区")["text"])
        self.project(environment="其他")
        self.assertNotIn("分批导出", projects.brief("预约服务", "其他")["text"])

    def test_session_proof_not_in_markdown(self):
        path = self.root / "rollout-sample.jsonl"
        row = dict(type="event_msg", timestamp=int(time.time()*1000)-1000,
                   payload=dict(type="user_message", message="仅用作审批依据的排查记录"))
        path.write_text(json.dumps(row), encoding="utf8")
        ref = sessions.query({"topic": "故障排查"})["cards"][0]["items"][0]["ref"]
        p = self.submit(session_source="codex_sessions", session_ref=ref)
        self.assertEqual(p["evidence"], ["仅用作审批依据的排查记录"])
        self.assertNotIn("审批依据", p["proposed_content"])

    def test_cli_works_without_project_archive_and_skips_trace(self):
        self.approve(self.submit())
        out = io.StringIO()
        with (patch("sys.argv", ["recall.py", "--project", "预约服务", "--env", "测试区", "--issue", "HTTP 504"]),
              contextlib.redirect_stdout(out), patch.object(recall.monitor, "track_search") as log):
            recall.main()
            log.assert_not_called()
        self.assertIn("分批导出", out.getvalue())
        with (patch("sys.argv", ["recall.py", "--issue", "HTTP 504"]),
              contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit)):
            recall.main()
