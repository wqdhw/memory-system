"""按本机自然日汇总审批事实。线索仅在工作台按需加载，不写入报告正文。"""
from collections import Counter
import datetime as dt
import threading

from filelock import FileLock
from lib import config, daily, journal, vault


def period(day, weekly):
    start = day - dt.timedelta(days=day.weekday()) if weekly else day
    return start, min(dt.date.today(), start + dt.timedelta(days=6)) if weekly else day


def build(day, weekly, hints=True):
    start, end = period(day, weekly)
    past = journal.history(dt.date.min, end)
    events = [e for e in past if e["time"][:10] >= start.isoformat()]
    known = {(e["file"], e["version"]):set(e["fields"]["progress"].splitlines()) for e in past}
    ready = {c["file"]: c for c in daily.board()["ready"]}
    label = "工作周报" if weekly else "工作小结"
    span = f"{start} 至 {end}" if weekly else str(day)
    lines = [f"{label}　{span}", "按档案批准日期整理，以下为期间记录。"]
    grouped, excluded = {}, set()
    for row in events:
        if row["file"] not in ready:
            excluded.add(row["file"])
            continue
        grouped.setdefault(row["file"], []).append(row)
    for file, rows in grouped.items():
        current = ready[file]
        lines.extend(["", f"【{current['project']} · {current['environment']}】"])
        seen = set()
        for r in reversed(rows):
            previous = known.get((file, r["previous"]), set())
            for value in r["fields"]["progress"].splitlines():
                key = " ".join(value.split())
                if key and value not in previous and key not in seen:
                    lines.append(f"{r['time'][:10]}  {value}")
                    seen.add(key)
        if not seen:
            lines.append("本期更新了档案，未新增进展。")
        # 审批时间只有分钟精度。同分钟内多次变更时，不能靠版本摘要猜先后。
        last = [r for r in rows if r["time"] == rows[0]["time"]]
        latest = next((r for r in last if r["version"] == current["version"]), None)
        if not latest and len(last) == 1:
            latest = last[0]
        if latest:
            for key, title in (("blockers", "当时的阻碍"), ("next_step", "当时的下一步")):
                if latest["fields"][key]:
                    lines.append(title+"　"+latest["fields"][key])
        else:
            lines.append("同一分钟存在多次更新，请核对时间线。")
    if not grouped:
        lines.append("这段时间没有可列入的已批准进展。")
    data = dict(start=str(start), end=str(end), count=len(grouped), excluded=len(excluded),
                text="\n".join(lines), topics=[], clues=[], issues=[], total=0)
    if hints:
        items, data["issues"] = journal.entries(start, end)
        topics = Counter(t for m in items for t in m["topics"])
        data["topics"] = [dict(name=k, count=v) for k, v in topics.most_common(6)]
        groups = {}
        for m in items:
            key = (m["day"], m["thread"])
            if key not in groups:
                groups[key] = {k:m[k] for k in ("day", "time", "text", "name", "source", "thread")}
                groups[key]["count"] = 0
            groups[key]["count"] += 1
        data.update(total=len(groups), clues=list(groups.values())[:12])
    return data


def preview(data):
    today = dt.date.today()
    day = data.get("date", today.isoformat())
    weekly = data.get("weekly", False)
    if not isinstance(day, str) or not vault.parse_date(day) or str(vault.parse_date(day)) != day or type(weekly) is not bool:
        raise ValueError("请检查报告日期")
    date = dt.date.fromisoformat(day)
    if not 0 <= (today-date).days < 30:
        raise ValueError("请选择近 30 天的日期")
    return build(date, weekly)


def scheduled(now):
    """18 时后生成当日及本周截至当日的草稿，次日启动补最近一日。"""
    today = now.date()
    previous = today - dt.timedelta(days=1)
    dates = [previous, today] if now.hour >= 18 else [previous]
    out = config.reports_dir() / "work"
    out.mkdir(exist_ok=True)
    if out.is_symlink() or out.resolve().parent != config.reports_dir().resolve():
        raise ValueError("请检查工作报告目录")
    with FileLock(str(config.state_dir() / "review.lock"), timeout=3):
        for day in dates:
            for weekly in (False, True):
                start, _ = period(day, weekly)
                # 同一周仅写最新一期，避免将今天的内容倒写到昨日的日报。
                if weekly and day != dates[-1] and start == period(dates[-1], True)[0]:
                    continue
                end_day = day
                if weekly and day < today and day.weekday() != 6:
                    continue
                data = build(end_day, weekly, hints=False)
                dest = out / (("week-" if weekly else "day-")+str(start)+".txt")
                if dest.is_symlink():
                    raise ValueError("请检查报告文件")
                if data["count"] or dest.exists():
                    content = data["text"] + "\n"
                    if not dest.exists() or dest.read_text("utf8") != content:
                        vault.atomic_write(dest, content)


def worker():
    pause = threading.Event()
    while True:
        try:
            scheduled(dt.datetime.now())
        except Exception:
            # 调度错误只标记状态，不把包含私人路径的异常写入日志。
            global failed
            failed = True
        else:
            failed = False
        from lib import quality
        try:
            quality.snapshot()
            quality.failed = False
        except Exception:
            quality.failed = True
        pause.wait(900)


failed = False
