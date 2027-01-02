"""记忆库公用规则。兼容普通 frontmatter 与 Basic Memory 的嵌套字段。"""
import datetime as dt
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from lib import config


def digest(data):
    return hashlib.sha256(data).hexdigest()


def metadata(post):
    meta = dict(post.metadata)
    nested = meta.pop("metadata", None)
    return {**(nested if isinstance(nested, dict) else {}), **meta}


def parse_date(value):
    try:
        return dt.date.fromisoformat(str(value).strip()[:10].replace("/", "-"))
    except ValueError:
        return None


def snapshot_age(meta, today):
    day = parse_date(meta.get("last_verified"))
    return (today - day).days if day else None


def is_index(path):
    return path.name.casefold() == config.load()["memory_index_file"].casefold()


def note_path(raw):
    """仅允许配置目录内的普通 Markdown 文件，禁止索引、链接和设备路径。"""
    root = Path(config.load()["memory_dir"]).resolve(strict=True)
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    if (path.suffix.lower() != ".md" or is_index(path) or path.is_symlink()
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', path.name)
            or getattr(os.path, "isreserved", lambda _: False)(path.name)
            or path.parent.resolve() != root or path.resolve().parent != root
            or (path.exists() and not path.is_file())):
        raise ValueError("目标必须是记忆目录内的普通 Markdown 文件")
    return path


def atomic_write(path, content, *, before_replace=None):
    """可选校验在临时文件落盘后、替换目标前运行，抛出异常即取消替换。"""
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if before_replace is not None:
            before_replace()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path, data, *, before_replace=None):
    body = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    atomic_write(path, body, before_replace=before_replace)
