"""对照本机 Markdown 与 Basic Memory 项目。只刷新现存文件，不删除多余实体。"""
import asyncio
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from filelock import FileLock
from lib import config, vault


def database():
    return Path.home() / ".basic-memory" / "memory.db"


def journal():
    return config.path("state/index-pending.json")


def read_pending():
    path = journal()
    if not path.is_file():
        return set()
    data = json.loads(path.read_text("utf-8"))
    return set(data["files"]) if data["project"] == config.load()["basic_memory_project"] else set()


def remember(pending):
    journal().parent.mkdir(exist_ok=True)
    vault.write_json(journal(), dict(project=config.load()["basic_memory_project"], files=sorted(pending)))


def checksums(data):
    # 同时兼容按原始字节和按换行归一化文本计算的版本。
    return {hashlib.sha256(raw).hexdigest() for raw in (data, data.replace(b"\r\n", b"\n"))}


def inspect_index(ignore_pending=False):
    cfg = config.load()
    root = Path(cfg["memory_dir"]).resolve()
    if not root.is_dir():
        return {"error": "记忆目录不可用"}
    try:
        pending = set() if ignore_pending else read_pending()
        with closing(sqlite3.connect(database().as_uri()+"?mode=ro", uri=True, timeout=2)) as con:
            con.execute("BEGIN")
            row = con.execute("SELECT id,path FROM project WHERE name=? AND is_active=1",
                              (cfg["basic_memory_project"],)).fetchone()
            if not row or Path(row[1]).resolve() != root:
                return {"error": "索引项目未启用或目录不匹配"}
            pid = row[0]
            entries = dict(con.execute("SELECT file_path,checksum FROM entity WHERE project_id=?", (pid,)))
            text = dict(con.execute("""
                SELECT e.file_path,COUNT(*) FROM search_index s JOIN entity e ON e.id=s.entity_id
                WHERE e.project_id=? AND s.project_id=? GROUP BY e.file_path""", (pid,pid)))
            vec = {f:(count,ready) for f,count,ready in con.execute("""
                SELECT e.file_path,COUNT(*),COUNT(r.rowid) FROM search_vector_chunks s
                JOIN entity e ON e.id=s.entity_id
                LEFT JOIN search_vector_embeddings_rowids r ON r.rowid=s.id
                WHERE e.project_id=? AND s.project_id=? GROUP BY e.file_path""", (pid,pid))}
        files = {f.name:f for f in sorted(root.glob("*.md")) if f.is_file() and not f.is_symlink()}
        issues = []
        signature = hashlib.sha256()
        for name,f in files.items():
            data = f.read_bytes()
            digests = checksums(data)
            n,ready = vec.get(name,(0,0))
            reasons = []
            if name not in entries:
                reasons.append("缺少实体")
            else:
                if entries[name] not in digests:
                    reasons.append("内容版本落后")
                if not text.get(name):
                    reasons.append("无全文索引")
                if not n or ready != n:
                    reasons.append("向量不完整")
            if name in pending:
                reasons.append("上次同步未完成")
            if reasons:
                issues.append({"file":name, "reasons":reasons, "new":name not in entries})
            signature.update(json.dumps([name,sorted(digests),entries.get(name),text.get(name),n,ready]).encode())
        extra = sorted(f for f in entries if Path(f).suffix.lower()==".md" and f not in files)
        return dict(total=len(files), ready=len(files)-len(issues), issues=issues, extra=extra,
                    entities=len(entries), fts=sum(text.values()), vectors=sum(r for _,r in vec.values()),
                    signature=signature.hexdigest()[:12])
    except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
        return {"error": "无法校验本机索引，请检查数据库、文件权限与 Basic Memory 版本"}


async def repair():
    from basic_memory import db
    from basic_memory.config import ConfigManager
    from basic_memory.repository import ProjectRepository
    from basic_memory.sync.sync_service import get_sync_service

    cfg = config.load()
    status = inspect_index()
    if "error" in status:
        raise ValueError(status["error"])
    pending = {r["file"] for r in status["issues"]}
    if not pending:
        return 0
    app = ConfigManager().config
    if Path(app.database_path).resolve() != database().resolve():
        raise ValueError("数据库配置不一致")
    root = Path(cfg["memory_dir"]).resolve()
    try:
        _, sessions = await db.get_or_create_db(db_path=app.database_path, db_type=db.DatabaseType.FILESYSTEM)
        projects = await ProjectRepository(sessions).get_active_projects()
        project, = [p for p in projects if p.name == cfg["basic_memory_project"] and Path(p.path).resolve()==root]
        sync = await get_sync_service(project)
        # 仅针对本次调用禁止同步器改写 Markdown 或补写 permalink。
        sync.app_config = sync.app_config.model_copy(update={
            "ensure_frontmatter_on_sync": False, "disable_permalinks": True})
        remember(pending)
        for issue in status["issues"]:
            name = issue["file"]
            target = root / name
            if not target.is_file() or target.is_symlink() or target.resolve().parent != root:
                continue
            original = target.read_bytes()
            try:
                entity, digest = await sync.sync_file(name, new=issue["new"])
                if entity is None or digest not in checksums(original):
                    continue
                await sync.search_service.sync_entity_vectors(entity.id)
                if target.read_bytes() != original:
                    continue
                checked = inspect_index(ignore_pending=True)
                if "error" in checked or any(r["file"]==name for r in checked["issues"]):
                    continue
                pending.remove(name)
                remember(pending)
            except Exception as exc:
                print("sync:", type(exc).__name__, file=sys.stderr)
        return len(pending)
    finally:
        await db.shutdown_db()


def run_repair():
    """通过独立进程隔离 embedding 和数据库连接，返回刷新后的实测状态。"""
    status = inspect_index()
    if not status.get("issues"):
        return status
    try:
        proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "lib.index_health", "--repair"],
                              env={**os.environ,"HF_HUB_OFFLINE":"1"},
                              cwd=Path(__file__).resolve().parents[1], timeout=240, capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = inspect_index()
        if proc.returncode and result.get("issues"):
            result["warning"] = "仍有文件未同步，请检查本机向量模型和索引服务后重试"
        return result
    except (OSError, subprocess.TimeoutExpired):
        return {**inspect_index(), "warning":"同步超时或启动失败，请稍后重试"}


if __name__ == "__main__":
    if sys.argv[1:] == ["--repair"]:
        # 0.20.x 的 Alembic 会在运行中重入事件循环。在独立进程创建循环前装配。
        os.environ["HF_HUB_OFFLINE"] = "1"
        if sys.version_info < (3, 14):
            import nest_asyncio
            nest_asyncio.apply()
        with FileLock(str(config.state_dir() / "sync.lock"), timeout=10):
            raise SystemExit(int(bool(asyncio.run(repair()))))
    print(json.dumps(inspect_index(),ensure_ascii=False,indent=2))
