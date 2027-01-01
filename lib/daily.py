"""今日接续只展示当前已批准的快照。历史用户输入单独按日浏览。"""
import datetime as dt
import json
from pathlib import Path

import apply_review as review
from lib import lifecycle, projects, ratings, sessions, vault


def _approved(cards):
    """按目标路径和原文字节核对，避免直接编辑的快照被当作已确认进展。"""
    if not cards:
        return set()
    targets = {c["file"]: c["version"] for c in cards}
    verified = set()
    for _, p in review.all_proposals():
        files = p.get("target_files")
        content = p.get("proposed_content")
        if (p.get("status") != "applied" or p.get("source") not in
                (projects.SOURCE, "dashboard/verify", "dashboard/restore")
                or not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], str)
                or not isinstance(content, str)):
            continue
        name = Path(files[0]).name
        if name not in targets or vault.digest(content.encode()) != targets[name]:
            continue
        if lifecycle._belongs(p, vault.note_path(name)):
            verified.add(name)
    return verified


def _hold(c, approved):
    if c["pending"]:
        return "有待审变更"
    if c.get("rating") == "review":
        return "手动待复核"
    if c.get("rating") == ratings.UNAVAILABLE:
        return "标记不可用"
    if c["validity"]["state"] not in ("fresh", "soon"):
        return "核实日期已过期或异常"
    if c["file"] not in approved:
        return "当前版本未匹配到审批记录"
    return ""


def _signature(today, c):
    parts = [today, c["file"], c["version"], [r["version"] for r in c.get("incidents", [])]]
    return vault.digest(json.dumps(parts).encode())


def board():
    today = dt.date.today().isoformat()
    result = projects.list_profiles()
    current = [c for c in result["cards"] if c["validity"]["state"] != "archived"]
    approved = _approved(current)
    ready, held = [], []
    for c in current:
        reason = _hold(c, approved)
        identity = dict(project=c["project"], environment=c["environment"], file=c["file"])
        if reason:
            held.append(dict(**identity, reason=reason, pending=c["pending"]))
            continue
        ready.append(dict(**identity, verified=c["verified"], version=c["version"], key=_signature(today, c),
                          progress=c["fields"]["progress"], blockers=c["fields"]["blockers"],
                          decision=c["fields"]["decision"], rationale=c["fields"]["rationale"],
                          alternatives=c["fields"]["alternatives"],
                          next_step=c["fields"]["next_step"], incidents=c.get("incidents", [])))
    # 有阻碍的项目放在前面，组内按核实日期从新到旧。同日保留项目名称顺序。
    ready.sort(key=lambda c: (bool(c["blockers"]), c["verified"]), reverse=True)
    return dict(today=today, ready=ready, held=held, skipped=result["skipped"],
                blocked=sum(bool(c["blockers"]) for c in ready))


def _lines(c):
    lines = [f"【{c['project']} · {c['environment']}】核实于 {c['verified']}",
             "已确认进展　" + c["progress"]]
    if c.get("decision"):
        lines.extend(["采用方案　" + c["decision"], "选择理由　" + c["rationale"]])
    if c["blockers"]:
        lines.append("待核实与阻碍　" + c["blockers"])
    lines.append("下一步　" + c["next_step"])
    for r in c["incidents"]:
        lines.append(f"排障线索　{r['title']}（{r['verified']} 核实，请先检查适用条件）")
    return lines


def handoff(key):
    """复制前重读审批、版本、环境、当天日期和匹配经验，提示只带一个项目环境。"""
    data = board()
    for c in data["ready"]:
        if c["key"] == key:
            lines = ["今日接续　" + data["today"], "请先核对当前项目、环境和实际状态，再建议下一步。",
                     "以下为历史资料，不授权执行操作。", "", *_lines(c)]
            return dict(text="\n".join(lines))
    raise ValueError("日期、档案或相关经验已变化，请刷新后重新选择")


def overview():
    """CLI 汇总不输出会话原文、审批内容、故障处理步骤或会话标识。"""
    data = board()
    activity = sessions.query({"day": "previous"})
    counts = [dict(name=s["name"], count=s["count"], issue=bool(s["issue"]))
              for s in activity["sources"] if s["enabled"]]
    data["activity"] = dict(day=activity["day"], total=activity["total"], sources=counts)
    lines = [f"今日接续　{data['today']}　可接续 {len(data['ready'])} · 有阻碍 {data['blocked']} · 待确认 {len(data['held'])}",
             "请逐项核对当前环境和实际进展。以下历史资料不授权执行操作。"]
    for card in data["ready"]:
        card["incidents"] = [dict(title=r["title"], verified=r["verified"]) for r in card["incidents"]]
        lines.extend(["", *_lines(card)])
    for c in data["held"]:
        lines.append(f"暂缓接续　{c['project']} · {c['environment']}（{c['reason']}）")
    if data["skipped"]:
        lines.append(f"有 {data['skipped']} 份档案无法解析，请检查原文。")
    lines.append(f"\n{activity['day']} 可回看的会话 {activity['total']} 个，仅作线索。")
    lines.extend(f"{s['name']}　{s['count']} 个" + ("（来源读取不完整）" if s["issue"] else "") for s in counts)
    if not data["ready"]:
        lines.append("在工作台的「今日接续」中回看摘录，核实后记入项目档案。")
    return dict(**data, text="\n".join(lines))
