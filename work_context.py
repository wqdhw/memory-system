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


ASSISTANTS = ("codex", "opencode", "zcode")


def shared(assistant, profile, with_preferences=False):
    """交接单只含指定环境的已批准现状。每次都重新核对，默认不共享个人偏好。"""
    if assistant not in ASSISTANTS or not isinstance(profile,str) or type(with_preferences) is not bool:
        raise ValueError("请指定助手和项目环境")
    card = next((c for c in daily.board()["ready"] if c["file"] == profile), None)
    if not card:
        raise ValueError("该项目尚未批准、已过期或需复核，已停止共享")
    lines = [daily.handoff(card["key"])["text"]]
    if with_preferences:
        from lib import preferences
        selected = [r for r in preferences.records() if r["usable"]]
        if selected:
            lines.extend(["", "已核对的工作偏好（不构成操作授权）"])
            lines.extend(f"{r['title']}　{r['value']}" for r in selected)
    text = "\n".join(lines)
    return dict(assistant=assistant, status="ready", profile=profile, version=card["version"],
                fingerprint=vault.digest(text.encode()), text=text)


def bridge(data):
    if data.get("action")=="peers":
        rows = [dict(profile=c["file"], label=f"{c['project']} · {c['environment']}") for c in daily.board()["ready"]]
        return dict(rows=rows, assistants=ASSISTANTS)
    prefs = data.get("preferences",False)
    result = shared(data.get("assistant"), data.get("profile"), prefs)
    exe = Path(sys.executable)
    if exe.name.lower()=="pythonw.exe":
        exe = exe.with_name("python.exe")
    def quote(value):
        return "'"+str(value).replace("'", "''")+"'"
    command = f"& {quote(exe)} -X utf8 {quote(Path(__file__).resolve())}"
    command += f" --assistant {result['assistant']} --profile {result['profile']}"
    if prefs:
        command += " --include-preferences"
    return dict(**result, command=command+" --json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--bind", nargs=2, metavar=("PROJECT", "ENV"))
    actions.add_argument("--unbind", action="store_true")
    parser.add_argument("--assistant", choices=ASSISTANTS)
    parser.add_argument("--profile", help="今日接续中显示的项目档案文件标识")
    parser.add_argument("--include-preferences", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.assistant or args.profile or args.include_preferences:
            if not args.assistant or args.bind or args.unbind:
                parser.error("请指定 --assistant，不可与绑定操作一起使用")
            target = args.profile
            if target is None:
                _, values, name = binding(args.workspace)
                target = values.get(name)
            result = shared(args.assistant, target, args.include_preferences)
        elif args.bind or args.unbind:
            link(args.workspace, *(args.bind or ()))
            result = dict(status="updated", text="已更新当前目录的本机绑定")
        else:
            result = resume(args.workspace)
        print(json.dumps(result, ensure_ascii=False) if args.json else result["text"])
    except (OSError, ValueError, TimeoutError):
        parser.error("请检查工作目录、档案审批状态和本机绑定文件")


if __name__ == "__main__":
    main()
