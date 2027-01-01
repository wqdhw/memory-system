"""按用途分层。过期或日期异常的快照在查询时降权，审批前不改原文。"""
import datetime as dt

from lib import catalog, config, lifecycle, ratings, vault


def classify(meta, today, days):
    state = str(meta.get("status", "active")).lower()
    category = str(meta.get("type", "other")).lower()
    layer = ("经验" if meta.get("incident_profile") or category in ("procedure","skill") else
             "偏好" if category in ("preference","user") else
             "工作" if state=="volatile" or meta.get("work_profile") else "长期知识")
    if state == "archived":
        return dict(layer=layer, tier=2, reason="已归档")
    if state == "volatile":
        age = vault.snapshot_age(meta, today)
        window = lifecycle.window(age, days, today)
        if window["state"] not in ("soon","fresh"):
            return dict(layer=layer, tier=1, reason="核实日期异常" if age is None or age<0 else f"已过期 {age-days} 天")
        return dict(layer=layer, tier=0, reason=f"有效至 {window['until']}")
    return dict(layer=layer, tier=0, reason="长期保留")


def inventory():
    memories, skipped = catalog.load_memories()
    today = dt.date.today()
    limit = config.load()["curator"]["volatile_stale_days"]
    ratings.annotate(memories)
    rows = []
    for m in memories:
        try:
            meta, _ = catalog.note_data(vault.note_path(m["file"]))
            state = classify(meta, today, limit)
        except (ValueError, OSError):
            skipped.append(m["file"])
            continue
        if m.get("rating")=="review" and not state["tier"]:
            state.update(tier=1, reason="手动待复核")
        rows.append(dict(**state, file=m["file"], title=m["title"]))
    return dict(rows=rows, skipped=len(skipped), days=limit)


def prioritize(results):
    today = dt.date.today()
    limit = config.load()["curator"]["volatile_stale_days"]
    def tier(row):
        if row.get("rating") == "review":
            return 3
        try:
            meta, _ = catalog.note_data(vault.note_path(row["file"]))
            info = classify(meta, today, limit)
        except Exception:
            return 2
        if info["tier"]:
            row["age_notice"] = info["reason"]
        return info["tier"]
    # 稳定排序保留每个层次内的召回顺序。保留全部匹配项，便于显式回查。
    return sorted(results, key=tier)
