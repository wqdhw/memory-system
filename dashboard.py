"""本机记忆工作台。仅回环地址，写入由 apply_review 统一处理。"""
import datetime as dt
import errno
import json
import os
import re
import secrets
import socket
import sqlite3
import time
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import frontmatter
from filelock import FileLock

import apply_review as review
import work_context
from lib import config, vault, monitor, index_health, semantic, hybrid, benchmark, lifecycle, sessions, projects, experiments, incidents
from lib import backups, daily, digests, drafts, journal, layers, organize, ratings
from lib.retrieval import identifiers
from lib.catalog import heading, load_memories, search

PORT = 8390
WEB = Path(__file__).with_name("web")
TOKEN = secrets.token_urlsafe(32)
HEALTH_LOCK = threading.Lock()
LATEST = None


class DashboardServer(ThreadingHTTPServer):
    """Windows 上默认的 SO_REUSEADDR 允许多个进程同时接收同一端口的请求。"""
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def db_counts():
    return index_health.inspect_index()


def observations():
    memories, _ = load_memories()
    try:
        history = monitor.health_history()
        traces = monitor.trace_summary(memories)
        state = semantic.status()
        comparison = benchmark.latest(state)
    except (OSError,sqlite3.Error):
        raise ValueError("本机观测记录暂不可用，检索与记忆库仍可使用")
    return dict(db=db_counts(), history=history, traces=traces, ratings=ratings.annotate(memories), checking=HEALTH_LOCK.locked(),
                semantic=state, comparison=comparison)


def api_search(data):
    query = str(data["q"]).strip()[:256]
    start = time.perf_counter()
    rows, mode, warning = hybrid.run(query, data.get("mode", "lexical"))
    rows = layers.prioritize(ratings.order(monitor.adaptive(query, rows)))
    elapsed = round((time.perf_counter()-start)*1000,2)
    event = monitor.track_search(rows, "web", elapsed, mode, bool(warning), query=query) if query and data.get("trace") else None
    if data.get("trace"):
        return dict(rows=rows,event=event,ms=elapsed,has_id=bool(identifiers(query)),
                    mode=mode,warning=warning)
    return rows


def inbox_summary():
    rows = []
    for _, p in review.all_proposals(history=True):
        files = [Path(f).name for f in p.get("target_files") or [] if isinstance(f, str)]
        title = heading(str(p.get("proposed_content") or "")) or " + ".join(Path(f).stem for f in files)
        rows.append(dict(id=p["id"], title=title or p["id"], kind=p.get("kind"), status=p.get("status"),
                         reason=str(p.get("reason") or ""), source=p.get("source", ""), files=files,
                         at=p.get("applied_at") or p.get("rejected_at") or p.get("created_at", "")))
    rows.sort(key=lambda r: str(r["at"]), reverse=True)
    pending = [r for r in rows if r["status"] == "pending"]
    applied = [r for r in rows if r["status"] == "applied"]
    rejected = sum(r["status"] == "rejected" for r in rows)
    count = len(applied) + rejected
    return dict(rows=rows, pending=pending, pending_n=len(pending), applied=len(applied), rejected=rejected,
                applied_log=applied[:8], accept_rate=round(len(applied)*100/count) if count else None)


def last_runs():
    runs = {"curator": None, "harvest": None}
    log = config.path("reports/scheduler.log")
    if log.exists():
        with log.open("rb") as f:
            f.seek(max(0, log.stat().st_size - 512 * 1024))
            for line in f:
                match = re.match(rb"--- (curator|harvest) exit (-?\d+) at (.+?) ---", line.strip())
                if match:
                    stamp = match[3].decode("ascii", "ignore")
                    date = re.search(r"(\d{4})[/-](\d+)[/-](\d+).*?(\d+:\d{2}:\d{2})", stamp)
                    if date:
                        stamp = f"{date[1]}-{int(date[2]):02}-{int(date[3]):02} {date[4].zfill(8)}"
                    runs[match[1].decode()] = {"exit": match[2].decode(), "at": stamp.strip()}
    return runs


def last_reports():
    out = {}
    for kind in ("curator", "harvest"):
        files = sorted(config.path("reports").glob(f"*-{kind}.md"))
        if files:
            out[kind] = {"file": files[-1].name, "text": files[-1].read_text("utf-8", errors="replace")}
    return out


def api_stats():
    cfg = config.load(refresh=True)
    memories, skipped = load_memories()
    days = cfg["curator"]["volatile_stale_days"]
    statuses = dict(active=0, volatile=0, archived=0, other=0)
    for m in memories:
        statuses[m["status"] if m["status"] in statuses else "other"] += 1
    inbox = inbox_summary()
    attention = lifecycle.annotate(memories, inbox["rows"], days, dt.date.today())
    volatile = statuses["volatile"]
    fresh = sum(m["status"] == "volatile" and m["age"] is not None and 0 <= m["age"] <= days for m in memories)
    return dict(now=f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}", total=len(memories), skipped=skipped,
                statuses=statuses, memories=memories, ratings=ratings.annotate(memories), db=db_counts(), inbox=inbox,
                freshness=dict(**attention, fresh=fresh, volatile=volatile, days=days, ratio=round(fresh*100/volatile) if volatile else None),
                runs=last_runs(), reports=last_reports(), project=cfg["basic_memory_project"], token=TOKEN,
                health=LATEST, checking=HEALTH_LOCK.locked(),
                default_mode="hybrid" if semantic.index_path().is_file() else "lexical")


def capture(data):
    title, body, kind = (str(data.get(k) or "").strip() for k in ("title", "body", "type"))
    if not 1 <= len(title) <= 80 or not 1 <= len(body) <= 30000 or kind not in ("user", "environment", "project", "reference"):
        raise ValueError("请检查标题、正文长度和记忆类型")
    slug = re.sub(r"[^\w-]+", "-", title.lower()).strip("-")[:60]
    if not slug or "\n" in title or "\r" in title:
        raise ValueError("标题请使用单行文字")
    target = vault.note_path(slug + ".md")
    extra = sessions.evidence(data)
    origin = "sessions/" + sessions.SOURCES[data["session_source"]] if extra else "dashboard"
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        if target.exists() or any(target.name in row["files"] for row in inbox_summary()["pending"]):
            raise ValueError("已有同名记忆或提议，请换个标题")
        today = dt.date.today().isoformat()
        post = frontmatter.Post(f"# {title}\n\n{body}")
        post.metadata = dict(name=slug, title=title, description=body.splitlines()[0][:100],
                             metadata=dict(node_type="memory", type=kind, status="active", created=today,
                                           updated=today, origin=origin))
        if extra:
            post["metadata"]["local_only"] = True
        pid = "new-" + slug + "-" + secrets.token_hex(6)
        vault.write_json(config.inbox_dir("new-notes") / (pid + ".json"),
                         dict(id=pid, kind="new", status="pending", source=origin, created_at=today, **extra,
                              proposed_content=frontmatter.dumps(post, sort_keys=False), target_files=[str(target)],
                              reason=post["description"], detail={"op": "ADD"}))
    return {"id": pid, "message": "已存入收件箱，等待审批"}


def api_health():
    global LATEST
    if not config.path("eval_golden.json").exists():
        raise ValueError("请先在项目目录配置 eval_golden.json 评测题")
    if not HEALTH_LOCK.acquire(blocking=False):
        raise ValueError("体检正在运行，请稍后刷新")
    try:
        start = time.monotonic()
        cases = json.loads(config.path("eval_golden.json").read_text("utf-8-sig"))
        snapshot = db_counts()
        proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "lib.check"], cwd=WEB.parent,
                              env={**os.environ, "HF_HUB_OFFLINE":"1"}, capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode or not proc.stdout.strip():
            raise ValueError("体检失败，请检查评测文件和 Basic Memory 环境")
        result = json.loads(proc.stdout.splitlines()[-1])
        result["time"] = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
        elapsed = round(time.monotonic()-start,2)
        if cases != json.loads(config.path("eval_golden.json").read_text("utf-8-sig")):
            raise ValueError("体检过程中题集已变化，请重新运行")
        if snapshot.get("signature") != db_counts().get("signature"):
            raise ValueError("体检过程中语料或索引发生变化，请重新运行")
        result["seconds"] = elapsed
        result["index"] = snapshot.get("signature")
        try:
            monitor.save_health(result,cases,snapshot,elapsed)
        except (OSError,sqlite3.Error):
            result["warning"] = "本次成绩未能写入历史"
        LATEST = result
        return result
    finally:
        HEALTH_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def send_data(self, data, status=200, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        host = self.headers.get("Host", "").lower()
        port = self.server.server_port
        if (host not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or self.headers.get("Origin", f"http://{host}") != f"http://{host}"
                or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")):
            return self.send_data(dict(error="仅限本机同源访问"), 403)
        url = urlsplit(self.path)
        route = url.path
        params = parse_qs(url.query)
        if self.command == "POST":
            if (self.headers.get("X-Memory-Token") != TOKEN or
                    self.headers.get_content_type() != "application/json"):
                return self.send_data(dict(error="请刷新页面后再试"), 403)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 160000:
                return self.send_data(dict(error="请求大小无效"), 413)
            data = json.loads(self.rfile.read(size))
            if route == "/api/organize":
                return self.send_data(organize.handle(data))
            if route == "/api/backups":
                return self.send_data(backups.handle(data))
            if route == "/api/daily":
                if data.get("action") == "decisions":
                    return self.send_data(journal.decisions())
                if data.get("action") == "digest":
                    return self.send_data(dict(**digests.preview(data), failed=digests.failed))
                if data.get("action") == "timeline":
                    return self.send_data(journal.timeline(data))
                if data.get("action") == "repository":
                    return self.send_data(dict(rows=work_context.repository(config.path("."))))
                if data.get("action") == "board":
                    return self.send_data(daily.board())
                if data.get("action") == "handoff":
                    return self.send_data(daily.handoff(data.get("key")))
                raise ValueError("未知接续操作")
            if route == "/api/incidents":
                action = data.get("action")
                if action == "list":
                    return self.send_data(incidents.library())
                if action == "propose":
                    return self.send_data(incidents.propose(data))
                if action == "suggest":
                    return self.send_data(incidents.suggest(data.get("project"), data.get("environment"),
                                                            data.get("symptom")))
                raise ValueError("未知故障经验操作")
            if route == "/api/projects":
                action = data.get("action")
                if action == "list":
                    return self.send_data(projects.list_profiles())
                if action == "draft":
                    return self.send_data(drafts.preview(data))
                if action == "propose":
                    return self.send_data(projects.propose(data))
                if action == "calculate":
                    return self.send_data(experiments.compare(data.get("experiment")))
                if action == "experiments":
                    if not isinstance(data.get("version"), str) or not isinstance(data.get("reference", ""), str):
                        raise ValueError("请刷新项目档案")
                    return self.send_data(projects.experiment_report(data.get("project"), data.get("environment"),
                                                                      data["version"], data.get("reference", "")))
                if action == "brief":
                    return self.send_data(projects.brief(data.get("project"), data.get("environment")))
                raise ValueError("未知档案操作")
            if route == "/api/sessions":
                return self.send_data(sessions.query(data))
            if route == "/api/lifecycle":
                return self.send_data(lifecycle.propose(data))
            if route == "/api/capture":
                return self.send_data(capture(data))
            if route == "/api/decide":
                return self.send_data(review.decide(data["id"], data["action"], data["version"], data.get("reason", "")))
            if route == "/api/search":
                return self.send_data(api_search(data))
            if route == "/api/ratings":
                return self.send_data(ratings.update(data))
            if route == "/api/feedback":
                return self.send_data(monitor.feedback(data["event"],data["position"],data["value"]))
            if route in ("/api/semantic", "/api/compare"):
                if not HEALTH_LOCK.acquire(blocking=False):
                    raise ValueError("正在体检或同步，请稍后再试")
                try:
                    if route == "/api/semantic":
                        result = semantic.build()
                    else:
                        if not config.path("eval_golden.json").is_file():
                            raise ValueError("请配置 eval_golden.json 后再对比")
                        result = benchmark.compare()
                except semantic.Unavailable as exc:
                    raise ValueError(str(exc)) from exc
                except (ImportError, FileNotFoundError) as exc:
                    raise ValueError("请先安装模型依赖并运行 python -m lib.fetch_model") from exc
                except ValueError:
                    raise
                except Exception as exc:
                    raise ValueError("本机模型或题集暂不可用，请检查运行环境") from exc
                finally:
                    HEALTH_LOCK.release()
                return self.send_data(result)
            if route == "/api/repair":
                if not HEALTH_LOCK.acquire(blocking=False):
                    raise ValueError("索引同步或体检正在执行，请稍后再试")
                try:
                    return self.send_data(index_health.run_repair())
                finally:
                    HEALTH_LOCK.release()
        else:
            files = {"/relations.js": ("relations.js", "text/javascript"),
                     "/organize.js": ("organize.js", "text/javascript"),
                     "/journal.js": ("journal.js", "text/javascript"),
                     "/drafts.js": ("drafts.js", "text/javascript"),
                     "/daily.js": ("daily.js", "text/javascript"),
                     "/incidents.js": ("incidents.js", "text/javascript"),
                     "/experiments.js": ("experiments.js", "text/javascript"),
                     "/projects.js": ("projects.js", "text/javascript"),
                     "/sessions.js": ("sessions.js", "text/javascript"),
                     "/lifecycle.js": ("lifecycle.js", "text/javascript"), "/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
                     "/app.js": ("app.js", "text/javascript"), "/graph.js": ("graph.js", "text/javascript"),
                     "/observe.js": ("observe.js", "text/javascript"), "/observe.css": ("observe.css", "text/css")}
            if route in files:
                file, mime = files[route]
                return self.send_data((WEB / file).read_bytes(), mime=mime)
            if route == "/api/observations":
                return self.send_data(observations())
            if route == "/api/stats":
                return self.send_data(api_stats())
            if route == "/api/health":
                return self.send_data(api_health())
            if route == "/api/note":
                name = params["file"][0]
                if name != Path(name).name:
                    raise ValueError("文件名无效")
                return self.send_data(ratings.detail(name, lifecycle.note(name)))
            if route == "/api/version":
                return self.send_data(lifecycle.compare(params["file"][0], params["key"][0]))
            if route == "/api/proposal":
                _, p = review.find_proposal(params["id"][0])
                return self.send_data(dict(**review.preview(p), evidence=p.get("evidence") or [],
                                           refs=p.get("source_refs") or [],
                                           reason=p.get("reject_reason") or ""))
        self.send_data(dict(error="未找到内容"), 404)

    def do_GET(self):
        try:
            self.handle_request()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass
        except ValueError as exc:
            self.send_data(dict(error=str(exc)[:160]), 400)
        except (KeyError, FileNotFoundError):
            self.send_data(dict(error="该条目不存在，请刷新"), 404)
        except Exception:
            self.send_data(dict(error="操作失败，请检查文件和本地配置后刷新"), 500)

    do_POST = do_GET

    def log_message(self, *args):
        pass


def main():
    try:
        server = DashboardServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            raise SystemExit(f"本机端口 {PORT} 已被占用，请检查工作台是否已启动。") from None
        raise
    with server:
        threading.Thread(target=digests.worker, daemon=True, name="work-digests").start()
        server.serve_forever()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    PORT = parser.parse_args().port
    if not 1 <= PORT <= 65535:
        parser.error("端口范围为 1 至 65535")
    main()
