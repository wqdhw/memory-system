"""本地故障经验。只有同一项目、同一环境的有效已审批版本参与提示。"""
import datetime as dt
import json
import re
import secrets
from pathlib import Path

import frontmatter
from filelock import FileLock

import apply_review as review
from lib import config, lifecycle, projects, ratings, retrieval, sessions, vault

SOURCE = "dashboard/incident"
FIELDS = {"symptom": "故障现象", "conditions": "适用条件", "cause": "已确认原因",
          "solution": "处理方法", "verification": "验证方法与结果"}
CODE = re.compile(
    r"(?<![a-z0-9_])(?:[a-z]{1,16}[-_]?\d{3,}|[a-z]{2,}(?:_[a-z0-9]+)+|"
    r"[a-z][a-z0-9]*(?:error|exception)|econnrefused|econnreset|etimedout|enospc|eaddrinuse|enoent|enomem|oom)(?![a-z0-9_])")
STATUS = re.compile(r"(?:http(?:/\d(?:\.\d)?)?|status|状态码|错误码|报错|返回)\s*[:：]?\s*([45]\d\d)(?!\d)")
# 也识别单独写出的状态码，避免把“超过 500 条”当成报错。
BARE_STATUS = re.compile(r"(?<!\S)([45]\d\d)(?=$|[，,。;；:：]|\s+(?:bad gateway|gateway timeout|not found|error)\b)", re.M)
GENERIC = re.compile(r"启动失败|服务异常|请求失败|操作失败|服务启动|出现问题|有问题|故障排查|发生错误|执行失败|系统异常")
NOISE = retrieval.NOISE | set(
    "问题 失败 错误 异常 故障 日志 报错 修复 排查 处理 需要 出现 发生 再次 一直 无法 "
    "检测 进行 检查 继续 解决 执行 启动 服务 测试 系统 环境 这个 操作 现在 还是 "
    "http https error exception failed failure issue fix service test start the and of for in on with an was at a".split())


def _fields(source):
    fields = {}
    for k, label in FIELDS.items():
        value = source.get(k, "")
        if not isinstance(value, str) or len(value) > 2000 or "\x00" in value:
            raise ValueError(f"{label}请填写不超过 2000 字的文本")
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if re.search("^## ", value, re.M):
            raise ValueError(f"{label}内请勿另起二级标题")
        if not value and k != "cause":
            raise ValueError("请补充" + label)
        fields[k] = value
    return fields


def _identity(data):
    project, env = projects._label(data.get("project")), projects._label(data.get("environment"))
    title = data.get("title")
    if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 80
            or not title.strip().isprintable() or re.search(r"[\[\]]", title)):
        raise ValueError("请填写 1 至 80 字的单行故障标题，不含方括号")
    title = title.strip()
    key = vault.digest(json.dumps([project, env, title], ensure_ascii=False).encode())[:24]
    return project, env, title, f"incident-{key}.md"


def _body(name, fields):
    return "\n\n".join([f"# {name}"] + [f"## {label}\n{fields[k]}" for k, label in FIELDS.items() if fields[k]])


def _parse(path, raw):
    post = frontmatter.loads(raw.decode("utf-8-sig"))
    meta = vault.metadata(post)
    project, env, title, filename = _identity(meta)
    if (filename != path.name or meta.get("incident_profile") != 1 or meta.get("local_only") is not True
            or meta.get("type") != "reference" or meta.get("status") not in ("volatile", "archived")):
        raise ValueError("故障记录的格式或适用范围已变化")
    parts = re.split("^## ", post.content, flags=re.M)
    sections = dict(s.partition("\n")[::2] for s in parts[1:])
    fields = _fields({k: sections.get(label, "") for k, label in FIELDS.items()})
    if post.content != _body(f"{title} · {project} · {env}", fields):
        raise ValueError("故障记录正文结构已变化，请先核对原文")
    today = dt.date.today()
    validity = lifecycle.window(vault.snapshot_age(meta, today), config.load()["curator"]["volatile_stale_days"], today)
    if meta["status"] == "archived":
        validity["state"] = "archived"
    return dict(file=filename, title=title, project=project, environment=env, fields=fields,
                validity=validity, verified=str(meta.get("last_verified") or ""), version=vault.digest(raw))


def library():
    root = Path(config.load()["memory_dir"]).resolve()
    if not root.is_dir():
        raise ValueError("记忆目录不可用")
    paths = [p for p in root.glob("incident-*.md") if re.fullmatch(r"incident-[a-f0-9]{24}\.md", p.name)]
    approved, pending = set(), set()
    targets = {p.name for p in paths}
    if targets:
        for _, p in review.all_proposals():
            files = p.get("target_files")
            if not isinstance(files, list):
                continue
            for name in files:
                if not isinstance(name, str) or Path(name).name not in targets:
                    continue
                path = root / Path(name).name
                if not lifecycle._belongs(p, path):
                    continue
                if p.get("status") in ("pending", "awaiting_draft"):
                    pending.add(path.name)
                if (p.get("status") == "applied" and p.get("source") in (SOURCE, "dashboard/verify", "dashboard/restore")
                        and len(files) == 1 and isinstance(p.get("proposed_content"), str)):
                    approved.add((path.name, vault.digest(p["proposed_content"].encode())))
    cards, skipped = [], 0
    for path in paths:
        try:
            card = _parse(path, vault.note_path(path.name).read_bytes())
        except Exception:
            skipped += 1
            continue
        card["pending"] = path.name in pending
        card["approved"] = (path.name, card["version"]) in approved
        card["eligible"] = (card["approved"] and not card["pending"]
                            and card["validity"]["state"] in ("fresh", "soon"))
        cards.append(card)
    ratings.annotate(cards)
    for card in cards:
        if card.get("rating") in ("review", ratings.UNAVAILABLE):
            card["eligible"] = False
    cards.sort(key=lambda c: (c["eligible"], c["verified"], c["title"]), reverse=True)
    return dict(cards=cards, skipped=skipped)


def _tokens(text):
    normalized = retrieval.normalize(text)
    normalized = re.sub(r"(?<![a-z0-9])http([45]\d\d)(?![a-z0-9])", r"http \1", normalized)
    codes = set(CODE.findall(normalized)) | retrieval.identifiers(text)
    codes.update(STATUS.findall(normalized))
    codes.update(BARE_STATUS.findall(normalized.strip()))
    words = {t for t in retrieval.terms(GENERIC.sub(" ", normalized)) if len(t) > 1 and not t.isdigit()} - NOISE
    return codes, words


def _match(query, card):
    """编号优先。没有编号时，要求多个关键词共同命中或足够长的完整短语。"""
    codes, words = _tokens(query)
    source = card["title"] + "\n" + card["fields"]["symptom"]
    actual, keys = _tokens(source)
    if codes:
        if not codes.issubset(actual):
            return None
        reason = "相同标识 " + "、".join(sorted(codes)[:3])
    elif not words:
        return None
    elif len(query) >= 4 and retrieval.normalize(query) in retrieval.normalize(source):
        reason = "完整现象匹配"
    else:
        overlap = words & keys
        if len(overlap) < 2 or len(overlap) / len(words) < .5:
            return None
        reason = "共同关键词 " + "、".join(sorted(overlap, key=lambda x: (-len(x), x))[:4])
    score = len(words & keys) / max(1, len(words | keys))
    return score, reason


def suggest(project, environment, symptom, cards=None):
    project, env = projects._label(project), projects._label(environment)
    if not isinstance(symptom, str) or not 1 <= len(symptom.strip()) <= 2000:
        raise ValueError("请填写 1 至 2000 字的故障现象")
    found = []
    for card in library()["cards"] if cards is None else cards:
        if not card["eligible"] or (card["project"], card["environment"]) != (project, env):
            continue
        match = _match(symptom.strip(), card)
        if match:
            score, reason = match
            found.append((score, dict(**card, reason=reason)))
    found.sort(key=lambda item: (item[0], item[1].get("rating") == "preferred"), reverse=True)
    return [row for _, row in found[:3]]


def summary(cards):
    if not cards:
        return "未找到同项目、同环境且已核实的相关故障经验。"
    lines = ["相关故障经验仅作排查线索，请先确认适用条件。历史操作不构成执行授权。"]
    for c in cards:
        tag = " · 优先参考" if c.get("rating") == "preferred" else ""
        lines.append(f"【{c['title']}】{c['project']} · {c['environment']} · 核实于 {c['verified']} · {c['reason']}{tag}")
        lines.extend(f"{label}　{c['fields'][key]}" for key, label in FIELDS.items() if c["fields"][key])
    return "\n".join(lines)


def attach(cards):
    """项目接续时只看当前阻碍，已完成事项不触发提醒。"""
    scoped = [c for c in cards if c["fields"]["blockers"] and not c["pending"]
              and c.get("rating") not in ("review", ratings.UNAVAILABLE)
              and c["validity"]["state"] in ("fresh", "soon")]
    if scoped:
        cases = library()["cards"]
        for c in scoped:
            c["incidents"] = suggest(c["project"], c["environment"], c["fields"]["blockers"], cases)


def validate_proposal(p, path, before, body):
    card = _parse(path, body.encode())
    if card["validity"]["state"] not in ("fresh", "soon"):
        raise ValueError("核实日期已失效，请重新起草故障经验")
    if p["kind"] == "update":
        if before is None or p.get("base_hashes", {}).get(path.name) != vault.digest(before):
            raise ValueError("原文版本已改变，请刷新")
        _parse(path, before)
    elif p["kind"] != "new":
        raise ValueError("故障提议类型不匹配")


def propose(data):
    project, env, title, filename = _identity(data)
    fields = _fields(data)
    if data.get("confirmed") is not True:
        raise ValueError("请核对环境和验证结果")
    proof = sessions.evidence(data)
    name = f"{title} · {project} · {env}"
    now = dt.datetime.now()
    today = now.date().isoformat()
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        path = vault.note_path(filename)
        if filename in projects._pending():
            raise ValueError("此经验已有待审变更，请先处理收件箱")
        base = {}
        if path.exists():
            raw = path.read_bytes()
            if vault.digest(raw) != data.get("version"):
                raise ValueError("同名经验已存在或已修改，请从故障经验列表重新打开")
            _parse(path, raw)
            post = frontmatter.loads(raw.decode("utf-8-sig"))
            base[filename] = vault.digest(raw)
        elif data.get("version"):
            raise ValueError("原记录已移走，请刷新")
        else:
            post = frontmatter.Post("", created=today, origin=SOURCE)
        post.content = _body(name, fields)
        post.metadata.update(incident_profile=1, name=name, title=title, project=project, environment=env,
                             type="reference", local_only=True, status="volatile", updated=today, last_verified=today,
                             description=fields["symptom"].splitlines()[0][:160])
        body = frontmatter.dumps(post, sort_keys=False)
        if base and body.encode() == raw:
            raise ValueError("内容和核实日期均未变化")
        pid = "incident-" + secrets.token_hex(10)
        p = dict(id=pid, status="pending", kind="update" if base else "new", source=SOURCE,
                 created_at=now.isoformat(timespec="seconds"), target_files=[str(path)], base_hashes=base,
                 proposed_content=body, reason=name + " · 请确认处理方法和验证结果", detail={"op": "INCIDENT"}, **proof)
        review.prepare(p)
        vault.write_json(config.inbox_dir("updates" if base else "new-notes") / (pid + ".json"), p)
    return dict(id=pid, message="故障经验已送审，批准后生效")
