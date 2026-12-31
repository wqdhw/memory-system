"""同一份本地语料上比较三条检索路径，不发网络请求，不写用户检索事件。"""
import json
import statistics
import time
from pathlib import Path

from lib import config, hybrid, monitor, retrieval, semantic

GROUPS = ("original", "named", "weak", "english", "negative", "additional", "other")


def suite():
    golden = json.loads(config.path("eval_golden.json").read_text("utf-8-sig"))
    if not isinstance(golden, list) or not golden:
        raise ValueError("请先配置非空的 eval_golden.json")
    cases = [dict(group="original", q=r["q"], expect=r["expect"]) for r in golden]
    extra = config.path("eval_challenge.json")
    ignored = False
    if extra.is_file():
        data = json.loads(extra.read_text("utf-8-sig"))
        if data.get("base") == monitor.suite_id(golden):
            cases += data["cases"]
        else:
            ignored = True
    for row in cases:
        negative = row["group"] in ("negative","other")
        if (row["group"] not in GROUPS or not isinstance(row["q"], str) or not row["q"].strip()
                or (negative and row["expect"] is not None)
                or (not negative and (not isinstance(row["expect"], str) or not row["expect"]))):
            raise ValueError("评测题的分组、问题或目标无效")
    return cases, ignored


def suite_id(cases):
    return monitor.code(json.dumps([[r["group"], r["q"], r["expect"]] for r in cases], ensure_ascii=False))


def scores(rows):
    pos = [r for r in rows if not r["negative"]]
    neg = [r for r in rows if r["negative"]]
    modes = {}
    for key in hybrid.MODES:
        modes[key] = dict(top1=sum(r[key] == 1 for r in pos),
                          top3=sum(0 < r[key] <= 3 for r in pos),
                          empty=sum(r[key] == 0 for r in neg))
    return dict(count=len(pos), negatives=len(neg), modes=modes)


def compare():
    cases, ignored = suite()
    start = time.perf_counter()
    docs = semantic.snapshot()
    index = semantic.Index(docs)
    results = []
    times = {mode:[] for mode in hybrid.MODES}
    files = {Path(m["file"]).stem for m,body in docs.values()}
    for case in cases:
        expect = Path(case["expect"]).stem if case["expect"] else None
        if expect is not None and expect not in files:
            raise ValueError("评测题的目标文件已移走，请更新题集")
        q = case["q"].strip()
        t0 = time.perf_counter()
        lexical = retrieval.rank(q, docs.values())
        t1 = time.perf_counter()
        allowed = {r["file"] for r in lexical} if retrieval.identifiers(q) else None
        t2 = time.perf_counter()
        meaning = index.rank(q, allowed) if allowed != set() else []
        t3 = time.perf_counter()
        combined = hybrid.fuse(lexical, meaning)
        t4 = time.perf_counter()
        times["lexical"].append(t1-t0)
        times["semantic"].append(t3-t2 + (t2-t0 if allowed is not None else 0))
        times["hybrid"].append(t4-t0)
        entry = dict(group=case["group"], negative=expect is None)
        for name, rows in zip(hybrid.MODES, (lexical,meaning,combined)):
            names = [Path(r["file"]).stem for r in rows]
            entry[name] = len(rows) if expect is None else names.index(expect)+1 if expect in names else 0
        results.append(entry)
    if docs.keys() != semantic.snapshot().keys() or suite()[0] != cases:
        raise ValueError("题集或记忆库已改变，请重新对比")
    groups = {k:scores([r for r in results if r["group"]==k]) for k in GROUPS if any(r["group"]==k for r in results)}
    payload = dict(suite=suite_id(cases), signature=semantic.fingerprint(docs), algorithm=hybrid.ALGORITHM,
                   total=scores(results), groups=groups, rows=results, ignored=ignored,
                   median={k:round(statistics.median(t)*1000,2) for k,t in times.items()},
                   seconds=round(time.perf_counter()-start,2))
    monitor.save("compare", payload)
    return payload


def latest(status):
    records = monitor.fetch("compare",90,1)
    if not records:
        return None
    row = records[0]
    try:
        cases, ignored = suite()
        same = suite_id(cases) == row["suite"]
    except (OSError, KeyError, ValueError, TypeError):
        same = False
    row["current"] = (same and status.get("ready") and row["signature"] == status.get("signature")
                      and row["algorithm"] == hybrid.ALGORITHM)
    if same:
        for item, case in zip(row["rows"], cases):
            item["q"] = case["q"]
    return row


if __name__ == "__main__":
    result = compare()
    print(json.dumps({k:v for k,v in result.items() if k != "rows"}, ensure_ascii=False, indent=2))
