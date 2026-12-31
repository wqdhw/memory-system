"""配置加载：memory-system/config.json，每次调用现读（改完即生效）。"""
import json
from pathlib import Path

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
_cache = None


def load(refresh=False):
    global _cache
    if _cache is None or refresh:
        _cache = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    return _cache


def path(rel: str) -> Path:
    """以 memory-system 根目录为基准解析相对路径。"""
    p = Path(rel)
    return p if p.is_absolute() else Path(__file__).resolve().parent.parent / rel


def inbox_dir(kind: str = "") -> Path:
    d = path("inbox") / kind if kind else path("inbox")
    d.mkdir(parents=True, exist_ok=True)
    return d


def reports_dir() -> Path:
    d = path("reports")
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_dir() -> Path:
    d = path("state")
    d.mkdir(parents=True, exist_ok=True)
    return d
