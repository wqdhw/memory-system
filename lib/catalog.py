"""本地 Markdown 目录与检索接口，独立于 HTTP 服务和模型客户端。"""
import datetime as dt
import re
from functools import lru_cache
from pathlib import Path

import frontmatter

from lib import config, retrieval, vault


def heading(text):
    match = re.search(r"^#\s+(.+)", text, re.M)
    return re.split(r"[（(]", match[1])[0].strip() if match else ""


@lru_cache(maxsize=512)
def read_note(f, mtime_ns, size):
    post = frontmatter.loads(f.read_text("utf-8-sig"))
    return vault.metadata(post), post.content


def note_data(f):
    st = f.stat()
    return read_note(f, st.st_mtime_ns, st.st_size)


def load_memories():
    cfg = config.load()
    root = Path(cfg["memory_dir"])
    if not root.is_dir():
        raise ValueError("未找到记忆目录，请检查 config.json")
    index = root / cfg["memory_index_file"]
    labels = {}
    if index.is_file() and not index.is_symlink():
        labels = {name.casefold(): label for label, name in re.findall(
            r"^- \[(.*?)\]\(([^)]+\.md)\)", index.read_text("utf-8-sig", errors="replace"), re.M)}
    notes, skipped = [], []
    today = dt.date.today()
    for f in sorted(root.glob("*.md")):
        if vault.is_index(f) or f.is_symlink():
            continue
        try:
            meta, body = note_data(f)
            name = str(meta.get("name") or f.stem)
            title = str(meta.get("title") or heading(body) or labels.get(f.name.casefold()) or name)
            links = re.findall(r"\[\[([^\]\n|#]+)(?:[|#][^\]\n]*)?\]\]", body)
            notes.append(dict(file=f.name, name=name, title=title, type=str(meta.get("type") or "other"),
                              status=str(meta.get("status") or "active").lower(), mtime=int(f.stat().st_mtime),
                              updated=str(meta.get("updated") or ""), last_verified=str(meta.get("last_verified") or ""),
                              description=str(meta.get("description") or "")[:400],
                              age=vault.snapshot_age(meta, today), links=sorted(set(links))))
        except Exception:
            skipped.append(f.name)
    aliases = {}
    for m in notes:
        for key in (m["title"], m["name"], m["file"], Path(m["file"]).stem):
            aliases.setdefault(key.casefold(),set()).add(m["file"])
    for m in notes:
        targets = [aliases.get(link.strip().rsplit("/", 1)[-1].casefold(), set()) for link in m["links"]]
        m["targets"] = sorted({next(iter(t)) for t in targets if len(t)==1} - {m["file"]})
    return sorted(notes, key=lambda m: -m["mtime"]), skipped


def search(query):
    docs = [(m, note_data(vault.note_path(m["file"]))[1]) for m in load_memories()[0]]
    return retrieval.rank(query, docs)
