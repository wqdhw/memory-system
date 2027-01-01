"""备份私有数据或将可信的本机备份恢复到一个全新目录。"""
import argparse
import json
from pathlib import Path
from lib import backups


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    sub.add_parser("create")
    sub.add_parser("verify").add_argument("archive", type=Path)
    recovery = sub.add_parser("restore")
    recovery.add_argument("archive", type=Path)
    recovery.add_argument("--to", type=Path, required=True)
    args = p.parse_args()
    try:
        if args.action == "restore":
            result = backups.restore(args.archive, args.to)
        elif args.action == "verify":
            result = backups.verify(args.archive)
        else:
            result = backups.handle(dict(action=args.action, confirmed=True))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as exc:
        p.error(str(exc) if type(exc) is ValueError else "请检查备份文件、路径、权限或文件占用")


if __name__ == "__main__":
    main()
