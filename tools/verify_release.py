"""本地验证 HEAD 或 Git 暂存区的完整文件树。不会暂存、提交、推送或修改记忆。"""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = {"config.json", "eval_golden.json", "eval_challenge.json", ".env",
           "state", "inbox", "reports", "logs", "models", "backups", "__pycache__"}
TEMPLATES = {"config.example.json", "eval_golden.example.json",
             "run_curator.bat.example", "run_dashboard.bat.example", "run_harvest.bat.example"}
CREDENTIAL = re.compile(
    r"gh[pousr]_\w{25,}|github_pat_\w{20,}|sk-[a-zA-Z0-9_-]{25,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|https?://[^/\s:@]+:[^/\s@]+@",
    re.I,
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def allowed(name):
    """限制到当前项目的源码、测试、文档和已知脱敏模板。"""
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or "\\" in name or ":" in name or str(path)!=name
            or any(p.casefold() in PRIVATE or p in (".","..") for p in path.parts)):
        return False
    if name in TEMPLATES or name in (".gitignore", "README.md", "LICENSE"):
        return True
    if len(path.parts)==1:
        return path.suffix==".py"
    if path.parts[0] == "web":
        return path.suffix in (".html", ".css", ".js")
    if path.parts[0] == "docs":
        return path.suffix == ".md"
    return path.parts[0] in ("lib", "tools", "tests") and path.suffix==".py"


def private_terms(root):
    """仅读取本机比对项，不输出原文。源码包缺少个人配置时仍可运行。"""
    terms = set()
    cfg = root / "config.json"
    if cfg.is_file():
        data = json.loads(cfg.read_text("utf-8-sig"))
        folder = Path(data["memory_dir"])
        terms.add(str(folder))
        if folder.is_dir():
            terms.update(f.name for f in folder.glob("*.md") if len(f.stem)>10
                         and f.name != data.get("memory_index_file"))
        def collect(item):
            if isinstance(item,dict):
                for k,v in item.items():
                    if isinstance(v,str) and len(v)>12 and re.search("token|secret|password|api.?key",k,re.I):
                        terms.add(v)
                    else:
                        collect(v)
            elif isinstance(item,list):
                for elem in item:
                    collect(elem)
        collect(data)
    if len(Path.home().name)>3:
        terms.add(str(Path.home()))
    for filename in ("eval_golden.json","eval_challenge.json"):
        fn=root/filename
        if fn.exists():
            rows=json.loads(fn.read_text("utf-8-sig"))
            if isinstance(rows,dict):
                rows=rows["cases"]
            terms.update(r["q"] for r in rows if len(r["q"])>=8)
    return {text.casefold() for text in terms if len(text)>4}


def check_text(text, terms):
    normalized=text.casefold().replace("\\\\","\\").replace("/","\\")
    return ("\x00" not in text and not CREDENTIAL.search(text) and
            not any(t.replace("/","\\") in normalized for t in terms))


def export(tree, dest, terms):
    entries = git("ls-tree", "-r", "-z", tree).split(b"\0")
    count = 0
    for entry in filter(None, entries):
        meta, raw_name = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        name = raw_name.decode()
        if kind != "blob" or mode not in ("100644","100755") or not allowed(name):
            raise SystemExit(f"存在不应直接发布的文件，请检查 Git 文件树（第 {count+1} 项）。")
        path = dest / name
        data = git("cat-file", "blob", oid)
        if not check_text(name+"\n"+data.decode("utf-8-sig"), terms):
            raise SystemExit(f"第 {count+1} 个文件疑似含有本机数据，请检查后再发布。")
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="验证即将提交的 Git 暂存区")
    args = parser.parse_args()
    def tree_id():
        args_git = ("write-tree",) if args.staged else ("rev-parse", "HEAD^{tree}")
        return git(*args_git).decode().strip()

    tree = tree_id()
    with tempfile.TemporaryDirectory(prefix="memory-check-") as td:
        dest=Path(td)
        count=export(tree,dest,private_terms(ROOT))
        env={k:v for k,v in os.environ.items() if k not in ("PYTHONPATH","PYTHONHOME")}
        if not list((dest/"tests").glob("test*.py")):
            raise SystemExit("缺少测试文件")
        subprocess.run([sys.executable,"-B","-X","utf8","-m","unittest","discover","-s","tests","-q"],
                       cwd=dest,env=env,check=True)
        scripts=sorted((dest/"web").rglob("*.js"))
        for script in scripts:
            subprocess.run(["node","--check",str(script)],cwd=dest,env=env,check=True)
        if tree_id()!=tree:
            raise SystemExit("检查期间版本已变化，请重新运行")
    print(f"验证通过，{count} 个文件，{len(scripts)} 个 JS 模块。Git tree {tree}")


if __name__ == "__main__":
    main()
