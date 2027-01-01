"""私有 Markdown 库及审批记录的便携备份。只向全新的目录恢复。"""
import datetime as dt
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import tempfile
import zipfile

from filelock import FileLock
import apply_review as review
from lib import config, ratings, vault

NAME = re.compile(r"memory-\d{8}-\d{6}-[0-9a-f]{8}\.zip")
LIMIT = 256 * 1024**2
SINGLE = ("eval_golden.json", "eval_challenge.json", "state/cursors.json")
ROOT = Path(__file__).resolve().parents[1]


def _folder(name):
    parent = config.state_dir()
    path = parent / name
    if path.is_symlink() or path.resolve().parent != parent.resolve():
        raise ValueError("请核对本机备份目录")
    path.mkdir(exist_ok=True)
    return path


def _local(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("请选择本机备份")
    path = _folder("backups") / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("未找到备份")
    return path


def _safe(name):
    return (isinstance(name, str) and 0 < len(name) <= 240 and name == name.strip()
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name) and not name.endswith(".")
            and not re.fullmatch(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", name)
            and not getattr(os.path, "isreserved", lambda _: False)(name))


def _allowed(name):
    parts = name.split("/")
    if not all(_safe(p) for p in parts):
        return False
    if name in SINGLE or name == "state/ratings.json":
        return True
    if len(parts) == 2 and parts[0] == "memory":
        return parts[1].lower().endswith(".md")
    if len(parts) == 3 and parts[:2] == ["reports", "work"]:
        return bool(re.fullmatch(r"(day|week)-\d{4}-\d\d-\d\d\.txt", parts[2]))
    if len(parts) == 3 and parts[0] == "inbox":
        return parts[1] in (*review.KIND_DIRS,"rejected") and parts[2].endswith(".json")
    return (len(parts) == 4 and parts[:2] == ["inbox", "applied-backups"]
            and parts[3].lower().endswith(".md"))


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode()


def _collect():
    cfg = config.load(refresh=True)
    root = Path(cfg["memory_dir"]).resolve(strict=True)
    system = config.path(".").resolve(strict=True)
    index = cfg["memory_index_file"]
    if not _safe(index) or not index.lower().endswith(".md"):
        raise ValueError("请核对记忆索引文件名")
    paths = [(root, p) for p in root.iterdir() if p.suffix.lower()==".md"]
    if not paths:
        raise ValueError("没有可备份的记忆，请检查目录")
    for pattern in ("inbox/*/*.json", "inbox/applied-backups/*/*.md", "reports/work/*.txt", *SINGLE):
        paths.extend((system, p) for p in system.glob(pattern))
    files = {}
    total = 0
    for base, path in paths:
        key = ("memory/"+path.name) if base == root else path.relative_to(base).as_posix()
        if (not _allowed(key) or path.is_symlink() or not path.is_file() or
                path.resolve() != path or path.stat().st_size > LIMIT-total):
            raise ValueError("包含链接、未支持的文件或超出备份容量限制")
        raw = path.read_bytes()
        total += len(raw)
        files[key] = raw
    marks = ratings._read()
    if marks is None:
        raise ValueError("记忆标记文件损坏，请先检查")
    if marks:
        portable = {}
        for key in files:
            if key.startswith("memory/"):
                name = key.split("/")[1]
                rating = marks.get(ratings._key(name))
                if rating:
                    portable[name] = rating
        if portable:
            files["state/ratings.json"] = _encode(portable)
    return files, index


def _load(path):
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos)>20000 or sum(i.file_size for i in infos)>LIMIT:
                raise ValueError("备份过大")
            seen, files = set(), {}
            for info in infos:
                name = info.filename
                if (name != info.orig_filename or name.casefold() in seen or
                        (name != "manifest.json" and not _allowed(name)) or
                        stat.S_ISLNK(info.external_attr >> 16) or info.flag_bits & 1):
                    raise ValueError("备份包含异常文件")
                seen.add(name.casefold())
                files[name] = z.read(info)
            meta = json.loads(files.pop("manifest.json"))
        index = meta["index"]
        if (meta["format"] != 1 or not _safe(index) or not index.lower().endswith(".md")
                or not any(k.startswith("memory/") for k in files)
                or meta["files"] != {k:vault.digest(raw) for k,raw in files.items()}):
            raise ValueError("备份内容与清单不一致")
        return files, index
    except (KeyError, TypeError, AttributeError, RuntimeError, EOFError, OSError,
            ValueError, zipfile.BadZipFile) as exc:
        raise ValueError("备份校验失败，请检查格式、容量和文件完整性") from exc


def _stats(path, files):
    return dict(name=path.name, size=path.stat().st_size, files=len(files),
                notes=sum(k.startswith("memory/") for k in files),
                proposals=sum(k.startswith("inbox/") and k.endswith(".json") for k in files))


def verify(path):
    return _stats(path, _load(path)[0])


def create():
    folder = _folder("backups")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"memory-{stamp}-{secrets.token_hex(4)}.zip"
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        files, index = _collect()
        meta = dict(format=1, index=index, files={k:vault.digest(v) for k,v in files.items()})
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            temp = Path(tmp)/dest.name
            with zipfile.ZipFile(temp, "x", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("manifest.json", _encode(meta))
                for k,v in files.items():
                    z.writestr(k, v)
            result = verify(temp)
            if _collect() != (files, index):
                raise ValueError("备份时资料发生变化，请重试")
            if dest.exists():
                raise ValueError("备份名称冲突，请重试")
            temp.rename(dest)
    return result


def _runtime(folder):
    """运行代码只来自当前安装目录，压缩包没有写入脚本的权限。"""
    for pattern in ("config.example.json","dashboard.py","apply_review.py","recall.py",
                    "work_context.py","backup.py","lib/*.py","web/*.js","web/*.css","web/index.html"):
        for src in ROOT.glob(pattern):
            if src.is_symlink() or src.resolve() != src or not src.is_file():
                raise ValueError("请先检查当前工作台代码")
            dest = folder / src.relative_to(ROOT)
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(src.read_bytes())
    (folder/".gitignore").write_text("*\n", encoding="utf8")


def _proposal(raw, folder):
    data = json.loads(raw)
    targets = data.get("target_files")
    if not isinstance(targets, list):
        raise ValueError("提议缺少目标列表")
    names = []
    for target in targets:
        if not isinstance(target, str):
            raise ValueError("提议目标异常")
        name = PurePosixPath(target.replace("\\", "/")).name
        if not _safe(name) or not name.lower().endswith(".md"):
            raise ValueError("提议目标文件名异常")
        names.append(str(folder/name))
    data["target_files"] = names
    return _encode(data)


def restore(path, target):
    files, index = _load(path)
    if target.exists() or target.is_symlink() or not _safe(target.name):
        raise ValueError("恢复目标必须是尚不存在的新目录")
    parent = target.parent.resolve(strict=True)
    final = parent / target.name
    notes = final / "memory"
    cfg = json.loads((ROOT/"config.example.json").read_text("utf8"))
    cfg.update(memory_dir=str(notes), memory_index_file=index,
               basic_memory_project="recovered-"+secrets.token_hex(8))
    for opt in cfg["harvest"]["sources"].values():
        opt["enabled"] = False
    # 在同一父目录内完成校验和迁移后一次发布。原库不被打开写入。
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        folder = Path(temp) / "copy"
        folder.mkdir()
        _runtime(folder)
        vault.write_json(folder/"config.json", cfg)
        for name, raw in files.items():
            if name.startswith("inbox/") and name.endswith(".json"):
                raw = _proposal(raw, notes)
            if name == "state/ratings.json":
                scope = cfg["basic_memory_project"], os.path.normcase(str(notes))
                converted = {}
                for fn, data in json.loads(raw).items():
                    if (not _safe(fn) or "memory/"+fn not in files or data["value"] not in ratings.VALUES
                            or not re.fullmatch(r"[a-f0-9]{64}", data["version"])):
                        raise ValueError("标记内容无效")
                    converted[ratings._key(fn, scope)] = dict(version=data["version"], value=data["value"])
                raw, name = _encode(converted), "state/note-ratings.json"
            dest = folder / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as f:
                f.write(raw)
            if dest.read_bytes() != raw:
                raise ValueError("恢复校验未通过")
        if final.exists() or final.is_symlink():
            raise ValueError("恢复目录已存在")
        folder.rename(final)
    return dict(**_stats(path, files), directory=str(final))


def handle(data):
    action = data.get("action")
    if action == "list":
        folder = _folder("backups")
        rows = [dict(name=p.name, size=p.stat().st_size) for p in sorted(folder.iterdir(), reverse=True)
                if NAME.fullmatch(p.name) and not p.is_symlink() and p.is_file()]
        return dict(folder=str(folder), rows=rows)
    if action == "verify":
        return verify(_local(data.get("name")))
    if data.get("confirmed") is not True:
        raise ValueError("请先确认本机备份或恢复操作")
    if action == "create":
        return create()
    if action == "restore":
        path = _local(data.get("name"))
        return restore(path, _folder("recovered") / (path.stem+"-"+secrets.token_hex(3)))
    raise ValueError("未知备份操作")
