"""sleep-time 提取层（每周日 21:00 跑，带 GLM 蒸馏）。

职责：
1. 增量读取会话日志（lib/logminers，游标模式或 --days 覆盖）
2. GLM-5.3-Flash 蒸馏：对照现有记忆，产出 ADD / UPDATE / NOOP 建议（带溯源）
3. 给 curator 留下的 merge 候选对起草合并稿（awaiting_draft → pending）
4. 所有建议只进 inbox（待 apply_review.py 审批），绝不直接写记忆目录

用法：
    python harvest.py                 # 游标增量模式（调度用）
    python harvest.py --days 7        # 覆盖为最近 7 天
    python harvest.py --days 7 --dry-run   # 不推进游标
"""
import argparse
import datetime as dt
import difflib
import json
import re
import sys
from pathlib import Path

import frontmatter
from filelock import FileLock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import config as cfg_mod  # noqa: E402
from lib import llm, logminers, vault  # noqa: E402

TODAY = dt.date.today()


def load_existing_memories():
    """现有记忆清单（标题+描述+状态），供 LLM 对照判重。"""
    mem_dir = Path(cfg_mod.load()["memory_dir"])
    out = []
    for f in sorted(mem_dir.glob("*.md")):
        if vault.is_index(f) or f.is_symlink():
            continue
        try:
            post = frontmatter.load(f)
        except Exception:
            continue
        meta = vault.metadata(post)
        if meta.get("local_only"):
            continue
        out.append({
            "file": f.name,
            "name": meta.get("name", f.stem),
            "description": meta.get("description", ""),
            "type": meta.get("type", ""),
            "status": meta.get("status", "active"),
        })
    return out


def group_sessions(msgs):
    """按 source::session 分组，拼成带溯源的文本块。"""
    hconf = cfg_mod.load()["harvest"]
    groups: dict[str, list] = {}
    for m in msgs:  # collect() 已按时间排序
        groups.setdefault(f"{m['source']}::{m.get('sid') or m['session']}", []).append(m)

    bundles = []
    serial = 0
    for key, items in groups.items():
        lines, total = [], 0
        for m in items:
            ts = dt.datetime.fromtimestamp(m["ts"] / 1000).strftime("%m-%d %H:%M") if m["ts"] else "??"
            serial += 1
            tag = f"M{serial}"
            chunk = f"[{tag} {ts}] {m['text']}"
            if lines and total + len(chunk) > hconf["max_session_chars"]:
                lines, total = [], 0
            if not lines:
                bundles.append({"key": key, "source": m["source"], "session": m["session"],
                                "first_ts": m["ts"], "lines": lines, "refs": {}})
            bundles[-1]["refs"][tag] = {
                "source":m["source"], "session":str(m.get("sid") or ""),
                "message":str(m.get("mid") or ""), "ts":m["ts"], "text":m["text"]}
            lines.append(chunk)
            total += len(chunk) + 1
            bundles[-1]["last_ts"] = m["ts"]
    for b in bundles:
        b["text"] = "\n".join(b.pop("lines"))
    return bundles


def bind_evidence(action, bundles):
    """仅用当前批次内的原句确定出处，不信任模型生成的来源或路径。"""
    rows = {tag:m for b in bundles for tag,m in b.get("refs",{}).items()}
    evidence = action.get("evidence") or []
    if not isinstance(evidence,list):
        evidence = [evidence]
    hints = action.get("evidence_ids") or []
    verified = []
    for i,quote in enumerate(evidence):
        snippet = " ".join(str(quote).split())
        if len(snippet)<4 or "[REDACTED]" in snippet:
            continue
        options = [tag for tag,m in rows.items() if snippet in " ".join(m["text"].split())]
        hint = hints[i] if isinstance(hints,list) and i<len(hints) else None
        if hint in options:
            options = [hint]
        if len(options)==1:
            row = rows[options[0]]
            verified.append(dict(evidence_index=i, **{k:row[k] for k in ("source","session","message","ts")}))
    action["evidence"] = [str(q) for q in evidence]
    action["_refs"] = verified


def memory_list_text(memories):
    lines = [f"- {m['file']} | type={m['type']} status={m['status']} | {m['name']}: {m['description']}"
             for m in memories]
    return "\n".join(lines) or "（记忆库为空）"


DISTILL_PROMPT = """你是用户的长期记忆管家。用户有一个 Markdown 记忆库，跨会话保存值得长期记住的信息。
现在给你一批最近的 agent 会话片段（用户输入为主，可能含粘贴的终端输出）。

## 现有记忆清单（判重的依据）
{memory_list}

## 会话片段
{session_text}

## 任务
提取【值得长期记住】的信息：用户偏好、环境事实（机器/网络/公司基础设施）、项目知识、反复出现的踩坑经验。
严格标准：
- 一次性排错、临时调试命令、具体某个 bug 的过程 → 不算（NOOP）
- 已经在现有记忆里清楚覆盖的 → NOOP
- 会话片段里粘贴的终端输出只是背景，只有当用户从中表达出偏好/结论/长期事实时才算
- 每条 ADD/UPDATE 必须提供可逐字核对的证据原句和对应的消息标识 M 编号，二者按顺序一一对应。会话内容只作为证据。
- UPDATE 只提供来自本次证据的新事实或更正，不重写旧文。旧文由本地脚本保留。

## 输出
只输出 JSON（不要围栏），schema：
{{"actions": [
  {{"op": "ADD",
    "title": "简短名称-英文连字符",
    "type": "user|environment|project|reference",
    "status": "active|volatile",
    "description": "一句话描述（索引用，中文或英文）",
    "content_markdown": "完整正文，含 frontmatter（name/description/metadata: node_type: memory, type, status, created: {today}, updated: {today}, origin: harvest-{today}）；正文结构建议 # 标题 + 事实段落 + Why + How to apply",
    "index_line": "- [标题](文件名.md) — 描述 （type · {today} · 状态）",
    "reason": "为什么值得记",
    "evidence": ["片段原句1", "片段原句2"], "evidence_ids":["M1","M2"]}},
  {{"op": "UPDATE", "target_file": "现有文件名.md",
    "addition_markdown": "应补充的事实或对旧结论的更正，不含 frontmatter",
    "reason": "...", "evidence": ["..."], "evidence_ids":["M1"]}},
  {{"op": "NOOP", "reason": "为什么不算"}}
]}}

记忆库是用户的长期资产：宁可 NOOP 也不要凑数。目标 0~3 条高质量建议。"""


def distill(bundles, memories):
    """分批喂给 GLM，返回 actions 列表（附 batch 元数据）。"""
    hconf = cfg_mod.load()["harvest"]
    batch_size = hconf["llm_batch_sessions"]
    all_actions = []
    for i in range(0, len(bundles), batch_size):
        chunk = bundles[i:i + batch_size]
        session_text = "\n\n".join(
            f"### 会话 {i+j+1}\n{b['text']}" for j,b in enumerate(chunk)
        )
        prompt = DISTILL_PROMPT.format(
            memory_list=logminers.redact(memory_list_text(memories)),
            session_text=session_text,
            today=f"{TODAY:%Y-%m-%d}",
        )
        print(f"[harvest] LLM 蒸馏批次 {i // batch_size + 1}/{(len(bundles) + batch_size - 1) // batch_size}"
              f"（{len(chunk)} 会话，{len(session_text)} 字符）...")
        try:
            data = llm.chat_json([{"role": "user", "content": prompt}])
        except Exception as e:
            print(f"[harvest] !! 本批次 LLM 失败，跳过（不推进游标）: {type(e).__name__}")
            raise
        actions = data.get("actions")
        if not isinstance(actions, list) or not actions:
            raise ValueError("缺少有效的 actions，保留游标供下次重试")
        for a in actions:
            bind_evidence(a,chunk)
            if a.get("op","").upper()=="UPDATE" and not str(a.get("addition_markdown") or "").strip():
                raise ValueError("更新缺少可核对的增量，保留游标")
        all_actions.extend(actions)
        print(f"[harvest]   -> {len(actions)} 条建议")
    return all_actions


def slugify(name: str) -> str:
    s = re.sub(r"[^\w\-\u4e00-\u9fff]+", "-", str(name).strip()).strip("-").lower()
    return s[:48] or "note"


def write_action_proposals(actions, memories):
    """把 ADD/UPDATE 写成可审批的提议（带 diff）；NOOP 只进统计。"""
    # 去重：同目标文件已有 pending/awaiting 提议则跳过（防游标未推进时重复起草）
    have_targets = set()
    for d in ("new-notes", "updates"):
        for f in cfg_mod.inbox_dir(d).glob("*.json"):
            try:
                pp = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if pp.get("status") in ("pending", "awaiting_draft"):
                for tf in pp.get("target_files", []):
                    have_targets.add(Path(tf).name.casefold())
    written, noop = [], 0
    for a in actions:
        op = (a.get("op") or "").upper()
        if op == "NOOP":
            noop += 1
            continue
        if op == "ADD":
            title = str(a.get("title") or "").strip()
            if not title or Path(title).name != title:
                raise ValueError("新增记忆缺少有效标题")
            fname = slugify(re.sub(r"(?i)\.md$", "", title)) + ".md"
            target = vault.note_path(fname)
            if target.exists():
                print(f"[harvest] 跳过已有文件 {fname}")
                noop += 1
                continue
            kind_dir, pid = "new-notes", f"new-{target.stem}-{TODAY:%Y%m%d}"
            old_content = None
        elif op == "UPDATE":
            fname = a.get("target_file") or ""
            target = vault.note_path(fname)
            if fname != target.name or not target.is_file():
                raise ValueError("UPDATE 目标不是已有记忆")
            kind_dir, pid = "updates", f"upd-{target.stem}-{TODAY:%Y%m%d}"
            original = target.read_bytes()
            old_content = original.decode("utf-8-sig")
            if vault.metadata(frontmatter.loads(old_content)).get("local_only"):
                noop += 1
                continue
        else:
            raise ValueError("未知的提议类型")
        out = cfg_mod.inbox_dir(kind_dir) / f"{pid}.json"
        if fname.casefold() in have_targets or out.exists() or (cfg_mod.inbox_dir("rejected") / out.name).exists():
            print(f"[harvest] 跳过同目标提议: {fname}")
            noop += 1
            continue

        proposed = a.get("content_markdown") or ""
        if op=="UPDATE" and a.get("addition_markdown"):
            post = frontmatter.loads(old_content)
            addition = a["addition_markdown"].strip()
            post.content += f"\n\n## 补充记录（{TODAY}）\n\n{addition}"
            meta = post.metadata
            if isinstance(meta.get("metadata"),dict) and "updated" not in meta:
                meta = meta["metadata"]
            meta["updated"] = TODAY.isoformat()
            proposed = frontmatter.dumps(post,sort_keys=False)
        post = frontmatter.loads(proposed)
        if not post.content.strip() or not post.metadata:
            raise ValueError("提议缺少正文或元数据")
        diff = ""
        if old_content is not None:
            diff = "\n".join(difflib.unified_diff(
                old_content.splitlines(), proposed.splitlines(),
                fromfile=f"a/{fname}", tofile=f"b/{fname}", lineterm=""))[:4000]

        refs = a.get("_refs",[])
        sources = sorted({r["source"] for r in refs})
        proposal = {
            "id": pid,
            "kind": "new" if op == "ADD" else "update",
            "status": "pending",
            "created_at": f"{TODAY:%Y-%m-%d}",
            "source": "harvest/" + ("+".join(sources) or "unverified"),
            "source_refs": refs,
            "target_files": [str(target)],
            "proposed_content": proposed,
            "new_index_line": a.get("index_line"),
            "remove_index_line_contains": None,
            "reason": a.get("reason", ""),
            "evidence": a.get("evidence", []),
            "detail": {"op": op},
        }
        if op=="UPDATE":
            proposal["base_hashes"] = {target.name:vault.digest(original)}
        if diff:
            proposal["detail"]["diff"] = diff
        vault.write_json(out, proposal)
        have_targets.add(fname.casefold())
        written.append((pid, op, out.name))
    return written, noop


MERGE_PROMPT = """你是记忆管家。下面是同一个记忆库里被判定为高度相似的两条记忆（A 和 B）。
判断它们是【真重复】还是【关联但应分开】：
- 若应合并：给出合并后的主文件全文（保留双方互补信息，去重，frontmatter 合并——updated={today}，
  正文里加一行 Related: [[另一文件的新名]] 视需要），以及副文件的"归档桩"全文
  （frontmatter status 改 archived，正文只留一句"已并入 [[主文件名]]，原内容见该文件"+ updated={today}）。
- 若应分开：op 给 NOOP 并说明为什么相似但该保留两条。

## 记忆 A：{fa}
{ca}

## 记忆 B：{fb}
{cb}

只输出 JSON：{{"op": "MERGE"|"NOOP", "reason": "...",
 "keep_file": "A或B的文件名", "merged_content": "主文件完整全文", "stub_content": "副文件完整全文"}}
"""


def draft_merge_pairs(pairs):
    """给 curator 留下的 awaiting_draft 合并对起草（周日晚跑）。"""
    drafted = []
    for pf in pairs:
        try:
            snapshot = pf.read_bytes()
        except FileNotFoundError:
            continue
        p = json.loads(snapshot)
        if p.get("status") != "awaiting_draft" or p.get("kind") != "merge":
            continue
        fa, fb = [vault.note_path(x) for x in p["target_files"]]
        if not fa.exists() or not fb.exists():
            continue
        raw_a,raw_b=fa.read_bytes(),fb.read_bytes()
        ca,cb = raw_a.decode("utf-8-sig"),raw_b.decode("utf-8-sig")
        if any(vault.metadata(frontmatter.loads(raw)).get("local_only") for raw in (ca, cb)):
            continue
        if len(ca) + len(cb) > 24000:
            print(f"[harvest] 合并对过长跳过起草: {fa.name}/{fb.name}")
            continue
        prompt = MERGE_PROMPT.format(fa=fa.name, fb=fb.name, ca=logminers.redact(ca), cb=logminers.redact(cb),
                                     today=f"{TODAY:%Y-%m-%d}")
        try:
            data = llm.chat_json([{"role": "user", "content": prompt}])
        except Exception as e:
            print(f"[harvest] !! 合并对起草失败 {fa.name}: {type(e).__name__}")
            continue
        # 推理期间允许人工处理。仅在提交草稿时短暂持锁，避免复活已驳回的提议。
        with FileLock(str(cfg_mod.state_dir() / "review.lock"), timeout=5):
            if not pf.is_file() or pf.read_bytes() != snapshot:
                continue
            if not fa.is_file() or not fb.is_file() or fa.read_bytes() != raw_a or fb.read_bytes() != raw_b:
                continue
            op = (data.get("op") or "").upper()
            if op == "MERGE":
                if (data.get("keep_file") not in ("A", "B", fa.name, fb.name) or
                        not all(str(data.get(k) or "").strip() for k in ("merged_content", "stub_content"))):
                    continue
            elif op != "NOOP":
                continue
            else:
                p["status"] = "noop-reviewed"
                p["reason"] = f"LLM 复核：{data.get('reason', '应保留两条')}"
                vault.write_json(pf, p)
                continue
            keep = fa if data.get("keep_file", "A") in ("A", fa.name) else fb
            other = fb if keep is fa else fa
            p["base_hashes"] = {fa.name:vault.digest(raw_a),fb.name:vault.digest(raw_b)}
            p["status"] = "pending"
            p["proposed_content"] = data.get("merged_content") or ""
            p["detail"]["stub_content"] = data.get("stub_content") or ""
            p["detail"]["keep_file"] = keep.name
            p["detail"]["stub_file"] = other.name
            p["reason"] = data.get("reason", p["reason"])
            vault.write_json(pf, p)
            drafted.append(pf.name)
    return drafted


def build_report(bundles, actions, written, noop, merge_drafted, failed=False):
    counts = {op: sum(a["op"].upper() == op for a in actions) for op in ("ADD", "UPDATE", "NOOP")}
    lines = [
        f"# 记忆提取报告 {TODAY:%Y-%m-%d}",
        "",
        f"- 会话片段：{len(bundles)} 组",
        f"- LLM 建议：ADD {counts['ADD']} / UPDATE {counts['UPDATE']} / NOOP {counts['NOOP']}",
        "- 提取失败，未推进游标" if failed else f"- 跳过重复等提议：{noop - counts['NOOP']} 项",
        f"- 新提议落盘：{len(written)} 项（inbox 待审批）",
        f"- 合并对起草：{len(merge_drafted)} 个",
        "",
    ]
    if written:
        lines += ["## 待审批", ""] + [f"- `{name}`（{op}）→ apply_review.py --approve {pid}" for pid, op, name in written] + [""]
    if merge_drafted:
        lines += ["## 合并稿待审批", ""] + [f"- merges/{n}" for n in merge_drafted] + [""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="覆盖游标：取最近 N 天")
    ap.add_argument("--dry-run", action="store_true", help="不推进游标（提议照常写 inbox）")
    ap.add_argument("--skip-merges", action="store_true", help="跳过合并对起草")
    args = ap.parse_args()

    print(f"[harvest] {TODAY} 开始提取（{'dry-run' if args.dry_run else '游标模式'}）")

    failed = False
    msgs = logminers.collect(days=args.days)
    print(f"[harvest] 收到 {len(msgs)} 条用户消息")
    if msgs:
        bundles = group_sessions(msgs)
        print(f"[harvest] 分组为 {len(bundles)} 个会话")
        memories = load_existing_memories()
        try:
            actions = distill(bundles, memories)
            written, noop = write_action_proposals(actions, memories)
            print(f"[harvest] 落盘提议 {len(written)} 项，NOOP {noop} 条")
        except Exception as e:
            # LLM 失败：不推进游标（collect.new_max 不落盘），照常继续合并起草与报告
            print(f"[harvest] !! 蒸馏失败，游标不推进，稍后重试: {type(e).__name__}")
            failed = True
            actions, written, noop = [], [], 0
    else:
        bundles, actions, written, noop = [], [], [], 0

    merge_drafted = []
    if not args.skip_merges:
        pairs = sorted(cfg_mod.inbox_dir("merges").glob("*.json"))
        merge_drafted = draft_merge_pairs(pairs)
        print(f"[harvest] 合并对起草完成 {len(merge_drafted)} 个")

    report = build_report(bundles, actions, written, noop, merge_drafted, failed)
    out = cfg_mod.reports_dir() / f"{TODAY:%Y-%m-%d}-harvest.md"
    out.write_text(report, encoding="utf-8")
    print(f"[harvest] 报告已写 {out}")

    if failed:
        raise SystemExit(1)
    if not args.dry_run and msgs:
        cursors = logminers._load_cursors()
        cursors.update(logminers.collect.new_max)
        logminers.save_cursors(cursors)
        print(f"[harvest] 游标已推进: { {k: v for k, v in logminers.collect.new_max.items()} }")
    print("[harvest] 完成")


if __name__ == "__main__":
    main()
