"""命令行和本地网页共用的审批入口。预览不修改记忆或提议。"""
import argparse
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import stat
from functools import partial
from pathlib import Path

import frontmatter
from filelock import FileLock

from lib import config, vault

KIND_DIRS = ("merges", "updates", "new-notes", "archive-proposals")


def all_proposals(history=False):
    dirs = KIND_DIRS + (("rejected",) if history else ())
    for d in dirs:
        for f in sorted(config.path("inbox").joinpath(d).glob("*.json")):
            if f.is_symlink():
                continue
            try:
                p = json.loads(f.read_text("utf-8"))
                if isinstance(p, dict) and p.get("id") == f.stem:
                    yield f, p
            except (ValueError, OSError):
                continue


def find_proposal(pid, prefix=False):
    rows = list(all_proposals(history=True))
    matches = [(f, p) for f, p in rows if p["id"] == pid]
    if not matches and prefix and pid:
        matches = [(f, p) for f, p in rows if p["id"].startswith(pid)]
    if len(matches) != 1:
        raise ValueError("提议不存在或编号不唯一，请刷新后重试")
    return matches[0]


def index_text(text, target, post):
    meta = vault.metadata(post)
    name = " ".join(str(meta.get("name") or target.stem).splitlines())
    desc = " ".join(str(meta.get("description") or "").splitlines())
    line = (f"- [{name}]({target.name}) — {desc} （{meta.get('type', '')} · "
            f"{meta.get('updated', '')} · {meta.get('status', 'active')}）")
    pattern = re.compile(rf"^- .*\]\({re.escape(target.name)}\).*$", re.M | re.I)
    if pattern.search(text):
        return pattern.sub(lambda _: line, text, count=1)
    return text.rstrip("\n") + "\n" + line + "\n"


def prepare(p):
    """为预览和落盘生成相同的写入计划。"""
    kind = p["kind"]
    targets = [vault.note_path(t) for t in p["target_files"]]
    bodies = [p.get("proposed_content")]
    if kind == "merge":
        detail = p["detail"]
        ordered = [vault.note_path(detail[k]) for k in ("keep_file", "stub_file")]
        if len(set(targets)) != 2 or set(ordered) != set(targets):
            raise ValueError("合并目标不匹配")
        targets = ordered
        bodies.append(detail.get("stub_content"))
    elif len(targets) != 1 or kind not in ("new", "archive", "update"):
        raise ValueError("提议类型或目标异常")
    cfg = config.load()
    root = Path(cfg["memory_dir"]).resolve()
    idx = root / cfg["memory_index_file"]
    if idx.is_symlink() or idx.resolve().parent != root or idx.suffix.lower() != ".md":
        raise ValueError("索引文件路径异常")
    before = {idx: idx.read_bytes() if idx.exists() else None}
    index = (before[idx] or b"").decode("utf-8").replace("\r\n", "\n")
    changes = {}
    for path, body in zip(targets, bodies):
        if (kind == "new") == path.exists():
            raise ValueError("新文件已存在或原文件已移走，请重新检查提议")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("提议内容为空")
        try:
            post = frontmatter.loads(body.removeprefix("\ufeff"))
        except Exception as e:
            raise ValueError("提议的 Markdown 元数据格式有误") from e
        if not post.content.strip() or not post.metadata:
            raise ValueError("提议缺少正文或元数据")
        before[path] = path.read_bytes() if path.exists() else None
        if before[path] is not None and path.name in p.get("base_hashes",{}):
            if vault.digest(before[path]) != p["base_hashes"][path.name]:
                raise ValueError("起草后原文已变化，无法覆盖。请驳回并重新起草。")
        if p.get("source") in ("dashboard/verify", "dashboard/restore"):
            from lib.lifecycle import validate_proposal
            validate_proposal(p, path, before[path], body)
        if p.get("source") == "dashboard/preference":
            from lib.preferences import validate
            validate(p, path, before[path], body)
        if p.get("source") == "dashboard/project":
            from lib.projects import validate_proposal
            validate_proposal(p, path, before[path], body)
        if p.get("source") == "dashboard/incident":
            from lib.incidents import validate_proposal
            validate_proposal(p, path, before[path], body)
        changes[path] = body
        index = index_text(index, path, post)
    changes[idx] = index
    return before, changes


def revision(p, before):
    h = hashlib.sha256(json.dumps(p, ensure_ascii=False, sort_keys=True).encode())
    for path, contents in before.items():
        h.update(path.name.encode())
        h.update(hashlib.sha256(contents or b"").digest())
    return h.hexdigest()


def preview(p):
    out = {"version": revision(p, {}), "changes": [], "warning": None}
    if p["status"] == "pending":
        try:
            before, changes = prepare(p)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            out["warning"] = str(exc) if isinstance(exc, ValueError) else "无法读取目标或提议格式异常"
        else:
            out["version"] = revision(p, before)
            for path, body in changes.items():
                if vault.is_index(path):
                    continue
                old = before[path]
                diff = difflib.unified_diff((old or b"").decode("utf-8-sig").splitlines(),
                                            body.splitlines(), fromfile="当前", tofile="拟写入", lineterm="")
                out["changes"].append({"file": path.name, "body": body,
                                       "diff": "\n".join(diff) if old is not None else None})
    if not out["changes"] and p.get("proposed_content"):
        out["changes"].append({"file": "提议原文", "body": p["proposed_content"], "diff": None})
    return out


def _current(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError("文件已变为链接或非普通文件，请核对后重试")
    return path.read_bytes()


def _require_current(path, expected):
    if _current(path) != expected:
        raise ValueError("原文或索引已变动，请刷新后重新预览")


def _rollback(folder, before, written):
    """只撤销仍与本次写入一致的内容，单个文件恢复失败不影响其他文件。"""
    complete = True
    for path, body in reversed(written.items()):
        try:
            current = _current(path)
            if current == before[path]:
                continue
            if current != body:
                complete = False
                continue
            if before[path] is None:
                path.unlink()
            else:
                vault.atomic_write(path, before[path], before_replace=partial(_require_current, path, body))
        except (OSError, ValueError):
            complete = False
    try:
        folder.rename(folder.with_name(folder.name + f"-failed-{dt.datetime.now():%H%M%S%f}"))
    except OSError:
        complete = False
    return complete


def apply_changes(pf, p, before, changes):
    folder = config.inbox_dir("applied-backups") / p["id"]
    folder.mkdir(exist_ok=False)
    written = {}

    def check_approval():
        for path, body in written.items():
            _require_current(path, body)
        raw = _current(pf)
        if not raw or revision(json.loads(raw), {}) != revision(p, {}):
            raise ValueError("提议已变化，请重新预览")

    try:
        for path, content in before.items():
            if content is not None:
                vault.atomic_write(folder / path.name, content)
        for path, body in changes.items():
            data = body.encode("utf-8")
            vault.atomic_write(path, data, before_replace=partial(_require_current, path, before[path]))
            written[path] = data
        applied = {**p, "status": "applied", "applied_at": f"{dt.datetime.now():%Y-%m-%d %H:%M}"}
        vault.write_json(pf, applied, before_replace=check_approval)
    except Exception as exc:
        if not _rollback(folder, before, written):
            raise ValueError("审批未完成，检测到外部修改或回滚失败。请先核对原文、索引和 inbox/applied-backups 下的备份。") from exc
        raise


def reindex():
    from lib.index_health import run_repair
    status = run_repair()
    from lib.semantic import refresh_if_enabled
    semantic_ok = refresh_if_enabled()
    return semantic_ok and not any(status.get(k) for k in ("issues","error","warning"))


def decide(pid, action, version, reason=""):
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        pf, p = find_proposal(pid)
        if p["status"] not in ("pending", "awaiting_draft"):
            raise ValueError("这条提议已经处理过了")
        if action == "reject":
            if version != preview(p)["version"]:
                raise ValueError("提议已变化，请重新预览")
            dst = config.inbox_dir("rejected") / pf.name
            if dst.exists():
                raise ValueError("已存在同名驳回记录")
            rejected = {**p, "status": "rejected", "rejected_at": f"{dt.datetime.now():%Y-%m-%d %H:%M}",
                        "reject_reason": reason.strip() or "人工拒绝"}
            vault.write_json(pf, rejected)
            try:
                os.replace(pf, dst)
            except OSError:
                vault.write_json(pf, p)
                raise
            return {"message": "已驳回提议"}
        if action != "approve" or p["status"] != "pending":
            raise ValueError("只有已起草的待审提议可以批准")
        before, changes = prepare(p)
        if version != revision(p, before):
            raise ValueError("提议、原文或索引已更新，请重新预览")
        apply_changes(pf, p, before, changes)
    ok = reindex()
    return {"message": "记忆与索引已更新" if ok else "已写入记忆，索引同步未完成，请在观测中心检查",
            "indexed": ok}


def main():
    ap = argparse.ArgumentParser()
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true")
    for name in ("show", "approve", "reject"):
        group.add_argument("--" + name, metavar="ID")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()
    if args.list:
        rows = list(all_proposals())
        print("待审批", sum(p["status"] == "pending" for _, p in rows), "项")
        for _, p in rows:
            print(f"[{p['status']}] {p['kind']} {p['id']}  {str(p.get('reason', ''))[:100]}")
        return
    _, p = find_proposal(args.show or args.approve or args.reject, prefix=True)
    plan = preview(p)
    if args.show:
        print(json.dumps({k: v for k, v in p.items() if k not in ("proposed_content", "detail")},
                         ensure_ascii=False, indent=2))
        if plan["warning"]:
            print(plan["warning"])
        for change in plan["changes"]:
            print(change["file"], change["diff"] or change["body"], sep="\n")
        return
    result = decide(p["id"], "approve" if args.approve else "reject", plan["version"], args.reason)
    print(result["message"])


if __name__ == "__main__":
    main()
