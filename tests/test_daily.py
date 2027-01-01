"""用合成会话和临时审批库检查按日回看、环境隔离与接续前的二次核实。"""
import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import apply_review as review
import recall
from lib import config, daily, incidents, projects, ratings, sessions, vault


class DailyTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.mem = self.root / "notes"
        self.mem.mkdir()
        self.source = dict(path=str(self.root), enabled=True)
        self.cfg = dict(memory_dir=str(self.mem), memory_index_file="MEMORY.md",
                        curator=dict(volatile_stale_days=30),
                        harvest=dict(sources=dict(codex_sessions=self.source)))
        stack.enter_context(patch.object(config, "load", return_value=self.cfg))
        stack.enter_context(patch.object(config, "path", side_effect=lambda p: self.root / p))
        stack.enter_context(patch.object(review, "reindex", return_value=True))
        self.today = dt.date.today()
        self.noon = dt.datetime.combine(self.today, dt.time(12))
        self.project = dict(project="预约服务", environment="测试区", progress="测试已通过",
                            next_step="检查下一批数据", blockers="导出 HTTP 504", confirmed=True)

    def write(self, text, days=0, thread="one", minute=0):
        stamp = self.noon - dt.timedelta(days=days) + dt.timedelta(minutes=minute)
        row = dict(type="event_msg", timestamp=int(stamp.timestamp()*1000),
                   payload=dict(type="user_message", message=text))
        with (self.root / f"rollout-{thread}.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps(row) + "\n")

    def query(self, **data):
        with patch("lib.sessions.time.time", return_value=self.noon.timestamp()+1):
            return sessions.query(data)

    @staticmethod
    def approve(result):
        p = review.find_proposal(result["id"])[1]
        review.decide(p["id"], "approve", review.preview(p)["version"])

    def add(self, **changes):
        self.approve(projects.propose({**self.project, **changes}))

    def test_workspace_exact_binding_and_hold(self):
        import work_context as ctx
        self.add()
        ctx.link(self.root, "预约服务", "测试区")
        self.assertIn("测试已通过", ctx.resume(self.root)["text"])
        with patch.object(ctx, "repository", return_value=[]):
            self.assertEqual(ctx.resume(self.mem)["status"], "unbound")
            with self.assertRaises(ValueError):
                ctx.link(self.root, "预约服务", "其他")
            card = daily.board()["ready"][0]
            projects.propose({**self.project, "version": card["version"], "progress": "正在复查"})
            held = ctx.resume(self.root)
            self.assertEqual(held["status"], "held")
            self.assertNotIn("测试已通过", held["text"])
            ctx.link(self.root)
            self.assertEqual(ctx.resume(self.root)["status"], "unbound")

    def test_commit_hint_filters(self):
        import work_context as ctx
        with patch.object(ctx.subprocess, "run") as run:
            run.return_value.stdout = b"ac82bec\t2026-12-17\tsecret example\n"
            self.assertEqual(ctx.repository(self.root)[0]["title"], "")

    def test_cross_source_day_groups_and_scope(self):
        from lib import journal
        self.add()
        self.source["enabled"] = True
        self.cfg["harvest"]["sources"]["zcode_db"] = self.source
        def records(src, *args):
            for day, text in [(1,"预约服务 测试区 复查"),(2,"预约服务 生产区 复查")]:
                yield "shared", dict(time=str(self.today-dt.timedelta(days=day))+" 08:00", text=text,
                                     ts=100-day, ref="a"*64)
        with patch.object(sessions, "_entries", side_effect=records):
            data = journal.timeline(dict(q="预约服务 复查"))
            self.assertEqual((data["total"], data["sources"]), (4, 2))
            self.assertEqual(len({r["thread"] for r in data["events"]}), 2)
            target = data["profiles"][0]["file"]
            scoped = journal.timeline(dict(file=target))
            self.assertEqual([r["kind"] for r in scoped["events"]], ["approved","hint","hint"])
            self.assertNotIn("生产区", str(scoped))
            self.assertEqual(journal.timeline(dict(q="无关内容"))["total"], 0)
            with self.assertRaises(ValueError):
                journal.timeline(dict(file="unknown"))

    def test_timeline_partial_results(self):
        from lib import journal
        with patch.object(sessions, "_entries", side_effect=OSError):
            self.assertEqual(journal.timeline({})["issues"], ["Codex"])
        with self.assertRaises(ValueError):
            journal.timeline(dict(page=False))

    def test_digest_approved_progress_only(self):
        from lib import digests
        self.write("明天要做一个没有核实的需求", days=1)
        self.add()
        result = digests.preview(dict(weekly=True))
        self.assertIn("测试已通过", result["text"])
        self.assertIn("检查下一批数据", result["text"])
        self.assertNotIn("没有核实", result["text"])
        self.assertEqual(result["count"], 1)
        prior = digests.preview(dict(date=str(self.today-dt.timedelta(days=1))))
        self.assertEqual((prior["count"],prior["total"]), (0,1))
        self.assertNotIn("测试已通过", prior["text"])
        with self.assertRaises(ValueError):
            digests.preview(dict(date=str(self.today+dt.timedelta(days=1))))
        projects.propose({**self.project, "progress":"等待确认新的结果", "version": daily.board()["ready"][0]["version"]})
        self.assertEqual(digests.preview({})["excluded"], 1)

    def test_digest_scheduler_local_only(self):
        from lib import digests
        self.add()
        out = config.reports_dir() / "work"
        digests.scheduled(self.noon)
        self.assertFalse((out/f"day-{self.today}.txt").exists())
        digests.scheduled(self.noon.replace(hour=18))
        self.assertIn("测试已通过", (out/f"day-{self.today}.txt").read_text("utf8"))
        self.assertEqual(len(list(out.glob("week-*.txt"))), 1)
        with patch.object(vault, "atomic_write") as save:
            digests.scheduled(self.noon.replace(hour=19))
            save.assert_not_called()

    def test_decision_history_and_change_ack(self):
        from lib import journal
        self.add(decision="离线运行", rationale="不依赖网络", alternatives="远端服务", settings="batch=8")
        c = daily.board()["ready"][0]
        self.assertIn("不依赖网络", daily.handoff(c["key"])["text"])
        change = dict(**self.project, version=c["version"], settings="Batch=16",
                      decision="本机服务", rationale="节省加载时间")
        preview = projects.propose(change)
        self.assertEqual(len(preview["changes"]), 4)
        self.assertFalse(projects._pending())
        changed = projects.propose(dict(change, settings="batch=24", ack_changes=preview["key"]))
        self.assertNotEqual(changed["key"], preview["key"])
        self.approve(projects.propose(dict(change, ack_changes=preview["key"])))
        rows = journal.decisions()["rows"]
        self.assertEqual([r["active"] for r in rows], [True, False])
        self.assertEqual(rows[1]["alternatives"], "远端服务")

    def test_ambiguous_settings_and_old_client(self):
        with self.assertRaises(ValueError):
            self.add(settings="port=123，PORT=456")
        with self.assertRaises(ValueError):
            self.add(decision="方案一")
        self.add(decision="本地", rationale="离线")
        self.add(version=daily.board()["ready"][0]["version"], progress="通过验收")
        self.assertEqual(daily.board()["ready"][0]["decision"], "本地")

    def test_local_backup_and_rebind(self):
        from lib import backups
        self.cfg["basic_memory_project"] = "demo"
        self.add()
        c = daily.board()["ready"][0]
        ratings.update(dict(file=c["file"], previous="", value="preferred", version=c["version"]))
        archive = backups.create()
        self.assertEqual(archive["proposals"], 1)
        path = config.state_dir()/"backups"/archive["name"]
        dest = self.root/"duplicate"
        backups.restore(path, dest)
        cfg = json.loads((dest/"config.json").read_text("utf8"))
        self.assertTrue(all(not opt["enabled"] for opt in cfg["harvest"]["sources"].values()))
        self.assertEqual((dest/"memory"/c["file"]).read_bytes(), (self.mem/c["file"]).read_bytes())
        with patch.object(config, "path", side_effect=lambda p:dest/p), patch.object(config,"load",return_value=cfg):
            self.assertEqual(daily.board()["ready"][0]["version"], c["version"])
            self.assertEqual(projects.list_profiles()["cards"][0]["rating"], "preferred")
        with self.assertRaises(ValueError):
            backups.restore(path, dest)
        self.assertEqual(len(daily.board()["ready"]), 1)

    def test_backup_rejects_missing_confirmation_and_tampering(self):
        from lib import backups
        import zipfile
        for action in ("create","restore"):
            with self.assertRaises(ValueError):
                backups.handle(dict(action=action))
        self.add()
        name = backups.create()["name"]
        path = config.state_dir()/"backups"/name
        with zipfile.ZipFile(path) as z:
            self.assertNotIn("config.json", z.namelist())
            self.assertFalse(any(p.startswith("web/") for p in z.namelist()))
        with self.assertRaises(ValueError):
            backups.handle(dict(action="verify",name="../"+name))
        for i,extra in enumerate(("memory/extra.md","../outside.md","memory/CON.md",
                                  "memory/a.md:stream","lib/new.py","memory/../web/evil.js")):
            test = self.root/f"bad{i}.zip"
            test.write_bytes(path.read_bytes())
            with zipfile.ZipFile(test, "a") as z:
                z.writestr(extra, b"unexpected")
            with self.assertRaises(ValueError):
                backups.restore(test, self.root/"new")
            self.assertFalse((self.root/"new").exists())

    def test_backup_validation_and_listing(self):
        from lib import backups
        self.add()
        r = backups.handle(dict(action="create", confirmed=True))
        self.assertEqual(backups.handle(dict(action="list"))["rows"][0]["name"], r["name"])
        self.assertEqual(backups.handle(dict(action="verify",name=r["name"])),r)
        out = backups.handle(dict(action="restore",name=r["name"],confirmed=True))
        self.assertTrue((Path(out["directory"])/"dashboard.py").exists())

    def test_scope_name_boundaries(self):
        from lib import journal
        for text in ("预约服务2 测试区", "预约服务 测试区B", "新预约服务 测试区", "预约服务-2 测试区"):
            self.assertFalse(journal.in_scope(text, self.project))
        self.assertTrue(journal.in_scope("项目：预约服务，环境：测试区。", self.project))
        self.assertFalse(journal.in_scope("alpha", dict(project="alpha", environment="alpha")))

    def test_progress_and_decision_deduplication(self):
        from lib import journal, digests
        self.add(decision="本机", rationale="离线", progress="完成导出")
        self.add(version=daily.board()["ready"][0]["version"], progress="完成导出\n通过计数检查")
        w = digests.preview(dict(weekly=True))
        for line in ("完成导出", "通过计数检查"):
            self.assertEqual(w["text"].count(line), 1)
        rows = journal.decisions()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["active"])
        self.add(environment="另一环境", decision="本机", rationale="离线")
        self.assertEqual(len(journal.decisions()["rows"]), 2)

    def test_recognition_is_only_a_hint(self):
        from lib import organize
        self.add()
        self.write("项目：预约服务，环境：测试区", days=1)
        self.write("项目：其他平台，环境：测试区", days=2)
        self.write("项目：预约服务，环境：生产区", days=3)
        self.write("项目：预约服务，环境：测试区", days=3, minute=10)
        d = organize.suggest()
        self.assertEqual([r["kind"] for r in d["rows"]],["match","new","ambiguous"])
        self.assertNotIn("file", d["rows"][-1])
        self.assertFalse(projects._pending())
        self.assertEqual(len(daily.board()["ready"]),1)

    def test_demote_without_forgetting(self):
        from lib import layers
        old = self.today-dt.timedelta(days=32)
        files = ["old.md","gone.md","fresh.md"]
        for name,status in zip(files,["volatile","archived","active"]):
            (self.mem/name).write_text(f"---\nstatus: {status}\nlast_verified: {old}\n---\n# Example", encoding="utf8")
        rows = [dict(file=f) for f in files]
        self.assertEqual([r["file"] for r in layers.prioritize(rows)], ["fresh.md","old.md","gone.md"])
        self.assertIn("过期", rows[0]["age_notice"])
        self.assertEqual({r["tier"] for r in layers.inventory()["rows"]}, {0,1,2})
        self.assertEqual(len(list(self.mem.iterdir())), 3)
        self.assertEqual(layers.classify(dict(incident_profile=1), self.today,30)["layer"],"经验")
        self.assertEqual(layers.classify(dict(type="user"), self.today,30)["layer"],"偏好")

    def test_repeated_preference_needs_approval_and_can_be_revoked(self):
        from lib import preferences
        self.write("请用中文回答我", days=1)
        self.write("请用中文回答我", days=2)
        self.write("不要用中文回答", days=3)
        row = preferences.suggestions()["rows"][0]
        self.assertEqual((row["key"],row["count"]), ("language",2))
        change = dict(key="language",value="先用中文解释",confirmed=True,version="",active=True)
        p = preferences.propose(change)
        self.assertFalse(any(r["usable"] for r in preferences.records()))
        self.approve(p)
        current = next(r for r in preferences.records() if r["usable"])
        self.assertNotIn("请用中文回答我", (self.mem/current["file"]).read_text("utf8"))
        with self.assertRaises(ValueError):
            preferences.propose(change)
        self.approve(preferences.propose(dict(change,active=False,version=current["version"])))
        self.assertFalse(any(r["usable"] for r in preferences.records()))

    def test_preference_safety_and_edits(self):
        from lib import preferences
        data = dict(key="local",value="优先在本地完成",confirmed=True,version="",active=True)
        for update in (dict(value="密码：演示"),dict(key="../local"),dict(confirmed=False)):
            with self.assertRaises(ValueError):
                preferences.propose(dict(data,**update))
        self.approve(preferences.propose(data))
        row = next(r for r in preferences.records() if r["usable"])
        self.approve(preferences.propose(dict(data,version=row["version"],value="仅在本机做整理")))
        path = self.mem/row["file"]
        path.write_bytes(path.read_bytes()+b"\n")
        self.assertFalse(any(r["usable"] for r in preferences.records()))

    def test_peers_share_only_one_approved_environment(self):
        import work_context as ctx
        from lib import preferences
        self.add()
        self.add(environment="其他环境", progress="不应自动带出")
        current = next(c for c in daily.board()["ready"] if c["environment"]=="测试区")
        key = current["file"]
        self.approve(preferences.propose(dict(key="local",value="使用本机演示",confirmed=True,active=True,version="")))
        results = [ctx.shared(a,key) for a in ctx.ASSISTANTS]
        self.assertEqual(len({r["fingerprint"] for r in results}),1)
        for row in results:
            self.assertNotIn("使用本机演示",row["text"])
            self.assertNotIn("不应自动带出",row["text"])
        share = ctx.bridge(dict(action="handover",assistant="codex",profile=key,preferences=True))
        self.assertIn("--include-preferences",share["command"])
        self.assertIn("使用本机演示",share["text"])
        with self.assertRaises(ValueError):
            ctx.shared("unknown", key)
        projects.propose(dict(self.project,progress="等待批准",version=current["version"]))
        with self.assertRaises(ValueError):
            ctx.shared("opencode", key)

    def test_quality_and_weekly_counts_exclude_text(self):
        from lib import quality
        self.add()
        for k in ("alpha","beta"):
            (self.mem/f"{k}.md").write_text(f"# {k}\n这是一段待核对的完全相同的测试正文和双链 [[不存在的条目]]",encoding="utf8")
        findings = quality.report()["summary"]["counts"]
        self.assertEqual(findings["内容重复"], 1)
        self.assertEqual(findings["链接待核实"], 2)
        self.assertEqual(findings["未解决阻碍"], 1)
        quality.snapshot()
        with patch.object(vault, "write_json") as save:
            quality.snapshot()
            save.assert_not_called()
        content = next(config.reports_dir().glob("quality-*.json")).read_text("utf8")
        for secret in ("预约服务","alpha","测试正文","不存在的条目"):
            self.assertNotIn(secret,content)
        self.assertFalse(projects._pending())

    def test_network_environment_and_provenance(self):
        from lib import relations
        self.add(decision="Python 批量导出", rationale="本地处理")
        for env in ["测试区", "生产区"]:
            self.approve(incidents.propose(dict(project="预约服务",environment=env,title=env+"超时",
                symptom="HTTP 504", conditions="导出", solution="重新排队",verification="核实计数",confirmed=True)))
        graph = relations.network()
        edges = graph["edges"]
        self.assertEqual(sum(e["kind"]=="同环境经验" for e in edges),1)
        self.assertIn("tech:Python", [n["id"] for n in graph["nodes"]])
        self.assertIn("采用", [e["kind"] for e in edges])
        self.assertIn("待解决", [e["kind"] for e in edges])
        current = daily.board()["ready"][0]
        projects.propose(dict(self.project,version=current["version"],progress="下一版本"))
        self.assertNotIn(current["file"],[n["id"] for n in relations.network()["nodes"]])

    def test_network_skips_ambiguous_links_and_unknown_technologies(self):
        from lib import relations, catalog
        for name in ("a","b"):
            (self.mem/(name+".md")).write_text("# 同名\n正文",encoding="utf8")
        (self.mem/"ref.md").write_text("# 入口\n[[同名]] [[a.md]] github",encoding="utf8")
        graph = relations.network()
        self.assertEqual({e["b"] for e in graph["edges"]},{"a.md","tech:GitHub"})
        self.assertEqual(next(n for n in catalog.load_memories()[0] if n["file"]=="ref.md")["targets"],["a.md"])

    def test_local_day_precedes_dedup_and_thread_filter(self):
        self.write("重新检查导出任务", days=1, minute=719)
        self.write("重新检查导出任务", minute=-720)
        self.write("只在今天出现的排障问题")
        self.write("重新检查另一个项目", days=1, thread="two")
        result = self.query(day="previous")
        self.assertEqual(result["day"], (self.today-dt.timedelta(days=1)).isoformat())
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["sources"][0]["count"], 2)
        self.assertEqual([d["count"] for d in result["dates"]], [1, 2])
        card = result["cards"][0]
        self.assertTrue(card["items"][0]["time"].endswith("23:59"))
        one = self.query(day=result["day"], source=card["source"], thread=card["thread"])
        self.assertEqual([m["text"] for m in one["items"]], ["重新检查导出任务"])
        now = self.query(day=result["today"], source=card["source"], thread=card["thread"])
        self.assertEqual(now["total"], 2)
        self.assertTrue(now["items"][-1]["time"].endswith("00:00"))
        self.assertEqual(self.query()["total"], 2)

    def test_previous_active_day_skips_gap_and_sensitive_only_days(self):
        self.write("请检查导出任务", days=3)
        self.write("密码和口令相关内容", days=1)
        self.write("继续优化", days=2)
        self.write("今天需要核对样本")
        self.write("未来的无效会话", days=-1)
        result = self.query(day="previous")
        self.assertEqual(result["day"], (self.today-dt.timedelta(days=3)).isoformat())
        self.assertEqual(self.query(day=result["yesterday"])["total"], 0)
        self.assertNotIn("口令", json.dumps(result, ensure_ascii=False))
        self.assertEqual(result["cards"][0]["items"][0]["text"], "请检查导出任务")

    def test_today_fallback_dates_and_disabled_source(self):
        self.write("今天的验证记录")
        self.assertEqual(self.query(day="previous")["day"], self.today.isoformat())
        self.source["enabled"] = False
        with patch.object(sessions, "_scan", side_effect=AssertionError):
            self.assertEqual(self.query(day="previous")["total"], 0)
        for bad in (True, {}, "", "2026-01-99", (self.today+dt.timedelta(days=1)).isoformat(),
                    (self.today-dt.timedelta(days=30)).isoformat()):
            with self.assertRaises(ValueError):
                self.query(day=bad)

    def test_date_paging_never_includes_other_days(self):
        for n in range(15):
            self.write(f"导出验证结果第 {n} 项", days=1, thread=str(n))
        self.write("本日的其他内容", thread="today")
        result = self.query(day="previous", page=2)
        self.assertEqual(result["total"], 15)
        self.assertEqual(len(result["cards"]), 3)
        self.assertNotIn("本日的其他内容", json.dumps(result, ensure_ascii=False))

    def test_priorities_scoped_handoff_and_limited_incident_details(self):
        self.add(environment="A", progress="其他环境的结论", blockers="")
        self.add(settings="额外实验参数")
        for env in ["A", "测试区"]:
            self.approve(incidents.propose(dict(project="预约服务", environment=env, title=env+"导出异常",
                                                symptom="HTTP 504", conditions="批量导出", solution="模拟处理步骤",
                                                verification="总数一致", confirmed=True)))
        data = daily.board()
        self.assertEqual(data["blocked"], 1)
        card, other = data["ready"]
        self.assertEqual(card["environment"], "测试区")
        self.assertFalse(other["incidents"])
        output = daily.handoff(card["key"])["text"]
        self.assertIn("测试区导出异常", output)
        for token in ("模拟处理步骤", "A导出异常", "其他环境的结论", "额外实验参数"):
            self.assertNotIn(token, output)
        case = card["incidents"][0]
        ratings.update(dict(file=case["file"], version=case["version"], value="review", previous=""))
        with self.assertRaises(ValueError):
            daily.handoff(card["key"])

    def test_pending_and_changed_approval_block_old_handoff(self):
        self.add()
        card = daily.board()["ready"][0]
        pending = projects.propose(dict(**self.project, version=card["version"], settings="新参数"))
        data = daily.board()
        self.assertFalse(data["ready"])
        self.assertTrue(data["held"][0]["pending"])
        self.assertNotIn("测试已通过", str(data))
        with self.assertRaises(ValueError):
            daily.handoff(card["key"])
        self.approve(pending)
        self.assertEqual(len(daily.board()["ready"]), 1)
        with self.assertRaises(ValueError):
            daily.handoff(card["key"])

    def test_unapproved_external_edit_and_archive(self):
        self.add()
        path = self.mem / daily.board()["ready"][0]["file"]
        raw = path.read_bytes()
        path.write_bytes(raw.replace("测试已通过".encode(), "擅自修改".encode()))
        data = daily.board()
        self.assertFalse(data["ready"])
        self.assertEqual(len(data["held"]), 1)
        self.assertNotIn("擅自修改", str(data))
        path.write_bytes(raw.replace(b"status: volatile", b"status: archived"))
        self.assertFalse(daily.board()["held"])
        self.assertFalse(daily.board()["ready"])

    def test_expired_rated_and_midnight_guard(self):
        self.add()
        card = daily.board()["ready"][0]
        with patch("lib.daily.dt.date", wraps=dt.date) as clock:
            clock.today.return_value = self.today + dt.timedelta(days=1)
            with self.assertRaises(ValueError):
                daily.handoff(card["key"])
            clock.today.return_value = self.today + dt.timedelta(days=31)
            self.assertFalse(daily.board()["ready"])
        ratings.update(dict(file=card["file"], version=card["version"], value="review", previous=""))
        self.assertNotIn("测试已通过", str(daily.board()))
        self.assertEqual(daily.board()["held"][0]["reason"], "手动待复核")

    def test_cli_is_read_only_and_does_not_emit_raw_sessions(self):
        self.write("只作为会话线索的测试问题", days=1)
        before = set(self.root.rglob("*"))
        out = io.StringIO()
        with (patch("sys.argv", ["recall.py", "--today", "--json"]),
              contextlib.redirect_stdout(out), patch.object(recall.monitor, "track_search") as log):
            recall.main()
            log.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["activity"]["total"], 1)
        self.assertNotIn("只作为会话线索", out.getvalue())
        self.assertEqual(before, set(self.root.rglob("*")))
        with (patch("sys.argv", ["recall.py", "--today", "--sessions"]),
              contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit)):
            recall.main()
