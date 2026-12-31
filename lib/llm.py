"""BigModel OpenAI 兼容客户端。

- API key 运行时从 ZCode provider_config.json 读取，绝不复制/落盘/打印。
- GLM 思考模型小预算会吃光 token 导致 content 为空：默认带 thinking disabled 参数，
  若端点不认该参数(400)自动去掉重试。
"""
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import config as cfg_mod  # noqa: E402


def get_api_key() -> str:
    """从 ZCode provider 配置里取第一个可用的 apiKey（不打印值）。"""
    path = Path(cfg_mod.load()["llm"]["provider_config"])
    cfg = json.loads(path.read_text(encoding="utf-8"))

    def _walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "apiKey" and isinstance(v, str) and len(v) > 10:
                    return v
                got = _walk(v)
                if got:
                    return got
        elif isinstance(obj, list):
            for v in obj:
                got = _walk(v)
                if got:
                    return got
        return None

    key = _walk(cfg)
    if not key:
        raise RuntimeError("provider_config.json 中未找到可用 apiKey")
    return key


def chat(messages, *, model=None, max_tokens=None, temperature=None,
         disable_thinking=None, timeout_seconds=None) -> str:
    """发一条 chat 请求，返回 content 文本。空 content 时回退 reasoning_content。"""
    conf = cfg_mod.load()["llm"]
    model = model or conf["model"]
    max_tokens = max_tokens or conf["max_tokens"]
    temperature = conf["temperature"] if temperature is None else temperature
    if disable_thinking is None:
        disable_thinking = conf.get("disable_thinking", True)
    timeout_seconds = timeout_seconds or conf.get("timeout_seconds", 120)

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if disable_thinking:
        payload["thinking"] = {"type": "disabled"}

    def _send(body):
        return httpx.post(
            f"{conf['base_url']}/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=timeout_seconds,
        )

    resp = _send(payload)
    if disable_thinking and resp.status_code == 400:
        # 端点不认 thinking 参数时去掉重试一次
        payload.pop("thinking", None)
        resp = _send(payload)
    resp.raise_for_status()
    data = resp.json()
    msg = (data.get("choices") or [{}])[0].get("message", {})
    content = msg.get("content") or ""
    if not content.strip():
        content = msg.get("reasoning_content") or ""
    if not content.strip():
        raise RuntimeError(f"LLM 返回空内容: finish_reason={data.get('choices',[{}])[0].get('finish_reason')}")
    return content


def chat_json(messages, **kwargs):
    """chat 并解析 JSON（容错：剥离 ```json 围栏、截取首尾大括号）。"""
    text = chat(messages, **kwargs)
    return _extract_json(text)


def _extract_json(text):
    # 剥 markdown 围栏
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    t = t.strip()
    # 截取最外层 JSON
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = t.find(open_ch)
        end = t.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(t[start:end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"LLM 输出无法解析为 JSON:\n{text[:500]}")
