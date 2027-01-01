"""用临时记忆库验证版本标记，普通检索反馈和体检互相独立。"""
import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import apply_review as review
import dashboard
import recall
from lib import config, incidents, lifecycle, monitor, projects, ratings, vault


class RatingsTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.mem = root / "notes"
        self.mem.mkdir()
        self.cfg = dict(memory_dir=str(self.mem), memory_index_file="MEMORY.md", basic_memory_project="demo",
                        curator=dict(volatile_stale_days=30))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.files = ["alpha.md", "beta.md", "gamma.md"]
        for name in self.files:
            (self.mem / name).write_text("# 示例\n\n共同的排障要点", encoding="utf-8")
        self.rows = [dict(file=name, score=8, fields=[]) for name in self.files]
        self.db = root / "state" / "note-ratings.json"

    def change(self, name, value, previous=""):
        return ratings.update(dict(file=name, value=value, previous=previous,
                                   version=vault.digest((self.mem / name).read_bytes())))

    @staticmethod
    def approve(result):
        p = review.find_proposal(result["id"])[1]
        review.decide(p["id"], "approve", review.preview(p)["version"])

    def test_flags_do_not_edit_notes_or_store_file_names(self):
        self.assertEqual(ratings.order(self.rows), self.rows)
        self.assertFalse(self.db.exists())
        name = self.files[0]
        raw = (self.mem / name).read_bytes()
        self.change(name, "review")
        self.assertEqual((self.mem / name).read_bytes(), raw)
        data = self.db.read_text("utf8")
        for secret in [name, "排障", self.cfg["memory_dir"], "demo"]:
            self.assertNotIn(secret, data)
        self.assertEqual(ratings.detail(name, lifecycle.note(name))["rating"], "review")
        self.assertEqual(ratings.annotate(self.rows)["review"], 1)
        self.change(name, "", "review")
        self.assertEqual(json.loads(self.db.read_text("utf8")), {})
        self.assertEqual(ratings.annotate(self.rows)["review"], 0)
        self.assertNotIn("rating", self.rows[0])

    def test_concurrent_change_and_stale_version(self):
        name = self.files[0]
        initial = lifecycle.note(name)
        self.change(name, "preferred")
        with self.assertRaises(ValueError):
            self.change(name, "review")
        self.change(name, "review", "preferred")
        (self.mem / name).write_text("# 新版本", encoding="utf8")
        with self.assertRaises(ValueError):
            ratings.update(dict(file=name, value="", previous="review", version=initial["version"]))
        self.assertEqual(ratings.annotate(self.rows)["review"], 0)
        self.change(name, "preferred")
        self.assertEqual(ratings.annotate(self.rows)["preferred"], 1)

    def test_scope_path_and_value_validation(self):
        self.change(self.files[0], "review")
        self.cfg["basic_memory_project"] = "separate"
        self.assertEqual(ratings.annotate(self.rows)["review"], 0)
        self.cfg["basic_memory_project"] = "demo"
        self.assertEqual(ratings.annotate(self.rows)["review"], 1)
        for name in ["MEMORY.md", "../alpha.md", str(self.mem / self.files[0]), None, "missing.md"]:
            with self.assertRaises(ValueError):
                ratings.update(dict(file=name, value="review", previous="", version="test"))
        for value in ("opened", "irrelevant", None, {}, 1):
            with self.assertRaises(ValueError):
                self.change(self.files[0], value, "review")

    def test_stable_reordering_and_no_extra_candidates(self):
        a, b, c = self.files
        self.change(c, "preferred")
        self.assertEqual([r["file"] for r in ratings.order(self.rows)], [c, a, b])
        self.rows[0]["score"] = 9
        self.assertEqual([r["file"] for r in ratings.order(self.rows)], [a, c, b])
        self.change(a, "review")
        self.assertEqual([r["file"] for r in ratings.order(self.rows)], [c, b, a])
        self.assertEqual([r["file"] for r in ratings.order(self.rows[:2])], [b, a])
        self.assertEqual(self.rows[0]["score"], 9)
        self.assertEqual(ratings.order([]), [])

    def test_search_feedback_is_query_only_and_cli_uses_same_order(self):
        q = "排障要点"
        result = dashboard.api_search(dict(q=q, trace=True))
        original = [r["file"] for r in result["rows"]]
        self.assertEqual(len(original), 3)
        monitor.feedback(result["event"], 0, "irrelevant")
        # 显式反馈只改变同一问题的排名，不产生记忆版本标记，撤销后恢复。
        learned = dashboard.api_search(dict(q=q))
        self.assertEqual(original[1:]+original[:1], [r["file"] for r in learned])
        self.assertEqual(learned[-1]["learned"], "irrelevant")
        self.assertFalse(any(r.get("rating") for r in learned))
        monitor.feedback(result["event"], 0, "clear")
        self.assertEqual(original, [r["file"] for r in dashboard.api_search(dict(q=q))])
        self.change(original[0], "review")
        found = dashboard.api_search(dict(q=q))
        self.assertEqual(found[-1]["rating"], "review")
        out = io.StringIO()
        with (patch("sys.argv", ["recall.py", "--mode", "lexical", "--no-log", "-k", "1", q]),
              contextlib.redirect_stdout(out)):
            recall.main()
        self.assertIn(found[0]["file"], out.getvalue())
        self.assertNotIn(original[0], out.getvalue())
        self.assertEqual(len(monitor.fetch("search", 7)), 1)

    def test_expiry_blocks_priority_but_allows_clearing(self):
        name = self.files[-1]
        p = self.mem / name
        today = dt.date.today()
        p.write_text(f"---\nstatus: volatile\nlast_verified: {today}\n---\n# 临时记录", encoding="utf8")
        self.change(name, "preferred")
        with patch("lib.ratings.dt.date", wraps=dt.date) as clock:
            clock.today.return_value = today + dt.timedelta(days=31)
            self.assertEqual(ratings.order(self.rows)[-1]["file"], name)
            self.change(name, "", "preferred")
            with self.assertRaises(ValueError):
                self.change(name, "preferred")
        p.write_text("---\nstatus: archived\n---\n# 存档", encoding="utf8")
        with self.assertRaises(ValueError):
            self.change(name, "preferred")

    def seed(self):
        pair = dict(project="示例", environment="测试区", confirmed=True)
        for name in ("导出甲", "导出乙"):
            self.approve(incidents.propose(dict(**pair, title=name, symptom="HTTP 504", conditions="测试环境",
                                                 solution="小批量重试", verification="核对总数一致")))
        self.approve(projects.propose(dict(**pair, progress="已复现", blockers="HTTP 504", next_step="核对环境")))
        return incidents.suggest("示例", "测试区", "HTTP 504")

    def test_incident_rating_respects_approval_scope_and_summary(self):
        a, b = self.seed()
        self.change(b["file"], "preferred")
        self.assertEqual(projects.brief("示例", "测试区")["incidents"][0]["file"], b["file"])
        self.assertFalse(incidents.suggest("示例", "其他", "HTTP 504"))
        self.assertFalse(incidents.suggest("示例", "测试区", "HTTP 502"))
        self.change(b["file"], "review", "preferred")
        self.assertEqual([c["file"] for c in projects.list_profiles()["cards"][0]["incidents"]], [a["file"]])
        self.assertNotIn(b["title"], projects.brief("示例", "测试区")["text"])
        self.change(b["file"], "", "review")
        self.assertEqual(len(incidents.suggest("示例", "测试区", "HTTP 504")), 2)

    def test_flagged_project_stops_brief_and_prompts_until_cleared(self):
        self.seed()
        name = projects.filename("示例", "测试区")
        self.change(name, "review")
        self.assertNotIn("incidents", projects.list_profiles()["cards"][0])
        with self.assertRaises(ValueError):
            projects.brief("示例", "测试区")
        self.change(name, "", "review")
        self.assertEqual(len(projects.brief("示例", "测试区")["incidents"]), 2)

    def test_corruption_does_not_overwrite_or_silently_resume_prompts(self):
        self.seed()
        for bad in ("{", "[]", '{"invalid": "preferred"}'):
            self.db.write_text(bad, encoding="utf8")
            self.assertTrue(ratings.annotate(self.rows)["unavailable"])
            self.assertEqual([r["file"] for r in ratings.order(self.rows)], self.files)
            self.assertFalse(incidents.suggest("示例", "测试区", "HTTP 504"))
            with self.assertRaises(ValueError):
                self.change(self.files[0], "review")
            self.assertEqual(self.db.read_text("utf8"), bad)
