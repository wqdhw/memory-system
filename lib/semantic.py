"""本机 MiniLM 向量索引。Markdown 是唯一正文来源，向量随内容版本失效。"""
import base64
import hashlib
import json
import math
import threading
from functools import lru_cache

from filelock import FileLock

from lib import config, monitor, vault
from lib.catalog import load_memories, note_data
from lib.fetch_model import ASSETS, REV, model_path, valid

DIM = 384
FORMAT = f"{REV}:summary-chunks:v1"
_LOCK = threading.RLock()


class Unavailable(Exception):
    """本机向量检索暂不可用。"""


class Encoder:
    def __init__(self):
        if not all(valid(name, model_path(name)) for name in ASSETS):
            raise Unavailable("模型缺失或校验失败，请运行 python -m lib.fetch_model")
        import onnxruntime as ort
        from tokenizers import Tokenizer
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        opts.inter_op_num_threads = 1
        opts.enable_mem_pattern = False
        self.model = ort.InferenceSession(str(model_path("model_quantized.onnx")), opts,
                                          providers=["CPUExecutionProvider"])
        self.inputs = {x.name for x in self.model.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(model_path("tokenizer.json")))
        if hasattr(self.tokenizer, "compile"):  # tokenizers 1.x
            self.tokenizer = self.tokenizer.compile()
        else:  # tokenizers 0.x
            self.tokenizer.no_padding()
            self.tokenizer.no_truncation()

    def slices(self, header, body):
        """优先在换行处切块。为每块保留标题与摘要，确保尾段也能参与检索。"""
        start = 0
        while True:
            end = min(len(body), start + 260)
            if end < len(body):
                br = body.rfind("\n", start + 180, end)
                if br != -1:
                    end = br + 1
            while len(self.tokenizer.encode(header + body[start:end]).ids) > 512:
                if end - start < 2:
                    raise Unavailable("标题或摘要过长")
                end = start + (end - start) * 3 // 4
            yield start, end
            if end == len(body):
                break
            start = end - min(45, (end - start) // 4)

    def embed(self, text):
        import numpy as np
        ids = list(self.tokenizer.encode(text).ids)
        if len(ids) > 512:
            ids = ids[:511] + ids[-1:]
        inp = np.array([ids], dtype=np.int64)
        feed = {"input_ids":inp, "attention_mask":np.ones_like(inp), "token_type_ids":np.zeros_like(inp)}
        # 单条推理无填充，均值池化后做 L2 归一化。
        hidden = self.model.run(None, {k:feed[k] for k in self.inputs})[0]
        vec = hidden[0].mean(axis=0)
        norm = np.linalg.norm(vec)
        if vec.shape != (DIM,) or not np.isfinite(norm) or norm <= 0:
            raise Unavailable("向量输出不符合预期")
        return (vec / norm).astype("<f4")


@lru_cache(maxsize=1)
def _load_model(paths):
    return Encoder()


def encoder():
    with _LOCK:
        stamps = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size)
                       for p in (model_path(n) for n in ASSETS))
        return _load_model(stamps)


def snapshot():
    notes, skipped = load_memories()
    if skipped:
        raise Unavailable("部分笔记无法读取，请检查记忆库")
    docs = {}
    prefix = monitor.scope()
    for m in notes:
        body = note_data(vault.note_path(m["file"]))[1]
        digest = vault.digest(json.dumps([FORMAT, prefix, m["file"], m["name"], m["title"],
                                         m["description"], m["status"], body], ensure_ascii=False).encode())
        docs[digest] = (m, body)
    return docs


def fingerprint(docs):
    return hashlib.sha256((FORMAT + "".join(sorted(docs))).encode()).hexdigest()[:16]


def index_path():
    return config.path("state") / f"minilm-{monitor.scope()}.json"


def read_index():
    try:
        payload = json.loads(index_path().read_text("utf-8"))
        if payload["format"] != FORMAT or not isinstance(payload["rows"], dict):
            return {}
        rows = payload["rows"]
        checksum = vault.digest(json.dumps(rows, separators=(",", ":")).encode())
        if payload["checksum"] != checksum:
            return {}
        return rows
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def status():
    try:
        installed = all(model_path(n).is_file() and model_path(n).stat().st_size == size
                        for n, (size, _) in ASSETS.items())
        docs = snapshot()
        rows = read_index()
        current = rows.keys() & docs.keys()
        return dict(installed=installed, ready=installed and bool(docs) and docs.keys() == rows.keys(),
                    synced=len(current), total=len(docs), chunks=sum(len(rows[k])-1 for k in current),
                    signature=fingerprint(docs))
    except (OSError, TypeError, ValueError, Unavailable):
        return dict(ready=False, error="无法检查本地语义索引，请核对记忆库与模型")


def build():
    """单写者增量重建。仅当所有向量成功且语料未变时发布新文件。"""
    with FileLock(str(config.state_dir() / "minilm.lock"), timeout=10):
        path = index_path()
        docs = snapshot()
        old = read_index()
        model = encoder()
        rows = {}
        rebuilt = 0
        for key, (m, body) in docs.items():
            if key in old:
                rows[key] = old[key]
                continue
            rebuilt += 1
            heading = f"{m['title'][:100]} · {m['description'][:200]}"
            header = heading + "\n"
            rows[key] = [[0, 0, base64.b64encode(model.embed(heading).tobytes()).decode("ascii")]]
            # 极少数元数据包含大量生僻字符，给正文至少预留半个窗口。
            while len(model.tokenizer.encode(header).ids) > 256:
                header = header[:len(header) // 2]
            for start, end in model.slices(header, body):
                vector = model.embed(header + body[start:end])
                rows[key].append([start, end, base64.b64encode(vector.tobytes()).decode("ascii")])
        if path != index_path() or docs.keys() != snapshot().keys():
            raise Unavailable("记忆库已变动，请重新同步语义索引")
        checksum = vault.digest(json.dumps(rows, separators=(",", ":")).encode())
        if old != rows or not path.is_file() or not rows:
            vault.write_json(path, dict(format=FORMAT, rows=rows, checksum=checksum))
        return dict(**status(), rebuilt=rebuilt)


def refresh_if_enabled():
    """仅维护用户已建好的独立索引。语义刷新失败不影响 Markdown 提交。"""
    try:
        if index_path().exists() and not status().get("ready"):
            return build()["ready"]
        return True
    except Exception:
        return False


class Index:
    def __init__(self, docs):
        rows = read_index()
        if not docs or rows.keys() != docs.keys():
            raise Unavailable("语义索引未同步，请到观测中心更新")
        import numpy as np
        self.model = encoder()
        self.passages = []
        vectors = []
        for key, (m, body) in docs.items():
            for seq, (start, end, encoded) in enumerate(rows[key]):
                if not 0 <= start <= end <= len(body):
                    raise Unavailable("语义索引片段无效")
                self.passages.append((m, body, start, end, seq == 0))
                vectors.append(np.frombuffer(base64.b64decode(encoded, validate=True), dtype="<f4"))
        self.vectors = np.stack(vectors)
        if self.vectors.shape[1] != DIM or not np.isfinite(self.vectors).all():
            raise Unavailable("语义索引向量无效")

    def rank(self, query, allowed=None):
        scores = self.vectors @ self.model.embed(query)
        best = {}
        for (m, body, start, end, summary), value in zip(self.passages, scores):
            name = m["file"]
            if allowed is not None and name not in allowed:
                continue
            cosine = float(value)
            # 长文可参与匹配的块更多。正文块降权，优先采用摘要；归档笔记另降权。
            score = round(cosine - (0 if summary else .10) - (.10 if m["status"] == "archived" else 0), 5)
            if not math.isfinite(score) or score < .32 or (name in best and score <= best[name]["score"]):
                continue
            best[name] = dict(file=name, snippet=body[start:min(end,start+170)] or m["description"],
                              score=score, cosine=round(cosine, 4), fields=["semantic"], matched="summary" if summary else "chunk")
        return sorted(best.values(), key=lambda r:(-r["score"], r["file"]))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="检查或更新本机多语言检索索引")
    parser.add_argument("--build", action="store_true")
    print(json.dumps(build() if parser.parse_args().build else status(), ensure_ascii=False))
