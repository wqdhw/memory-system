"""隔离进程内批量执行 Basic Memory 的本地检索，避免每道题重新启动 CLI。"""
import asyncio
import json
from pathlib import Path

from lib import config


def measure(case, items):
    expect = Path(case["expect"]).stem
    names = [Path(i.get("file_path") or i.get("entity") or "").stem for i in items]
    index = Path(config.load()["memory_index_file"]).stem.casefold()
    real = list(dict.fromkeys(n for n in names if n and n.casefold() != index))
    top = names[0] if names else ""
    return dict(q=case["q"], expect=expect, top=top, top_real=next(iter(real), ""),
                score=round(items[0].get("score") or 0, 3) if items else 0,
                hit=top == expect, hit1_real=real[:1] == [expect], hit3=expect in real[:3],
                rank_in_real=real.index(expect) + 1 if expect in real else None)


async def run(cases):
    from basic_memory.mcp.tools import search_notes
    from lib.catalog import search
    rows = []
    for case in cases:
        try:
            data = await asyncio.wait_for(search_notes(query=case["q"], project=config.load()["basic_memory_project"],
                                                      output_format="json", page_size=10, page=1), timeout=30)
            if hasattr(data, "model_dump"):
                data = data.model_dump()
            rows.append(measure(case, data["results"]))
        except Exception as exc:
            rows.append(dict(q=case["q"], expect=case["expect"], error=type(exc).__name__))
        names = [Path(m["file"]).stem for m in search(case["q"])]
        rows[-1]["local_top"] = names[0] if names else ""
        rows[-1]["local_hit"] = names[:1] == [Path(case["expect"]).stem]
    valid = [r for r in rows if "error" not in r]

    def pct(key):
        return round(100 * sum(r[key] for r in valid) / len(valid)) if valid else None

    return dict(local1=round(100 * sum(r["local_hit"] for r in rows) / len(rows)) if rows else None,
                recall1=pct("hit"), recall1_real=pct("hit1_real"), recall3=pct("hit3"),
                total=len(rows), errors=len(rows)-len(valid), hits=sum(r["hit"] for r in valid), results=rows)


if __name__ == "__main__":
    from basic_memory.cli.commands.command_utils import run_with_cleanup
    from basic_memory.cli.commands.routing import force_routing
    cases = json.loads(config.path("eval_golden.json").read_text("utf-8-sig"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("请至少提供一道评测题")
    with force_routing(local=True, cloud=False):
        result = run_with_cleanup(run(cases))
    print(json.dumps(result, ensure_ascii=True))
