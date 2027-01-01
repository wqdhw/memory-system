"""工作台的只读诊断。自动周报只记录合计，不记录会话、问题或笔记标题。"""
from collections import Counter, defaultdict
import datetime as dt
import json
from pathlib import Path
import re
import sqlite3

import apply_review as review
from lib import catalog, config, daily, layers, monitor, ratings, vault


def references(notes):
    aliases = defaultdict(set)
    for n in notes:
        for key in (n["title"],n["name"],n["file"],Path(n["file"]).stem):
            aliases[key.casefold()].add(n["file"])
    for n in notes:
        for link in n["links"]:
            key = link.strip().rsplit("/",1)[-1].casefold()
            yield n["file"], aliases.get(key,set())


def scan():
    today = dt.date.today()
    notes, skipped = catalog.load_memories()
    marks = ratings.annotate(notes)
    limit = config.load()["curator"]["volatile_stale_days"]
    names = {n["file"]: n["title"] for n in notes}
    findings = []
    def add(kind, why, *files):
        findings.append(dict(kind=kind,why=why,targets=[dict(file=f,title=names[f]) for f in files if f in names]))
    if skipped:
        add("读取失败",f"有 {len(skipped)} 个文件无法解析，请检查 Markdown 元数据")
    if marks["unavailable"]:
        add("标记异常","请检查本机标记文件，暂勿覆盖")
    pending, repeated = Counter(), defaultdict(list)
    for _,p in review.all_proposals():
        if p.get("status") in ("pending","awaiting_draft"):
            pending.update({Path(f).name.casefold() for f in p.get("target_files") or [] if isinstance(f,str)})
    for n in notes:
        fn = n["file"]
        if pending[fn.casefold()] > 1:
            add("审批冲突","多个未处理提议涉及同一份原文，请在收件箱核对顺序",fn)
        if n["status"]=="archived":
            continue
        try:
            meta, body = catalog.note_data(vault.note_path(fn))
        except (ValueError, OSError):
            add("读取失败","文件已变化，请刷新",fn)
            continue
        state = layers.classify(meta,today,limit)
        if state["tier"]==1 or n.get("rating")=="review":
            add("需要复核",state["reason"] if state["tier"] else "手动标记需核实",fn)
        content = re.sub(r"^# .*(?:\n|$)", "", body, count=1)
        text = " ".join(content.split())
        if len(text)>=16:
            repeated[vault.digest(text.encode())].append(fn)
    for group in repeated.values():
        if len(group)>1:
            add("内容重复","标题之外的正文一致。核对适用范围后再决定是否合并",*group)
    broken = Counter()
    for fn,targets in references(notes):
        if len(targets)!=1:
            broken[fn]+=1
    for fn,count in broken.items():
        add("链接待核实",f"{count} 个双链缺少唯一目标，请核对名称",fn)
    board = daily.board()
    if board["skipped"]:
        add("档案异常",f'{board["skipped"]} 份项目档案无法解析')
    for card in board["ready"]:
        if card["blockers"]:
            add("未解决阻碍","核对当前阻碍是否仍存在，解决后更新项目进展",card["file"])
        elif (today-dt.date.fromisoformat(card["verified"][:10])).days>=7:
            add("待跟进","下步计划已有一周未核实，请确认是否仍需执行",card["file"])
    search = dict(requests=0,empty=0,irrelevant=0,available=True)
    try:
        if config.path("state/observations.sqlite3").is_file():
            data = monitor.trace_summary(notes)
            search.update(requests=data["count"],empty=data["empty"],irrelevant=data["irrelevant"])
            counts=Counter()
            for row in data["recent"]:
                for hit in row["top"]:
                    if hit.get("feedback")=="irrelevant" and hit.get("file"):
                        counts[hit["file"]]+=1
            for fn,count in counts.items():
                if count>=2:
                    add("反复不相关",f"近期有 {count} 次不相关反馈，请核对标题、适用范围或版本",fn)
    except (OSError,sqlite3.Error,ValueError,TypeError,KeyError):
        search["available"]=False
    summary=dict(date=str(today),notes=len(notes),ready=len(board["ready"]),held=len(board["held"]),
                 counts=dict(Counter(f["kind"] for f in findings)),search=search)
    return dict(summary=summary,findings=findings)


def snapshot():
    today = dt.date.today()
    monday = today-dt.timedelta(days=today.weekday())
    path = config.reports_dir()/f"quality-{monday}.json"
    if path.is_symlink():
        raise ValueError("请核对报告目录")
    if path.exists():
        try:
            existing = json.loads(path.read_text("utf8"))
            if str(today) in existing:
                return
        except (ValueError,OSError):
            raise ValueError("历史质量报告不可读，请先检查")
    else:
        existing = {}
    existing[str(today)] = scan()["summary"]
    vault.write_json(path,existing)


def report():
    out = scan()
    trend = []
    for path in sorted(config.reports_dir().glob("quality-????-??-??.json"),reverse=True)[:5]:
        if path.is_symlink():
            continue
        try:
            saved = json.loads(path.read_text("utf8"))
            for day,value in saved.items():
                if vault.parse_date(day) and day<out["summary"]["date"]:
                    trend.append(dict(date=day, total=sum(int(n) for n in value["counts"].values())))
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue
    out["trend"] = sorted(trend,key=lambda r:r["date"])[-6:]
    out["failed"] = failed
    return out


failed = False
