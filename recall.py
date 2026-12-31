"""任意 agent 或本地终端可用的只读检索工具。"""
import argparse
import json
import sys
import time

from lib import monitor

from lib.catalog import search


def main():
    parser = argparse.ArgumentParser(description="检索本地 Markdown 记忆，无需启动仪表盘")
    parser.add_argument("query", help="一个问题或若干关键词")
    parser.add_argument("-k", type=int, default=5, help="最多返回几条，默认 5")
    parser.add_argument("--json", action="store_true", help="以 UTF-8 JSON 输出")
    parser.add_argument("--no-log",action="store_true",help="不记录本次检索指标")
    args = parser.parse_args()
    if args.k < 1:
        parser.error("-k 应为正整数")
    start = time.perf_counter()
    results = search(args.query)[:args.k]
    if args.query.strip() and not args.no_log:
        monitor.track_search(results,"cli",(time.perf_counter()-start)*1000)
    if args.json:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(results, ensure_ascii=False))
    else:
        for i, r in enumerate(results, 1):
            print(f"{i}. {r['file']}   {r['score']}")
            print("   " + " ".join(r["snippet"].splitlines()))
        if not results:
            print("未找到匹配的记忆")


if __name__ == "__main__":
    main()
