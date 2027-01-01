"""项目草稿测试仅使用临时合成摘录与隔离的项目目录。"""
import contextlib
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import apply_review as review
from lib import config, drafts, projects, sessions


def analyse(*texts):
    return drafts._analyse([dict(text=t) for t in texts])


class DraftRules(unittest.TestCase):
    def test_explicit_fields_and_source_numbers(self):
        data = analyse("下一步：核对导出总数。", "选取日期已完成。", "项目：预约服务，环境：测试区。")
        self.assertEqual(data["fill"], dict(project="预约服务", environment="测试区",
                                            progress="选取日期已完成", next_step="核对导出总数"))
        for key, index in [("project", 2), ("environment", 2), ("progress", 1), ("next_step", 0)]:
            self.assertEqual(data["candidates"][key][0]["index"], index)

    def test_intent_questions_negation_and_future_are_not_completed_work(self):
        for text in ["帮我确认是否已经部署成功？", "没有完成部署", "假设已经完成数据验证。", "请确认，服务已部署。",
                     "下一步检查是否已上线", "导出测试通过后发布", "等验证通过就开始下一轮", "完成了数据导出吗",
                     "检查已完成的任务", "预计明天部署成功", "Not deployed yet", "If tests passed, continue."]:
            self.assertFalse(analyse(text)["candidates"]["progress"], text)
        self.assertEqual(analyse("下一步检查是否已上线")["candidates"]["next_step"][0]["value"], "检查是否已上线")
        self.assertEqual(analyse("帮我优化记忆系统")["fill"], {"next_step": "帮我优化记忆系统"})
        self.assertFalse(analyse("这次部署成功了吗？")["fill"])

    def test_multiple_values_corrections_and_environment_ambiguity(self):
        data = analyse("订单筛选已完成，导出测试通过。")
        self.assertEqual(len(data["candidates"]["progress"]), 2)
        self.assertNotIn("progress", data["fill"])
        for texts in [("项目：甲项目", "项目：乙项目"), ("环境：测试区", "环境：预发区"),
                      ("测试环境和生产环境都要检查",), ("导出已完成", "导出仍然失败"),
                      ("之前的要求作废", "下一步：核对日期")]:
            result = analyse(*texts)
            self.assertTrue(result["warnings"])
            self.assertFalse(result["fill"])
        self.assertFalse(analyse("不要发布新版本")["candidates"]["next_step"])

    def test_resolved_failures_and_current_blockers(self):
        result = analyse("已修复登录失败问题。")
        self.assertEqual(result["fill"]["progress"], "已修复登录失败问题")
        self.assertFalse(result["candidates"]["blockers"])
        self.assertFalse(analyse("测试未发现异常")["candidates"]["blockers"])
        result = analyse("导出失败，网关超时")
        self.assertEqual(len(result["candidates"]["blockers"]), 2)
        self.assertNotIn("blockers", result["fill"])

    def test_inferred_names_truncation_and_manual_fallback(self):
        result = analyse("预约系统在测试环境已部署。")
        self.assertEqual(result["candidates"]["project"][0]["value"], "预约系统")
        self.assertNotIn("project", result["fill"])
        self.assertNotIn("environment", result["fill"])
        for text in ["项目：〔地址已隐藏〕", "环境：未知…", "下一步：下载〔地址已隐藏〕",
                     "导出已完成…", "这是另一条没有明确含义的记录。"]:
            self.assertFalse(any(analyse(text)["candidates"].values()), text)


class DraftSources(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.mem = self.root / "notes"
        self.mem.mkdir()
        self.source = dict(path=str(self.root), enabled=True)
        self.cfg = dict(memory_dir=str(self.mem), memory_index_file="MEMORY.md",
                        curator=dict(volatile_stale_days=30), harvest=dict(sources=dict(codex_sessions=self.source)))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: self.root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.project = dict(project="预约服务", environment="测试区", progress="人工核实的进展",
                            next_step="人工核实的下一步", confirmed=True)
        self.log = self.root / "rollout-example.jsonl"
        self.add("项目：预约服务，环境：测试区。")
        self.add("导出测试通过。", minute=1)
        self.add("下一步：检查导出格式。", minute=2)
        self.add("未选入草稿的其他输入。", minute=3)
        self.add("密码不应进入候选字段。", minute=4)
        self.add("另一天的记录。", days=2)
        self.add("另一个会话的记录。", other=True)
        all_items = list(sessions._entries("codex_sessions", self.source, set()))
        self.refs = {i["text"]: i["ref"] for _, i in all_items}
        self.selection = dict(session_source="codex_sessions",
                              session_refs=[self.refs[t] for t in ["导出测试通过。", "下一步：检查导出格式。"]])

    def add(self, text, minute=0, days=1, other=False):
        stamp = dt.datetime.combine(dt.date.today()-dt.timedelta(days=days), dt.time(12, minute))
        r = dict(type="event_msg", timestamp=int(stamp.timestamp()*1000),
                 payload=dict(type="user_message", message=text))
        with (self.root / "rollout-other.jsonl" if other else self.log).open("a", encoding="utf8") as f:
            f.write(json.dumps(r)+"\n")

    def test_preview_is_read_only_and_excludes_unselected_text(self):
        before = set(self.root.rglob("*"))
        data = drafts.preview(self.selection)
        self.assertEqual(data["items"][0]["text"], "下一步：检查导出格式。")
        self.assertEqual(data["candidates"]["progress"][0]["index"], 1)
        self.assertNotIn("未选入", str(data))
        self.assertNotIn("预约服务", str(data))
        self.assertFalse(any("密码" in t for t in self.refs))
        self.assertEqual(before, set(self.root.rglob("*")))

    def test_reject_mixed_dates_threads_sources_and_bad_references(self):
        a = self.selection["session_refs"][0]
        for refs in ([], a, [None], [a, a], [a, self.refs["另一个会话的记录。"]],
                     [a, self.refs["另一天的记录。"]], [a, "d"*64], [f"{i:064x}" for i in range(7)]):
            with self.assertRaises(ValueError):
                drafts.preview(dict(self.selection, session_refs=refs))
        for bad in (dict(session_ref=a), dict(session_source="unknown"), dict(session_source="zcode_db")):
            with self.assertRaises(ValueError):
                drafts.preview({**self.selection, **bad})

    def test_changed_source_or_disabled_source_blocks_submission(self):
        drafts.preview(self.selection)
        self.source["enabled"] = False
        with self.assertRaises(ValueError):
            projects.propose(dict(**self.project, **self.selection))
        self.source["enabled"] = True
        self.log.write_text("", encoding="utf8")
        with self.assertRaises(ValueError):
            projects.propose(dict(**self.project, **self.selection))
        self.assertFalse(list(review.all_proposals()))

    def test_proposal_reloads_evidence_and_only_approved_fields_enter_note(self):
        data = dict(**self.project, **self.selection, evidence=["伪造证据"], items=[{"text": "其他内容"}])
        with self.assertRaises(ValueError):
            projects.propose(dict(data, confirmed=False))
        saved = projects.propose(data)
        p = review.find_proposal(saved["id"])[1]
        self.assertEqual(p["evidence"], ["导出测试通过。", "下一步：检查导出格式。"])
        self.assertEqual([e["evidence_index"] for e in p["source_refs"]], [0, 1])
        self.assertFalse(list(self.mem.glob("*.md")))
        review.decide(saved["id"], "approve", review.preview(p)["version"])
        note = next(self.mem.glob("work-*.md")).read_text("utf8")
        self.assertIn("人工核实的进展", note)
        for word in ("伪造", "未选入", "导出测试通过", "检查导出格式"):
            self.assertNotIn(word, note)
