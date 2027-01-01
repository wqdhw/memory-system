"""本机的单条记忆版本标记，与一次检索中的相关性反馈分开。"""
import datetime as dt
import json
import os
import re
from itertools import groupby
from pathlib import Path

import frontmatter
from filelock import FileLock

from lib import config, vault

VALUES = ("preferred", "review")
UNAVAILABLE = "unavailable"


def _scope():
    cfg = config.load()
    return cfg.get("basic_memory_project", ""), os.path.normcase(str(Path(cfg["memory_dir"]).resolve()))


def _key(name, scope=None):
    identity = (*(scope or _scope()), os.path.normcase(name))
    return vault.digest(json.dumps(identity, ensure_ascii=False).encode())


def _path():
    return config.path("state") / "note-ratings.json"


def _read():
    try:
        items = json.loads(_path().read_text("utf-8"))
        if not isinstance(items, dict):
            return None
        for key, entry in items.items():
            if (not re.fullmatch("[0-9a-f]{64}", key) or not isinstance(entry, dict)
                    or set(entry) != {"version", "value"} or entry["value"] not in VALUES
                    or not isinstance(entry["version"], str) or not re.fullmatch("[0-9a-f]{64}", entry["version"])):
                return None
        return items
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None


def _current(entry, version):
    return entry["value"] if entry and entry["version"] == version else ""


def _can_prefer(raw):
    meta = vault.metadata(frontmatter.loads(raw.decode("utf-8-sig")))
    status = str(meta.get("status") or "active").lower()
    if status == "volatile":
        age = vault.snapshot_age(meta, dt.date.today())
        return age is not None and 0 <= age <= config.load()["curator"]["volatile_stale_days"]
    return status == "active"


def detail(name, note):
    items = _read()
    note["rating"] = UNAVAILABLE if items is None else _current(items.get(_key(name)), note["version"])
    return note


def update(data):
    name, value, previous = data.get("file"), data.get("value"), data.get("previous")
    if (not isinstance(name, str) or not name or Path(name).name != name
            or value not in (*VALUES, "") or previous not in (*VALUES, "")):
        raise ValueError("记忆标记无效")
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        path = vault.note_path(name)
        if not path.is_file():
            raise ValueError("记忆已移走，请刷新")
        raw = path.read_bytes()
        version = vault.digest(raw)
        if version != data.get("version"):
            raise ValueError("原文已变化，请重新打开后标记")
        items = _read()
        if items is None:
            raise ValueError("本机标记文件无法读取，未覆盖原记录")
        key = _key(name)
        if previous != _current(items.get(key), version):
            raise ValueError("标记已在其他页面更改，请重新打开")
        if previous == value:
            return dict(rating=value)
        if value == "preferred" and not _can_prefer(raw):
            raise ValueError("仅有效的记忆可设为优先参考")
        if value:
            items[key] = dict(version=version, value=value)
        else:
            items.pop(key, None)
        vault.write_json(_path(), items)
    return dict(rating=value)


def annotate(rows, *, search=False):
    """仅对有标记的普通候选读原文。结构化卡片已有版本摘要。"""
    items = _read()
    scope = _scope() if items else None
    for row in rows:
        row.pop("rating", None)
        if items is None:
            row["rating"] = UNAVAILABLE
            continue
        if not items:
            continue
        entry = items.get(_key(row["file"], scope))
        if not entry:
            continue
        try:
            if search or not row.get("version"):
                raw = vault.note_path(row["file"]).read_bytes()
                value = _current(entry, vault.digest(raw))
                if search and value == "preferred" and not _can_prefer(raw):
                    continue
            else:
                value = _current(entry, row["version"])
            if value:
                row["rating"] = value
        except (OSError, ValueError):
            row["rating"] = UNAVAILABLE
    return dict(preferred=sum(r.get("rating") == "preferred" for r in rows),
                review=sum(r.get("rating") == "review" for r in rows), unavailable=items is None)


def order(rows):
    """保留原引擎的候选、分数和跨分数组的顺序。人工标记需复核的放到末尾。"""
    counts = annotate(rows, search=True)
    if not counts['preferred'] and not counts['review']:
        return rows
    normal, review = [], []
    for row in rows:
        if row.get("rating") == "review":
            review.append(row)
        else:
            normal.append(row)
    ordered = []
    for _, group in groupby(normal, key=lambda row: row["score"]):
        tied = list(group)
        if len(tied) > 1:
            tied.sort(key=lambda row: row.get("rating") != "preferred")
        ordered.extend(tied)
    return ordered + review
