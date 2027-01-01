"""项目线索由精确名称、已批准引用和当前会话共同提供，不能自动写入。"""
from collections import defaultdict
import datetime as dt

from lib import daily, drafts, journal, sessions


def _link(item):
    return item["name"], str(item["ts"]), item["ref"][:12]


def _candidate(items, ready, links):
    matches, cited = set(), set()
    for item in items:
        cited.update(links.get(_link(item), ()))
        matches.update(k for k,c in ready.items() if journal.in_scope(item["text"], c))
    possible = cited | matches
    analysis = drafts._analyse(items)
    names = {k:{r["value"] for r in analysis["candidates"][k]} for k in ("project", "environment")}
    labels = {k:next(iter(v)) if len(v)==1 else "" for k,v in names.items()}
    for k,c in ready.items():
        if all(c[key]==labels[key] for key in labels):
            possible.add(k)
    if not possible and not names["project"]:
        return None
    conflict = len(possible)>1 or any(len(v)>1 for v in names.values())
    if len(possible)==1:
        c = ready[next(iter(possible))]
        for key in labels:
            explicit = [r["value"] for r in analysis["candidates"][key] if r["reason"]=="明确名称"]
            if explicit and c[key] not in explicit:
                conflict = True
    if conflict:
        return dict(kind="ambiguous", reason="涉及多个名称或环境，请拆开选择", project="", environment="")
    if possible:
        return dict(kind="match", file=c["file"], project=c["project"], environment=c["environment"],
                    reason="档案引用过这里的摘录" if cited else "匹配已核实的项目和环境")
    return dict(kind="new", **labels, reason="从文字识别，请补齐并检查名称")


def suggest():
    today = dt.date.today()
    start = today-dt.timedelta(days=sessions.DAYS-1)
    ready = {c["file"]: c for c in daily.board()["ready"]}
    items, issues = journal.entries(start, today)
    groups, links = defaultdict(list), defaultdict(set)
    for event in journal.history(start, today):
        if event["file"] in ready:
            for r in event["links"]:
                if isinstance(r, dict):
                    links[(str(r.get("source")),str(r.get("ts")),str(r.get("message")))].add(event["file"])
    for item in items:
        groups[item["thread"],item["day"]].append(item)
    rows = []
    for messages in groups.values():
        answer = _candidate(messages, ready, links)
        if answer:
            first = messages[0]
            rows.append(dict(**answer, name=first["name"], time=first["time"], source=first["source"],
                             thread=first["thread"], count=len(messages)))
    return dict(rows=rows, total=len(groups), issues=issues)


def handle(data):
    if data.get("action")=="network":
        from lib import relations
        return relations.network()
    if data.get("action")=="quality":
        from lib import quality
        return quality.report()
    if data.get("action") in ("peers", "handover"):
        from work_context import bridge
        return bridge(data)
    if data.get("action") in ("preferences", "preference"):
        from lib import preferences
        return preferences.suggestions() if data["action"]=="preferences" else preferences.propose(data)
    if data.get("action") == "layers":
        from lib import layers
        return layers.inventory()
    if data.get("action") == "suggest":
        return suggest()
    raise ValueError("未知整理操作")
