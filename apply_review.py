"""inbox 审批闸门：记忆目录的唯一直写通道。

每个提议是一个 JSON（curator/harvest 产出）：
    {id, kind: new|update|archive|merge, status: pending|awaiting_draft|noop-reviewed,
     target_files: [...], proposed_content: str|null,
     detail.stub_content?: merge 时副文件的归档桩全文, ...}

用法：
    python apply_review.py --list
    python apply_review.py --show <id>
    python apply_review.py --approve <id>
    python apply_review.py --reject <id> <原因可选>

安全机制：
- approve 前自动把原文件备份到 inbox/applied-backups/<id>/<原文件名>
- 写入用临时文件 + os.replace 原子替换
- 落盘后自动同步 MEMORY.md 索引行（按该文件 frontmatter 重生成）并触发单文件重索引
"""
import argparse
import datetime as dt
import difflib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import frontmatter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import config as cfg_mod  # noqa: E402

KIND_DIRS = ("merges", "updates", "new-notes", "archive-proposals")
TODAY = dt.date.today()


def find_proposal(pid: str) -> Path | None:
    for d in KIND_DIRS:
        f = cfg_mod.inbox_dir(d) / f"{pid}.json"
        if f.exists():
            return f
    # 模糊匹配（id 前缀）
    for d in KIND_DIRS:
        hits = list(cfg_mod.inbox_dir(d).glob(f"{pid}*.json"))
        if hits:
            return hits[0]
    return None


def all_proposals():
    out = []
    for d in KIND_DIRS:
        for f in sorted(cfg_mod.inbox_dir(d).glob("*.json")):
            try:
                p = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            out.append((f, p))
    return out


def sync_index_line(target: Path):
    """按目标文件 frontmatter 重生成其在 MEMORY.md 的索引行（有则替换，无则追加）。"""
    conf = cfg_mod.load()
    idx = Path(conf["memory_dir"]) / conf["memory_index_file"]
    post = frontmatter.load(target)
    meta = dict(post.metadata or {})
    # 兼容两种 schema：type/status/created/updated 可能在顶层或嵌套在 metadata: 下
    nested = meta.pop("metadata", None)
    if isinstance(nested, dict):
        for k, v in nested.items():
            meta.setdefault(k, v)
    name = meta.get("name", target.stem)
    desc = (meta.get("description", "") or "").replace("\n", " ")
    mtype = meta.get("type", "")
    updated = str(meta.get("updated", ""))
    status = meta.get("status", "active")
    line = f"- [{name}]({target.name}) — {desc} （{mtype} · {updated} · {status}）"
    pattern = re.compile(rf"^- .*\]\({re.escape(target.name)}\).*$", re.M)

    text = idx.read_text(encoding="utf-8")
    if pattern.search(text):
        text = pattern.sub(line, text, count=1)
    else:
        if not text.endswith("\n"):
            text += "\n"
        text += line + "\n"
    idx.write_text(text, encoding="utf-8")
    return line


def approve(pf: Path, p: dict):
    mem_dir = Path(cfg_mod.load()["memory_dir"])
    backup_dir = cfg_mod.inbox_dir("applied-backups") / p["id"]
    backup_dir.mkdir(parents=True, exist_ok=True)
    affected = []

    def atomic_write(path: Path, content: str):
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)

    def backup(path: Path):
        if path.exists():
            shutil.copy2(path, backup_dir / path.name)

    if p["kind"] == "merge":
        keep = Path(p["detail"]["keep_file"])
        stub = Path(p["detail"].get("stub_file", ""))
        keep_path = mem_dir / keep.name
        stub_path = mem_dir / stub.name if stub.name else None
        backup(keep_path)
        atomic_write(keep_path, p["proposed_content"])
        affected.append(keep_path)
        if stub_path and stub_path.exists() and p["detail"].get("stub_content"):
            backup(stub_path)
            atomic_write(stub_path, p["detail"]["stub_content"])
            affected.append(stub_path)
    else:
        target = Path(p["target_files"][0])
        backup(target)
        atomic_write(target, p["proposed_content"])
        affected.append(target)

    # 同步索引行 + 重索引（子进程隔离，避免与 MCP watcher 的事件循环/锁冲突）
    lines = [sync_index_line(t) for t in affected]
    try:
        import subprocess
        bm = Path(cfg_mod.load()["bm_exe"])
        if not bm.exists():
            raise FileNotFoundError(bm)
        r = subprocess.run([str(bm), "reindex", "--search", "--embeddings"],
                           capture_output=True, text=True, timeout=180)
        reindexed = "索引已更新" if r.returncode == 0 else f"reindex 退出码 {r.returncode}: {r.stderr[-200:]}"
    except Exception as e:
        reindexed = f"索引更新失败（可手动跑 bm reindex --search --embeddings）: {e}"

    p["status"] = "applied"
    p["applied_at"] = f"{dt.datetime.now():%Y-%m-%d %H:%M}"
    pf.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[approve] 已落盘 {p['id']}")
    for t in affected:
        print(f"  -> {t}")
    for ln in lines:
        print(f"  索引行: {ln[:100]}")
    print(f"  {reindexed}；原件备份在 {backup_dir}")


def reject(pf: Path, p: dict, reason: str = ""):
    p["status"] = "rejected"
    p["rejected_at"] = f"{dt.datetime.now():%Y-%m-%d %H:%M}"
    p["reject_reason"] = reason or "人工拒绝"
    dst = cfg_mod.inbox_dir("rejected") / pf.name
    shutil.move(str(pf), str(dst))
    print(f"[reject] {p['id']} 已归档到 {dst}")


def show_diff(p: dict):
    target = Path(p["target_files"][0])
    proposed = p.get("proposed_content") or "（无 proposed_content —— awaiting_draft，等 harvest 周日起草）"
    if target.exists():
        diff = difflib.unified_diff(
            target.read_text(encoding="utf-8").splitlines(),
            proposed.splitlines(),
            fromfile=f"当前 {target.name}", tofile=f"提议 {target.name}", lineterm="")
        print("\n".join(diff[:120]))
    else:
        print(proposed[:3000])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--show", metavar="ID")
    ap.add_argument("--approve", metavar="ID")
    ap.add_argument("--reject", metavar="ID")
    ap.add_argument("--reason", default="", help="拒绝原因")
    args = ap.parse_args()

    if args.list:
        rows = all_proposals()
        pending = [(f, p) for f, p in rows if p.get("status") == "pending"]
        other = [(f, p) for f, p in rows if p.get("status") != "pending"]
        print(f"== 待审批 {len(pending)} 项 ==")
        for f, p in pending:
            detail = p.get("detail", {})
            extra = f" 相似度 {detail.get('similarity')}" if "similarity" in detail else ""
            print(f"  [{p['kind']:>7}] {p['id']}  {p.get('reason','')[:70]}{extra}")
            print(f"      审批: apply_review.py --approve {p['id']}  |  查看: --show {p['id']}")
        if other:
            print(f"\n== 其他状态 {len(other)} 项 ==")
            for f, p in other:
                print(f"  [{p['status']:>15}] {p['id']}")
        if not rows:
            print("  （inbox 为空）")
        return

    pid = args.show or args.approve or args.reject
    if not pid:
        ap.print_help()
        return
    pf = find_proposal(pid)
    if not pf:
        print(f"找不到提议: {pid}")
        return
    p = json.loads(pf.read_text(encoding="utf-8"))

    if args.show:
        print(json.dumps({k: v for k, v in p.items() if k != "proposed_content"},
                         ensure_ascii=False, indent=2)[:1500])
        print("\n----- DIFF / 全文 -----")
        show_diff(p)
    elif args.approve:
        if p.get("status") == "awaiting_draft":
            print("该提议还没有起草稿（awaiting_draft），等 harvest 周日运行后再审批")
            return
        if not (p.get("proposed_content") or "").strip():
            print("proposed_content 为空，拒绝执行")
            return
        approve(pf, p)
    elif args.reject:
        reject(pf, p, args.reason)


if __name__ == "__main__":
    main()
