"""显式下载并校验公开 MiniLM 文件。检索、建库和体检期间不会下载模型。"""
import argparse
import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

from lib import config

REPO = "Xenova/paraphrase-multilingual-MiniLM-L12-v2"
REV = "2c4055b12046f11709e9df2c122e59ffbdc2f900"
SOURCES = {
    "hf": f"https://huggingface.co/{REPO}/resolve/{REV}",
    "modelscope": f"https://www.modelscope.cn/models/{REPO}/resolve/master",
    "hf-mirror": f"https://hf-mirror.com/{REPO}/resolve/main",
}
ASSETS = {
    "onnx/model_quantized.onnx": (118308126, "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc"),
    "tokenizer.json": (17082913, "b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441"),
}


def model_path(name):
    return config.path("state/models/paraphrase-multilingual-MiniLM-L12-v2") / Path(name).name


def valid(name, path):
    size, digest = ASSETS[name]
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest() == digest


def download(url, source, size, out):
    # 某些网络代理无法长时间维持大文件传输，按范围读取镜像文件。
    offset = 0
    while offset < size:
        end = min(size, offset + 4 * 1024 * 1024) - 1
        headers = {"Range": f"bytes={offset}-{end}"} if source == "modelscope" else {}
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
            if not response.geturl().startswith("https://"):
                raise ValueError("下载地址需使用 HTTPS")
            ranged = getattr(response, "status", None) == 206
            if ranged and response.headers.get("Content-Range") != f"bytes {offset}-{end}/{size}":
                raise ValueError("下载分段不匹配")
            if not ranged and offset:
                raise ValueError("下载源没有返回所请求的分段")
            while chunk := response.read(1024 * 1024):
                if out.tell() + len(chunk) > size:
                    raise ValueError("文件大小异常")
                out.write(chunk)
        if out.tell() != (end + 1 if ranged else size):
            raise ValueError("模型文件下载不完整")
        offset = out.tell()


def install(source):
    for name, (size, _) in ASSETS.items():
        dest = model_path(name)
        if not valid(name, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                part = Path(tmp.name)
            try:
                with part.open("wb") as out:
                    download(f"{SOURCES[source]}/{name}", source, size, out)
                if not valid(name, part):
                    raise ValueError("文件校验未通过")
                os.replace(part, dest)
            finally:
                part.unlink(missing_ok=True)
        print(f"{name} 校验通过", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=SOURCES, default="hf")
    install(parser.parse_args().source)
