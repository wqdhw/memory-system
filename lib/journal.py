"""跨来源的工作时间线。审批历史和会话线索分别读取、标注。"""
import datetime as dt
import json
import re
import sqlite3
import time

import apply_review as review
from lib import config, daily, lifecycle, projects, retrieval, sessions, vault


def history(start, end):
    """仅使用本库项目档案实际批准的时间和正文，恢复与重新核实不算新进展。"""
    events = []
    for _, p in review.all_proposals():
        if p.get("source") != projects.SOURCE or p.get("status") != "applied":
            continue
        try:
            when = dt.datetime.fromisoformat(p["applied_at"])
            if not start <= when.date() <= end or len(p["target_files"]) != 1:
                continue
            path = vault.note_path(p["target_files"][0])
            if not lifecycle._belongs(p, path):
                continue
            card = projects._parse(path, p["proposed_content"].encode("utf8"))
        except (KeyError, TypeError, ValueError, AttributeError, OSError):
            continue
        events.append(dict(**card, previous=(p.get("base_hashes") or {}).get(path.name), time=when.strftime("%Y-%m-%d %H:%M"), links=p.get("source_refs") or []))
    return sorted(events, key=lambda r: (r["time"], r["version"]), reverse=True)


def entries(start, end):
    sources = config.load(refresh=True)["harvest"]["sources"]
    now = int(time.time()*1000)
    rows, issues = {}, []
    for source, name in sessions.SOURCES.items():
        opt = sources.get(source, {})
        if not opt.get("enabled"):
            continue
        problems = set()
        try:
            for sid, item in sessions._entries(source, opt, problems, now):
                day = item["time"][:10]
                if not start.isoformat() <= day <= end.isoformat():
                    continue
                thread = vault.digest(json.dumps([source, sid], ensure_ascii=False).encode())
                key = (source, thread, day, item["text"])
                if key not in rows or item["ts"] > rows[key]["ts"]:
                    rows[key] = dict(**item, day=day, source=source, name=name, thread=thread)
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
            problems.add("读取失败")
        if problems:
            issues.append(name)
    return sorted(rows.values(), key=lambda r: r["ts"], reverse=True), issues


def in_scope(text, profile):
    """要求两个不重叠的完整名称。字母、数字、汉字和编号连接符都算名字的一部分。"""
    text = retrieval.normalize(text)
    def spans(key):
        label = retrieval.normalize(profile[key])
        return [m.span() for m in re.finditer(r"(?<![\w.-])"+re.escape(label)+r"(?![\w.-])", text)]
    return any(a >= d or c >= b for a,b in spans("project") for c,d in spans("environment"))


def timeline(data):
    q, page, target = data.get("q", ""), data.get("page", 1), data.get("file", "")
    if (not isinstance(q, str) or len(q) > 120 or type(page) is not int or not 1 <= page <= 10000
            or not isinstance(target, str)):
        raise ValueError("请检查筛选条件")
    today = dt.date.today()
    start = today - dt.timedelta(days=sessions.DAYS-1)
    profiles = daily.board()["ready"]
    profile = next((c for c in profiles if c["file"] == target), None)
    if target and not profile:
        raise ValueError("项目状态已变化，请重新打开时间线")
    choices = [dict(file=c["file"], label=f"{c['project']} · {c['environment']}") for c in profiles]
    events, linked = [], set()
    terms = retrieval.normalize(q).split()
    for c in history(start, today):
        if target and c["file"] != target:
            continue
        for ref in c["links"]:
            if isinstance(ref, dict):
                linked.add((str(ref.get("source")), str(ref.get("ts")), str(ref.get("message"))))
        label = f"{c['project']} · {c['environment']}"
        text = c["fields"]["progress"]
        if all(t in retrieval.normalize(label+" "+text) for t in terms):
            events.append(dict(time=c["time"], name=label, text=text, kind="approved"))
    items, issues = entries(start, today)
    groups = {}
    for item in items:
        text = retrieval.normalize(item["text"])
        if not all(t in text for t in terms):
            continue
        match = (item["name"], str(item["ts"]), item["ref"][:12]) in linked
        if profile and not match:
            if not in_scope(text, profile):
                continue
        k = item["thread"], item["day"]
        if k not in groups:
            groups[k] = dict(time=item["time"], name=item["name"], source=item["source"],
                             thread=item["thread"], text=item["text"], kind="hint", count=0, links=0)
        groups[k]["count"] += 1
        groups[k]["links"] += int(match)
    events.extend(groups.values())
    events.sort(key=lambda r: r["time"], reverse=True)
    return dict(events=events[(page-1)*20:page*20], page=page, total=len(events), profiles=choices,
                issues=issues, sources=len({k["source"] for k in groups.values()}))


def decisions():
    """历史记录保留当时采用的版本，另列当前可用的选择，避免倒推有效状态。"""
    current = {c["file"]: c for c in daily.board()["ready"]}
    events = history(dt.date.min, dt.date.today())
    def choice(e):
        return tuple(e["fields"][k] for k in ("decision", "rationale", "alternatives"))
    choices = {(e["file"], e["version"]): choice(e) for e in events}
    rows, marked = [], set()
    for event in events:
        name = event["file"]
        decision, reason, other = value = choice(event)
        if not decision or choices.get((name, event["previous"])) == value:
            continue
        card = current.get(name)
        active = bool(card and name not in marked and card["decision"] == decision
                      and card["rationale"] == reason and card["alternatives"] == other)
        if active:
            marked.add(name)
        rows.append(dict(project=event["project"], environment=event["environment"], time=event["time"],
                         active=active, decision=decision, rationale=reason, alternatives=other))
    rows.sort(key=lambda row: not row["active"])
    return dict(rows=rows)
