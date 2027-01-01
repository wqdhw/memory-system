"""为指定工作目录生成精简接续提示。仅在显式绑定时写入本机配置。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from filelock import FileLock

from lib import config, daily, projects, sessions, vault


def key(workspace):
    base = Path(workspace).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("请选择现有工作目录")
    root = Path(config.load()["memory_dir"]).resolve()
    return vault.digest(json.dumps([os.path.normcase(str(p)) for p in (root, base)]).encode())


def binding(workspace):
    path = config.state_dir() / "workspaces.json"
    values = json.loads(path.read_text("utf8")) if path.exists() else {}
    if not isinstance(values, dict):
        raise ValueError("本机绑定文件无法读取")
    return path, values, key(workspace)


def link(workspace, project=None, environment=None):
    with FileLock(str(config.state_dir() / "workspaces.lock"), timeout=5):
        path, values, name = binding(workspace)
        if project is None and environment is None:
            values.pop(name, None)
        else:
            target = projects.filename(project, environment)
            if not any(c["file"] == target for c in daily.board()["ready"]):
                raise ValueError("请先核实并批准这个项目环境的档案")
            values[name] = target
        vault.write_json(path, values)


def repository(workspace):
    """从指定仓库获取提交事实，不读取未提交的文件、远端地址或提交正文。"""
    try:
        p = subprocess.run(["git", "--no-pager", "-C", str(workspace), "log", "-3",
                            "--no-show-signature", "--format=%h%x09%cs%x09%s"],
                           capture_output=True, timeout=3, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in p.stdout.decode("utf8", "replace").splitlines()[:3]:
        parts = line.split("\t", 2)
        if len(parts) == 3 and vault.parse_date(parts[1]):
            rows.append(dict(commit=parts[0], day=parts[1], title=sessions.excerpt(parts[2])[:100]))
    return rows


def resume(workspace):
    _, values, name = binding(workspace)
    if name in values:
        for card in daily.board()["ready"]:
            if card["file"] == values[name]:
                return dict(status="ready", **daily.handoff(card["key"]))
        return dict(status="held", text="已绑定的档案有变更、待审或需复核。请在今日接续核对。")
    rows = repository(workspace)
    lines = ["当前目录尚未绑定有效档案。历史资料不授权操作，请核对实际状态。"]
    if rows:
        lines.append("本地提交记录（不能证明已部署或测试通过）")
        lines.extend(f"{r['day']}  {r['commit']}  {r['title']}" for r in rows)
    lines.append("可在 http://127.0.0.1:8390/#today 核对进展。")
    return dict(status="git" if rows else "unbound", text="\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--bind", nargs=2, metavar=("PROJECT", "ENV"))
    actions.add_argument("--unbind", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.bind or args.unbind:
            link(args.workspace, *(args.bind or ()))
            result = dict(status="updated", text="已更新当前目录的本机绑定")
        else:
            result = resume(args.workspace)
        print(json.dumps(result, ensure_ascii=False) if args.json else result["text"])
    except (OSError, ValueError, TimeoutError):
        parser.error("请检查工作目录、档案审批状态和本机绑定文件")


if __name__ == "__main__":
    main()
