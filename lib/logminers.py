"""四个会话日志源的增量读取器 + 密钥脱敏。

统一产出 Message: {source, ts(ms), session, text}
增量游标：state/cursors.json，各源存 max(time_created) epoch 毫秒（勿用随机 id 做游标）。

安全设计：
- SQLite 一律先成对拷贝 db+wal 到临时目录再只读打开（避免 checkpoint 写原库/锁冲突）
- 所有文本出本模块前必须过 redact()（密钥样式 → [REDACTED]）
"""
import datetime as dt
import json
from itertools import groupby
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from lib import config as cfg_mod
from lib.vault import write_json

# ---------- 脱敏 ----------

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|secret|passwd|password|pwd|token)\s*[=:：]\s*\S+"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"(?i)(authorization|auth)\s*[=:：]\s*\S+"),
    re.compile(r"(?i)\"(apiKey|api_key|secret[A-Za-z]*)\"\s*:\s*\"[^\"]{6,}\""),
    re.compile(r"(?i)(REGISTRY_PASS\w*|LITE_\w*PASS\w*)\s*[=:：]?\s*\S+"),
    re.compile(r"\b[0-9a-fA-F]{40,}\b"),  # 长十六进制（证书/摘要/凭据样式）
    re.compile(r"(?i)(BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY)"),
]


def redact(text: str) -> str:
    out = str(text)
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def clean(text: str, max_chars: int) -> str:
    t = re.sub(r"\n{3,}", "\n\n", redact(str(text))).strip()
    return t[:max_chars]


# ---------- 工具 ----------


def _epoch_ms(v) -> int:
    if v is None:
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    try:  # ISO 字符串
        return int(dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def _copy_sqlite(db_path: Path) -> Path:
    """成对拷贝 db + wal 到临时目录，返回拷贝后的 db 路径。"""
    db_path = Path(db_path)
    tmp = Path(tempfile.mkdtemp(prefix="memharvest-"))
    dst = tmp / db_path.name
    shutil.copy2(db_path, dst)
    for suffix in ("-wal", "-shm"):
        side = Path(str(db_path) + suffix)
        if side.exists():
            shutil.copy2(side, Path(str(dst) + suffix))
    return dst


def _load_cursors() -> dict:
    f = cfg_mod.state_dir() / "cursors.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {}


def save_cursors(cursors: dict):
    cursors["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    f = cfg_mod.state_dir() / "cursors.json"
    write_json(f, cursors)


def default_since_ms(days: int) -> int:
    return int((dt.datetime.now() - dt.timedelta(days=days)).timestamp() * 1000)


# ---------- ZCode db.sqlite ----------


def iter_zcode_db(since_ms: int):
    """input_history：用户键入原文（最干净的意图信号）。"""
    src = Path(cfg_mod.load()["harvest"]["sources"]["zcode_db"]["path"])
    db_copy = _copy_sqlite(src)
    con = sqlite3.connect(f"file:{db_copy.as_posix()}?mode=ro", uri=True)
    try:
        cur = con.execute(
            """SELECT ih.time_created, ih.text, s.title, ih.session_id, ih.id
               FROM input_history ih LEFT JOIN session s ON ih.session_id = s.id
               WHERE ih.time_created > ? AND ih.text IS NOT NULL
               ORDER BY ih.time_created ASC""",
            (since_ms,),
        )
        for ts, text, title, sid, mid in cur:
            text = (text or "").strip()
            if not text:
                continue
            yield {"source": "zcode_db", "ts": int(ts or 0),
                   "sid": sid, "mid": mid, "session": title or "(未命名会话)", "text": text}
    finally:
        con.close()
        shutil.rmtree(db_copy.parent, ignore_errors=True)


# ---------- opencode db ----------


def iter_opencode_db(since_ms: int):
    """message(role=user) join part(type=text)。role 只在 message.data 里。"""
    src = Path(cfg_mod.load()["harvest"]["sources"]["opencode_db"]["path"])
    db_copy = _copy_sqlite(src)
    con = sqlite3.connect(f"file:{db_copy.as_posix()}?mode=ro", uri=True)
    try:
        cur = con.execute(
            """SELECT p.time_created, m.data, p.data, s.title, p.session_id, p.id
               FROM part p
               JOIN message m ON p.message_id = m.id
               LEFT JOIN session s ON p.session_id = s.id
               WHERE p.time_created > ?
                 AND json_extract(m.data, '$.role') = 'user'
                 AND json_extract(p.data, '$.type') = 'text'
               ORDER BY p.time_created ASC""",
            (since_ms,),
        )
        for ts, mdata, pdata, title, sid, mid in cur:
            try:
                text = (json.loads(pdata).get("text") or "").strip()
            except (json.JSONDecodeError, AttributeError):
                continue
            if not text:
                continue
            agent = ""
            try:
                agent = json.loads(mdata).get("agent") or ""
            except (json.JSONDecodeError, AttributeError):
                pass
            sess = f"{title or '(未命名会话)'}" + (f" [{agent}]" if agent else "")
            yield {"source": "opencode_db", "ts": int(ts or 0), "sid": sid, "mid": mid, "session": sess, "text": text}
    finally:
        con.close()
        shutil.rmtree(db_copy.parent, ignore_errors=True)


# ---------- ZCode rollout JSONL（默认关闭：每行重放全历史，只取文件末行的最后一条 user） ----------


def iter_zcode_rollout(since_ms: int):
    root = Path(cfg_mod.load()["harvest"]["sources"]["zcode_rollout"]["path"])
    if not root.exists():
        return
    for f in sorted(root.glob("model-io-sess_*.jsonl")):
        if f.stat().st_mtime * 1000 <= since_ms:
            continue
        last_user, last_ts, session_id = "", 0, f.stem
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh,1):
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    # 每行重放全历史：不断用更新的行覆盖，循环结束即得末行状态
                    msgs = (row.get("request", {}).get("body", {}).get("messages")) or []
                    for m in reversed(msgs):
                        if m.get("role") == "user" and isinstance(m.get("content"), str) and m["content"].strip():
                            last_user, last_ts = m["content"], _epoch_ms(row.get("completedAt"))
                            source_line = lineno
                            break
        except OSError:
            continue
        if last_user.strip():
            yield {"source": "zcode_rollout", "ts": last_ts, "session": session_id, "sid": f.stem, "mid": source_line, "text": last_user}


# ---------- Codex sessions JSONL（默认关闭） ----------


def iter_codex_sessions(since_ms: int):
    root = Path(cfg_mod.load()["harvest"]["sources"]["codex_sessions"]["path"])
    if not root.exists():
        return
    for f in sorted(root.glob("**/rollout-*.jsonl")):
        if f.stat().st_mtime * 1000 <= since_ms:
            continue
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh,1):
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("type") != "event_msg":
                        continue
                    payload = row.get("payload") or {}
                    if payload.get("type") != "UserMessage":
                        continue
                    text = " ".join(
                        (c.get("text") or "") for c in (payload.get("content") or [])
                        if isinstance(c, dict)
                    ).strip()
                    if text:
                        yield {"source": "codex_sessions", "ts": _epoch_ms(row.get("timestamp")),
                               "session": f.parent.name + "/" + f.stem[:24], "sid": f.stem, "mid": lineno, "text": text}
        except OSError:
            continue


# ---------- 汇总入口 ----------


def collect(days: int | None = None, apply_caps: bool = True) -> list[dict]:
    """按游标（或 days 覆盖）从所有启用源收集用户消息，清洗+脱敏+限流。"""
    hconf = cfg_mod.load()["harvest"]
    cursors = _load_cursors()
    floor = default_since_ms(days) if days else 0

    msgs = []
    new_max = {}
    for source, iter_fn in (
        ("zcode_db", iter_zcode_db),
        ("opencode_db", iter_opencode_db),
        ("zcode_rollout", iter_zcode_rollout),
        ("codex_sessions", iter_codex_sessions),
    ):
        sconf = hconf["sources"].get(source, {})
        if not sconf.get("enabled"):
            continue
        since = max(floor, int(cursors.get(source, 0) or 0))
        count = 0
        for m in iter_fn(since):
            if m["ts"] <= since:
                continue
            m["session"] = clean(m["session"], 240)
            m["text"] = clean(m["text"], hconf["max_chars_per_msg"])
            if m["text"]:
                msgs.append(m)
                count += 1
        print(f"[harvest] {source}: 自游标 {since} 起取到 {count} 条")

    msgs.sort(key=lambda m: (m["ts"], m["source"]))
    if apply_caps:
        msgs = capped_prefix(msgs, hconf)
    for m in msgs:
        new_max[m["source"]] = m["ts"]
    collect.new_max = new_max
    return msgs


def capped_prefix(msgs, conf):
    """每个源仅消费连续前缀。相同毫秒作为一组，剩余数据下次再读。"""
    counts, blocked, kept = {}, set(), []
    total = 0
    for (_, source), rows in groupby(msgs, key=lambda m: (m["ts"], m["source"])):
        if source in blocked:
            continue
        batch = list(rows)
        size = sum(len(m["text"]) for m in batch)
        sessions = [(source, m.get("sid") or m["session"]) for m in batch]
        if ((kept and total + size > conf["max_total_chars"]) or
                any(counts.get(k, 0) >= conf["max_user_msgs_per_session"] for k in sessions)):
            blocked.add(source)
            continue
        kept.extend(batch)
        total += size
        for k in sessions:
            counts[k] = counts.get(k, 0) + 1
    return kept
