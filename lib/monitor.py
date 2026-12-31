"""本地检索事件和体检历史。只记录白名单指标，查询、文件名和片段不写入监测库。"""
import datetime as dt
import hashlib
import json
import math
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager

from lib import config

DAY = 86400


def code(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def scope():
    cfg = config.load()
    return code(cfg["basic_memory_project"] + "\n" + cfg["memory_dir"])


@contextmanager
def connect():
    with closing(sqlite3.connect(config.state_dir() / "observations.sqlite3", timeout=2)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS events(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL,
            ts REAL NOT NULL, payload TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_scope ON events(scope,kind,ts)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON events(ts)")
        yield db


def save(kind, payload, stamp=None):
    event = secrets.token_hex(12)
    now = time.time()
    with connect() as db:
        db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                   (event,scope(),kind,stamp if stamp is not None else now,json.dumps(payload,separators=(",",":"))))
        db.execute("DELETE FROM events WHERE kind='search' AND ts<?", (now-30*DAY,))
        db.execute("DELETE FROM events WHERE ts<?", (now-90*DAY,))
    return event


def fetch(kind, days, limit=None):
    with connect() as db:
        rows = db.execute("""SELECT id,ts,payload FROM events
            WHERE scope=? AND kind=? AND ts>=? ORDER BY ts DESC LIMIT ?""",
            (scope(),kind,time.time()-DAY*days,limit or -1)).fetchall()
    return [dict(json.loads(raw), id=i, time=dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"))
            for i,t,raw in rows]


def track_search(rows, channel, ms, mode="lexical", fallback=False):
    if channel not in ("web","cli") or mode not in ("lexical","semantic","hybrid"):
        raise ValueError("检索入口无效")
    try:
        prefix = scope()
        top = [dict(key=code(prefix+r["file"]), score=round(float(r["score"]),3),
                    fields=[f for f in r.get("fields",[]) if f in ("title","description","body","exact","related","semantic")])
               for r in rows[:5]]
        return save("search", dict(channel=channel,mode=mode,fallback=bool(fallback),ms=round(ms,2),count=len(rows),top=top))
    except (sqlite3.Error, OSError):
        # 观测记录不可用时仍可检索。
        return None


def feedback(event, position, value):
    if type(position) is not int or value not in ("opened","useful","irrelevant","clear"):
        raise ValueError("反馈无效")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM events WHERE id=? AND scope=? AND kind='search' AND ts>=?",
                         (event,scope(),time.time()-30*DAY)).fetchone()
        if not row:
            raise ValueError("检索记录不存在或已过期")
        obj = json.loads(row[0])
        if not 0 <= position < len(obj["top"]):
            raise ValueError("候选位置无效")
        result = obj["top"][position]
        if value=="opened":
            result["opened"] = True
        elif value=="clear":
            result.pop("feedback",None)
        else:
            result["feedback"] = value
        db.execute("UPDATE events SET payload=? WHERE id=?", (json.dumps(obj),event))
    return {"ok":True}


def trace_summary(memories):
    events = fetch("search",7)
    today = dt.date.today()
    days = {(today-dt.timedelta(days=i)).isoformat():0 for i in reversed(range(7))}
    stats = dict(count=0,empty=0,web=0,cli=0,fallbacks=0,opened=0,useful=0,irrelevant=0)
    prefix = scope()
    keys = {code(prefix+m["file"]):m["file"] for m in memories}
    times, latest = [], []
    for row in events:
        day = row["time"][:10]
        if day not in days:
            continue
        days[day] += 1
        stats["count"] += 1
        stats["fallbacks"] += int(row.get("fallback",False))
        stats[row["channel"]] += 1
        stats["empty"] += int(row["count"]==0)
        times.append(row["ms"])
        for top in row["top"]:
            top["file"] = keys.get(top["key"])
            stats["opened"] += int(top.get("opened",False))
            if top.get("feedback"):
                stats[top["feedback"]] += 1
        if len(latest)<30:
            latest.append(row)
    times.sort()
    stats["p95"] = times[math.ceil(.95*len(times))-1] if times else None
    return dict(**stats,days=days,recent=latest)


def suite_id(cases):
    return code(json.dumps([[r["q"],r["expect"]] for r in cases],ensure_ascii=False))


def save_health(result, cases, index, elapsed=None, stamp=None):
    if len(cases)!=len(result["results"]) or not cases:
        raise ValueError("题集已更改，请重新体检")
    flags = []
    for case,r in zip(cases,result["results"]):
        if case["q"]!=r["q"] or case["expect"].removesuffix(".md")!=r["expect"].removesuffix(".md"):
            raise ValueError("题集已更改，请重新体检")
        flags.append({"local":bool(r.get("local_hit")), "raw":bool(r.get("hit")),
                      "rank":r.get("rank_in_real"), "failed":bool(r.get("error"))})
    metrics = {k:result.get(k) for k in ("total","errors","hits","local1","recall1","recall1_real","recall3")}
    return save("health",dict(**metrics, suite=suite_id(cases),cases=flags,seconds=elapsed,
                              algorithm="lexical-bilingual-1" if elapsed is not None else None,
                              index=index.get("signature"),ready=index.get("ready"),
                              files=index.get("total"),version="0.3" if elapsed is not None else "导入"),stamp)


def health_history():
    rows=fetch("health",90,100)
    try:
        cases=json.loads(config.path("eval_golden.json").read_text("utf-8-sig"))
        current=suite_id(cases)
    except (OSError,ValueError,TypeError,KeyError):
        cases,current=[],None
    for row in rows:
        row["same_suite"]=row["suite"]==current
        for i,r in enumerate(row["cases"]):
            if row["same_suite"]:
                r["q"]=cases[i]["q"]
    return rows
