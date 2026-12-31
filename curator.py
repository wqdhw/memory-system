"""sleep-time 机械维护层（无 LLM，每晚 22:30 由任务计划程序跑）。

职责：
1. volatile 快照过期检查（last_verified 超 N 天）→ archive 提议（含改好的全文，审批即落盘）
2. fastembed 相似度聚类 → merge 候选对（无正文草稿，等 harvest 周日让 LLM 起草）
3. 重建 basic-memory 索引（吸收 watcher 可能漏掉的变更）
4. 产出每日报告 reports/YYYY-MM-DD-curator.md

一切改动只进 inbox，记忆目录本体在本脚本里绝不被写。
用法：python curator.py [--no-reindex] [--no-report]
"""
import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path

import frontmatter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import config as cfg_mod  # noqa: E402
from lib import memapi  # noqa: E402

TODAY = dt.date.today()


def parse_date(value) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(str(value)[:19].strip(), fmt).date()
        except ValueError:
            continue
    return None


def load_memories():
    """读记忆目录，返回 [(path, post, text_for_embed)]，跳过索引文件和非 md。"""
    mem_dir = Path(cfg_mod.load()["memory_dir"])
    max_chars = cfg_mod.load()["curator"]["embed_max_chars"]
    out = []
    for f in sorted(mem_dir.glob("*.md")):
        if f.name.upper() == "MEMORY.MD":
            continue
        try:
            post = frontmatter.load(f)
        except Exception as e:
            print(f"[warn] 解析失败 {f.name}: {e}")
            continue
        meta = post.metadata or {}
        desc = meta.get("description", "")
        embed_text = f"{post.get('title') or meta.get('name') or f.stem}\n{desc}\n{post.content[:max_chars]}"
        out.append((f, post, embed_text))
    return out


def check_volatile(memories, stale_days):
    """volatile 快照过期 → archive 提议（proposed_content 已改好，审批即落盘）。"""
    proposals = []
    for f, post, _ in memories:
        meta = post.metadata or {}
        if str(meta.get("status", "")).lower() != "volatile":
            continue
        verified = parse_date(meta.get("last_verified") or meta.get("updated"))
        age = (TODAY - verified).days if verified else None
        if age is not None and age <= stale_days:
            continue
        # 构造归档版全文：status→archived，索引行同步改
        new_post = frontmatter.Post(post.content, **{**meta, "status": "archived"})
        proposed_content = frontmatter.dumps(new_post, sort_keys=False)
        proposals.append({
            "id": f"archive-{f.stem}-{TODAY:%Y%m%d}",
            "kind": "archive",
            "status": "pending",
            "created_at": f"{TODAY:%Y-%m-%d}",
            "source": "curator",
            "target_files": [str(f)],
            "proposed_content": proposed_content,
            "new_index_line": None,
            "remove_index_line_contains": f"]({f.name})",
            "reason": (f"volatile 快照已 {age if age is not None else '?'} 天未核实"
                       f"（last_verified={meta.get('last_verified')}，阈值 {stale_days} 天）。"
                       f"批准后将 status 改为 archived（保留文件，仅降权）；如内容仍有效请拒绝并更新 last_verified。"),
            "detail": {"age_days": age, "last_verified": str(meta.get("last_verified"))},
        })
    return proposals


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def check_similarity(memories, threshold):
    """两两相似度 > 阈值 → merge 候选对（awaiting_draft，等 harvest 起草）。"""
    if len(memories) < 2:
        return []
    from lib import memapi
    vectors = memapi.embed_texts([t for _, _, t in memories])
    pairs = []
    for i in range(len(memories)):
        for j in range(i + 1, len(memories)):
            score = cosine(vectors[i], vectors[j])
            if score >= threshold:
                fa, pa, _ = memories[i]
                fb, pb, _ = memories[j]
                pairs.append({
                    "id": f"merge-{fa.stem}__{fb.stem}-{TODAY:%Y%m%d}",
                    "kind": "merge",
                    "status": "awaiting_draft",
                    "created_at": f"{TODAY:%Y-%m-%d}",
                    "source": "curator",
                    "target_files": [str(fa), str(fb)],
                    "proposed_content": None,
                    "new_index_line": None,
                    "remove_index_line_contains": None,
                    "reason": f"语义相似度 {score:.3f} ≥ {threshold}，可能重复或可合并（等 LLM 起草合并稿）",
                    "detail": {
                        "similarity": round(score, 3),
                        "a": {"file": fa.name, "title": pa.metadata.get("name", fa.stem),
                              "description": pa.metadata.get("description", "")},
                        "b": {"file": fb.name, "title": pb.metadata.get("name", fb.stem),
                              "description": pb.metadata.get("description", "")},
                    },
                })
    pairs.sort(key=lambda p: -p["detail"]["similarity"])
    return pairs


def existing_proposal_ids():
    ids = set()
    for d in ("merges", "updates", "new-notes", "archive-proposals"):
        for f in cfg_mod.inbox_dir(d).glob("*.json"):
            try:
                ids.add(json.loads(f.read_text(encoding="utf-8")).get("id"))
            except Exception:
                ids.add(f.stem)
    return ids


def write_proposals(kind_dir, proposals):
    """写提议文件，跳过 inbox 里已有的（按 id 去重）。"""
    have = existing_proposal_ids()
    written = []
    for p in proposals:
        if p["id"] in have:
            continue
        out = cfg_mod.inbox_dir(kind_dir) / f"{p['id']}.json"
        out.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(out)
    return written


def build_report(stale, merges, reindex_stats):
    inbox_pending = sum(
        1 for d in ("merges", "updates", "new-notes", "archive-proposals")
        for f in cfg_mod.inbox_dir(d).glob("*.json")
        if json.loads(f.read_text(encoding="utf-8")).get("status") == "pending"
    )
    lines = [
        f"# 记忆整理报告 {TODAY:%Y-%m-%d}",
        "",
        f"- 记忆文件数：{len(load_memories())}",
        f"- volatile 过期提议：{len(stale)} 条",
        f"- 相似度合并候选：{len(merges)} 对",
        f"- 索引重建：{json.dumps(reindex_stats, ensure_ascii=False) if reindex_stats else '跳过'}",
        f"- inbox 待审（pending）：{inbox_pending} 项",
        "",
    ]
    if stale:
        lines += ["## 过期快照", ""] + [f"- {s['target_files'][0]} — {s['detail']['age_days']} 天未核实" for s in stale] + [""]
    if merges:
        lines += ["## 相似候选（top 10）", ""]
        for m in merges[:10]:
            d = m["detail"]
            lines.append(f"- {d['a']['file']} ↔ {d['b']['file']}（相似度 {d['similarity']}）")
        lines.append("")
    lines += ["审批：python ~/memory-system/apply_review.py --list"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-reindex", action="store_true", help="跳过索引重建")
    ap.add_argument("--no-report", action="store_true", help="不写报告文件")
    args = ap.parse_args()

    conf = cfg_mod.load()["curator"]
    print(f"[curator] {TODAY} 开始机械整理")

    memories = load_memories()
    print(f"[curator] 读取 {len(memories)} 条记忆")

    stale = check_volatile(memories, conf["volatile_stale_days"])
    stale_written = write_proposals("archive-proposals", stale)
    print(f"[curator] 过期快照提议 {len(stale)} 条（新写 {len(stale_written)}）")

    merges = check_similarity(memories, conf["similarity_threshold"])
    merge_written = write_proposals("merges", merges)
    print(f"[curator] 合并候选 {len(merges)} 对（新写 {len(merge_written)}）")

    reindex_stats = None
    if not args.no_reindex and conf.get("reindex_on_run", True):
        reindex_stats = memapi.reindex(sync_files=True, embeddings=True)
        print(f"[curator] 索引重建完成: {reindex_stats}")

    if not args.no_report:
        report = build_report(stale, merges, reindex_stats)
        out = cfg_mod.reports_dir() / f"{TODAY:%Y-%m-%d}-curator.md"
        out.write_text(report, encoding="utf-8")
        print(f"[curator] 报告已写 {out}")

    print("[curator] 完成")


if __name__ == "__main__":
    main()
