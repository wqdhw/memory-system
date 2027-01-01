"""快照复核、审批版本和可撤回的恢复提议。只把新草稿送进收件箱。"""
import datetime as dt
import difflib
import re
import secrets
from pathlib import Path

import frontmatter
import yaml
from filelock import FileLock

import apply_review as review
from lib import config, vault


def window(age, limit, today):
    """最后有效日含当天，与 curator 的 age > limit 归档条件一致。"""
    if age is None or age < 0:
        return dict(state="unknown" if age is None else "future", remaining=None, until=None)
    days = limit - age
    state = "expired" if days < 0 else "soon" if days <= 7 else "fresh"
    return dict(state=state, remaining=days, until=(today + dt.timedelta(days=days)).isoformat())


def annotate(memories, proposals, days, today):
    pending = {}
    for item in proposals:
        if item["status"] == "pending":
            for name in set(item["files"]):
                pending.setdefault(name.casefold(), []).append(item["id"])
    stats = dict(due=0, soon=0, conflict=0)
    for m in memories:
        ids = pending.get(m["file"].casefold(), [])
        m["pending"] = ids
        if len(ids) > 1:
            stats["conflict"] += 1
        if m["status"] == "volatile":
            info = window(m["age"], days, today)
            m["validity"] = info
            stats["soon"] += int(info["state"] == "soon")
            stats["due"] += int(info["state"] in ("expired", "unknown", "future"))
    return stats


def _field(node, name):
    if not isinstance(node, yaml.MappingNode):
        raise ValueError("请先检查记忆的 YAML 元数据")
    entries = [v for k, v in node.value if k.value == name]
    if len(entries) > 1:
        raise ValueError("元数据存在重复字段，请先人工核对")
    return entries[0] if entries else None


def verification(raw, today):
    """只替换日期标量或插入一个键，保留注释、正文、BOM 和原有换行。"""
    text = raw.decode("utf-8")
    match = re.match(r"^\ufeff?---[ \t]*(\r?\n)(.*?)(?=^---[ \t]*\r?$)", text, re.S | re.M)
    if not match:
        raise ValueError("请先补全 Markdown 的 YAML 元数据")
    try:
        post = frontmatter.loads(text.lstrip("\ufeff"))
        root = yaml.compose(match[2], Loader=yaml.SafeLoader)
        outer = _field(root, "last_verified")
        nested = _field(root, "metadata")
        inner = _field(nested, "last_verified") if isinstance(nested, yaml.MappingNode) else None
        if outer is not None and inner is not None:
            raise ValueError("内外层均有核实日期，请先人工核对")
        meta = vault.metadata(post)
        if str(meta.get("status", "")).lower() != "volatile":
            raise ValueError("仅快照可以发起日期复核")
        if vault.parse_date(meta.get("last_verified")) == today:
            raise ValueError("今天已核实过这条快照")
        node = outer or inner
        value = today.isoformat()
        if node is not None:
            if not isinstance(node, yaml.ScalarNode) or node.style in ("|", ">"):
                raise ValueError("核实日期格式复杂，请先人工核对")
            start = match.start(2) + node.start_mark.index
            end = match.start(2) + node.end_mark.index
            result = text[:start] + (' ' if start == end else '') + value + text[end:]
        else:
            # 优先放在现有嵌套块；流式映射不就地改写。
            parent = nested if isinstance(nested, yaml.MappingNode) and not nested.flow_style else root
            if parent.flow_style or not parent.value:
                raise ValueError("请先将元数据改为普通 YAML 块")
            first = parent.value[0][0].start_mark
            start = match.start(2) + first.index
            result = text[:start] + "last_verified: " + value + match[1] + " " * first.column + text[start:]
        check = frontmatter.loads(result.lstrip("\ufeff"))
        if check.content != post.content or vault.metadata(check) != {**meta, "last_verified":today}:
            raise ValueError("无法仅更新核实日期，请检查元数据")
        return result
    except yaml.YAMLError as exc:
        raise ValueError("无法安全更新核实日期，请检查元数据") from exc


def _target(name):
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError("记忆文件名无效")
    path = vault.note_path(name)
    if not path.is_file():
        raise ValueError("记忆不存在或已移走")
    return path


def _belongs(p, path):
    try:
        return any(vault.note_path(t) == path for t in p["target_files"])
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _backup(pid, path):
    root = config.path("inbox/applied-backups")
    folder = root / pid
    source = folder / path.name
    if (Path(pid).name != pid or pid in ("", ".", "..") or folder.is_symlink()
            or source.is_symlink() or root.is_symlink() or not source.is_file()
            or source.resolve().parent.parent != root.resolve()):
        return None
    return source.read_bytes()


def versions(path, current):
    """只使用与当前文件绑定的已批准提议及其原件。合并的两个目标分别取值。"""
    seen = {vault.digest(current)}
    applied = [p for _, p in review.all_proposals() if p.get("status") == "applied" and _belongs(p, path)]
    for p in sorted(applied, key=lambda p: str(p.get("applied_at", "")), reverse=True):
        try:
            detail = p.get("detail") or {}
            body = p.get("proposed_content")
            if p.get("kind") == "merge":
                if vault.note_path(detail["stub_file"]) == path:
                    body = detail.get("stub_content")
                elif vault.note_path(detail["keep_file"]) != path:
                    continue
            elif len(p["target_files"]) != 1:
                continue
            after = body.encode("utf-8") if isinstance(body, str) else None
            before = _backup(p["id"], path)
            if before is not None and p.get("base_hashes", {}).get(path.name, vault.digest(before)) != vault.digest(before):
                before = None
            for side, data in (("after", after), ("before", before)):
                if not data:
                    continue
                key = vault.digest(data)
                if key not in seen:
                    seen.add(key)
                    yield dict(key=key, proposal=p["id"], side=side, kind=p["kind"],
                               time=p.get("applied_at") or p.get("created_at", "")), data
        except (KeyError, TypeError, AttributeError, ValueError, OSError):
            continue


def _version(path, current, key):
    for info, raw in versions(path, current):
        if info["key"] == key:
            return info, raw
    raise ValueError("历史版本不可用或内容已变化，请重新打开记忆")


def note(name):
    path = _target(name)
    raw = path.read_bytes()
    post = frontmatter.loads(raw.decode("utf-8-sig"))
    return dict(body=post.content, version=vault.digest(raw), status=vault.metadata(post).get("status"),
                history=[info for info, _ in versions(path, raw)])


def compare(name, key):
    path = _target(name)
    raw = path.read_bytes()
    info, target = _version(path, raw, key)
    changes = difflib.unified_diff(raw.decode("utf-8-sig").splitlines(),
                                   target.decode("utf-8-sig").splitlines(),
                                   fromfile="当前版本", tofile="拟恢复版本", lineterm="")
    return dict(**info, version=vault.digest(raw), diff="\n".join(changes), body=target.decode("utf-8-sig"))


def propose(data):
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        path = _target(data["file"])
        current = path.read_bytes()
        base = vault.digest(current)
        if data.get("version") != base:
            raise ValueError("阅读后原文已变动，请重新打开并核对")
        if any(p.get("status") == "pending" and _belongs(p, path) for _,p in review.all_proposals()):
            raise ValueError("该文件已有待审批提议，请先在收件箱处理")
        now = dt.datetime.now()
        action = data["action"]
        if action == "verify":
            body = verification(current, now.date())
            detail = dict(op="VERIFY", verified_on=now.date().isoformat())
            reason = f"人工复核快照，核实日期拟更新为 {now:%Y-%m-%d}。正文保持不变。"
        elif action == "restore":
            info, raw = _version(path, current, data.get("key"))
            body = raw.decode("utf-8")
            detail = dict(op="RESTORE", origin=info)
            label = "审批前" if info["side"] == "before" else "审批后"
            reason = f"恢复 {info['time']} {label}的单条记忆，含当时的状态和核实日期。请核对与当前版本的差异。"
        else:
            raise ValueError("操作无效")
        pid = action + "-" + secrets.token_hex(10)
        proposal = dict(id=pid, kind="update", status="pending", source="dashboard/" + action,
                        created_at=now.isoformat(timespec="seconds"), target_files=[str(path)],
                        proposed_content=body, reason=reason, detail=detail, base_hashes={path.name:base})
        # 复用审批入口的元数据、路径和索引检查。此处只写提议。
        review.prepare(proposal)
        vault.write_json(config.inbox_dir("updates") / f"{pid}.json", proposal)
        return dict(id=pid, message="已生成待审提议，原文尚未改变")


def validate_proposal(proposal, path, current, body):
    """审批时再次确认复核提议只改日期，恢复内容与现有历史记录一致。"""
    detail = proposal.get("detail") or {}
    if (proposal.get("kind") != "update" or current is None or
            proposal.get("base_hashes", {}).get(path.name) != vault.digest(current)):
        raise ValueError("原文版本不匹配，请重新起草")
    if proposal["source"] == "dashboard/verify":
        day = vault.parse_date(detail.get("verified_on"))
        if day is None or day > dt.date.today() or verification(current, day) != body:
            raise ValueError("复核内容不一致，请重新起草")
    else:
        info, raw = _version(path, current, detail["origin"]["key"])
        if raw != body.encode("utf-8") or info != detail["origin"]:
            raise ValueError("历史内容不一致，请重新起草")
