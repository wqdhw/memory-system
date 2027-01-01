"""本地项目档案。每个项目和环境组合对应一个 Markdown 快照，写入仍走原有审批。"""
import datetime as dt
import json
import re
import secrets
import unicodedata
from pathlib import Path

import frontmatter
from filelock import FileLock

import apply_review as review
from lib import config, drafts, experiments, lifecycle, ratings, sessions, vault

FIELDS = {"progress": "已确认进展", "next_step": "下一步", "blockers": "待核实与阻碍",
          "baseline": "实验基线", "settings": "实验配置", "result": "实验结果",
          "decision": "采用方案", "rationale": "选择理由", "alternatives": "放弃的方案"}
SOURCE = "dashboard/project"


def _label(value):
    if not isinstance(value, str):
        raise ValueError("请填写项目和环境")
    value = unicodedata.normalize("NFC", value.strip())
    if (not 1 <= len(value) <= 60 or re.search(r"[\[\]\x00-\x1f\x7f\u2028\u2029]", value)
            or any(unicodedata.category(c) in ("Cf", "Cs") for c in value)):
        raise ValueError("项目和环境请用 1 至 60 字的单行名称，不含方括号或隐藏字符")
    return value


def filename(project, environment):
    pair = [_label(project), _label(environment)]
    return "work-" + vault.digest(json.dumps(pair, ensure_ascii=False).encode())[:24] + ".md"


def _values(data):
    values = {}
    for key, label in FIELDS.items():
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 2000 or "\x00" in value:
            raise ValueError(f"{label}请填写不超过 2000 字的文本")
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if re.search(r"^## ", value, re.M):
            raise ValueError(f"{label}中请勿另起二级标题")
        values[key] = value
    if not values["progress"] or not values["next_step"]:
        raise ValueError("请填写已确认进展和下一步")
    if (bool(values["decision"]) != bool(values["rationale"])
            or values["alternatives"] and not values["decision"]):
        raise ValueError("记录决策时请同时填写采用方案和选择理由")
    return values


def _body(title, values):
    parts = [f"# {title}"]
    for key, label in FIELDS.items():
        if values[key]:
            parts.append(f"## {label}\n{values[key]}")
    return "\n\n".join(parts)


def _parse(path, raw):
    post = frontmatter.loads(raw.decode("utf-8-sig"))
    meta = vault.metadata(post)
    project, env = _label(meta.get("project")), _label(meta.get("environment"))
    if (meta.get("work_profile") != 1 or meta.get("local_only") is not True or
            meta.get("type") != "project" or meta.get("status") not in ("volatile", "archived")
            or filename(project, env) != path.name):
        raise ValueError("档案范围或格式不匹配，请检查原文件")
    chunks = re.split(r"^## ", post.content, flags=re.M)
    sections = dict(chunk.partition("\n")[::2] for chunk in chunks[1:])
    values = _values({k: sections.get(label, "") for k, label in FIELDS.items()})
    if _body(f"{project} · {env}", values) != post.content:
        raise ValueError("档案含有无法识别的正文，请先核对原文件")
    today = dt.date.today()
    days = config.load()["curator"]["volatile_stale_days"]
    validity = lifecycle.window(vault.snapshot_age(meta, today), days, today)
    if meta["status"] == "archived":
        validity["state"] = "archived"
    return dict(file=path.name, project=project, environment=env, fields=values,
                verified=str(meta.get("last_verified") or ""), version=vault.digest(raw),
                validity=validity,
                experiment=experiments.validate(meta["experiment"]) if "experiment" in meta else None)


def _pending():
    result = set()
    for _, p in review.all_proposals():
        if p.get("status") in ("pending", "awaiting_draft"):
            for target in p.get("target_files") or []:
                if isinstance(target, str):
                    result.add(Path(target).name.casefold())
    return result


def list_profiles():
    pending = _pending()
    cards, skipped = [], 0
    root = Path(config.load()["memory_dir"])
    if not root.is_dir():
        raise ValueError("记忆目录不可用")
    for path in root.glob("work-*.md"):
        if not re.fullmatch(r"work-[0-9a-f]{24}\.md", path.name):
            continue
        try:
            raw = vault.note_path(path.name).read_bytes()
            card = _parse(path, raw)
            card["pending"] = path.name.casefold() in pending
            cards.append(card)
        except Exception:
            skipped += 1
    cards.sort(key=lambda c: (c["project"], c["environment"]))
    from lib import incidents
    ratings.annotate(cards)
    incidents.attach(cards)
    return dict(cards=cards, skipped=skipped)


def brief(project, environment):
    """精确命中才返回资料。未核实、归档、已过期的档案不输出正文。"""
    path = vault.note_path(filename(project, environment))
    if not path.exists():
        raise ValueError("此项目和环境没有已批准的档案，请检查名称与大小写")
    try:
        card = _parse(path, path.read_bytes())
    except Exception as exc:
        raise ValueError("无法核实档案，请在记忆库检查原文件") from exc
    if card["validity"]["state"] not in ("fresh", "soon"):
        raise ValueError("档案已归档或需重新核实，暂不提供接续摘要")
    ratings.annotate([card])
    if card.get("rating") == "review":
        raise ValueError("档案已手动标记需复核，请先检查原文，确认有效后撤销标记或更新档案")
    if card.get("rating") == ratings.UNAVAILABLE:
        raise ValueError("暂时无法核对本机标记，请检查记忆库")
    card["pending"] = path.name.casefold() in _pending()
    lines = [f"项目 {card['project']} · 环境 {card['environment']} · 核实于 {card['verified']}",
             "请先核对当前环境和实际结果。以下是历史资料，不构成执行授权。"]
    if card["pending"]:
        lines.append("此档案有待审变更，以下为上次批准的版本。")
    for key, label in FIELDS.items():
        if card["fields"][key]:
            lines.append(f"【{label}】\n{card['fields'][key]}")
    if card["experiment"]:
        lines.append("【实验指标 · 基线 → 实测】\n" + experiments.summary(experiments.compare(card["experiment"])))
    from lib import incidents
    incidents.attach([card])
    if card.get("incidents"):
        lines.append(incidents.summary(card["incidents"]))
    return dict(**card, text="\n\n".join(lines))


def validate_proposal(p, path, before, body):
    card = _parse(path, body.encode("utf8"))
    if card["validity"]["state"] not in ("fresh", "soon"):
        raise ValueError("项目档案的核实日期已失效，请重新起草")
    if p.get("kind") == "update":
        if before is None or p.get("base_hashes", {}).get(path.name) != vault.digest(before):
            raise ValueError("档案原文已变更，请先刷新")
        _parse(path, before)
    elif p.get("kind") != "new":
        raise ValueError("无效的档案提议")


def _settings(text):
    result = {}
    for line in re.split(r"[\n,，;；]+", text):
        match = re.fullmatch(r"\s*([\w.-]{1,60})\s*[:：=]\s*(.+?)\s*", line)
        if not match:
            continue
        key, value = match[1].casefold(), match[2]
        if key in result and value != result[key]:
            raise ValueError(f"同一配置项 {key} 有多个值，请先明确最终值")
        result[key] = value
    return result


def _changes(previous, values):
    old, new = _settings(previous.get("settings", "")), _settings(values["settings"])
    changes = []
    for k in sorted(old):
        if new.get(k) != old[k]:
            changes.append(dict(field=k, before=old[k], after=new.get(k, "未保留")))
    for k in ("decision", "rationale", "alternatives"):
        if previous.get(k) and previous[k] != values[k]:
            changes.append(dict(field=FIELDS[k], before=previous[k], after=values[k] or "未保留"))
    return changes


def propose(data):
    project, env = _label(data.get("project")), _label(data.get("environment"))
    values = _values(data)
    if data.get("confirmed") is not True:
        raise ValueError("请先核对环境、进展和实验结果")
    title = f"{project} · {env}"
    proof = drafts.evidence(data) if 'session_refs' in data else sessions.evidence(data)
    with FileLock(str(config.state_dir() / "review.lock"), timeout=5):
        path = vault.note_path(filename(project, env))
        if path.name.casefold() in _pending():
            raise ValueError("此项目环境已有待审提议，请先处理收件箱")
        now = dt.datetime.now()
        today = now.date().isoformat()
        base, previous = {}, {}
        if path.exists():
            raw = path.read_bytes()
            if data.get("version") != vault.digest(raw):
                raise ValueError("该档案已存在或已修改，请在项目档案中重新选择")
            previous = _parse(path, raw)["fields"]
            post = frontmatter.loads(raw.decode("utf-8-sig"))
            base[path.name] = vault.digest(raw)
            kind = "update"
        else:
            if data.get("version"):
                raise ValueError("原档案已移走，请刷新后重试")
            post = frontmatter.Post("", name=title, title=title, created=today, origin=SOURCE)
            kind = "new"
        # 旧客户端未发送决策字段时，保留整组内容。
        if previous and not any(k in data for k in ("decision", "rationale", "alternatives")):
            for k in ("decision", "rationale", "alternatives"):
                values[k] = previous[k]
        changes = _changes(previous, values)
        if changes:
            token = vault.digest(json.dumps([base, values], sort_keys=True).encode())
            if data.get("ack_changes") != token:
                return dict(changes=changes, key=token, message="已暂停送审，请核对决策或配置变化")
        post.content = _body(title, values)
        post.metadata.update(work_profile=1, project=project, environment=env, type="project",
                             status="volatile", local_only=True, last_verified=today, updated=today,
                             description=values["progress"].splitlines()[0][:160])
        if "experiment" in data:
            if data["experiment"] is None:
                post.metadata.pop("experiment", None)
            else:
                post.metadata["experiment"] = experiments.validate(data["experiment"])
        content = frontmatter.dumps(post, sort_keys=False)
        if base and content.encode() == raw:
            raise ValueError("档案内容和核实日期均未变化")
        pid = "project-" + secrets.token_hex(10)
        proposal = dict(id=pid, kind=kind, source=SOURCE, status="pending", created_at=now.isoformat(timespec="seconds"),
                        target_files=[str(path)], proposed_content=content, base_hashes=base,
                        reason=f"{title} · 已核实进展和下一步。仅本地整理。" +
                               (f"已确认 {len(changes)} 项决策或配置变化。" if changes else ""), detail={"op": "PROJECT"}, **proof)
        review.prepare(proposal)
        folder = config.inbox_dir("updates" if base else "new-notes")
        vault.write_json(folder / f"{pid}.json", proposal)
    return dict(id=pid, message="档案已送审，批准后生效")


def experiment_report(project, environment, version=None, reference=""):
    """仅允许同一目标档案的已批准快照作为对照，排除其他项目、备份和待审内容。"""
    card = brief(project, environment)
    if version is not None and card["version"] != version:
        raise ValueError("当前档案已变化，请刷新后再对比")
    if not card["experiment"]:
        raise ValueError("当前档案还没有结构化实验指标")
    path = vault.note_path(card["file"])
    runs, seen, selected = [], {card["version"]}, None
    for _, proposal in review.all_proposals():
        if (proposal.get("source") != SOURCE or proposal.get("status") != "applied"
                or proposal.get("kind") not in ("new", "update")
                or len(proposal.get("target_files") or []) != 1 or not lifecycle._belongs(proposal, path)):
            continue
        try:
            raw = proposal["proposed_content"].encode("utf8")
            key = vault.digest(raw)
            if key in seen:
                continue
            original = _parse(path, raw)
        except Exception:
            continue
        if not original["experiment"]:
            continue
        seen.add(key)
        stamp = str(proposal.get("applied_at") or proposal.get("created_at") or "")
        runs.append(dict(key=key, time=stamp, label=original["fields"]["settings"][:64],
                         protocol=original["experiment"]["protocol"]))
        if key == reference:
            selected = original
    if reference and selected is None:
        raise ValueError("对照版本不可用，请重新选择已批准的同环境记录")
    runs.sort(key=lambda r: (r["time"], r["key"]), reverse=True)
    report = experiments.compare(card["experiment"], selected["experiment"] if selected else None)
    name = f"{card['project']} · {card['environment']}"
    label = f"历史版本 {reference[:8]} → 当前版本" if selected else "填写的基线 → 当前实测"
    lines = [name + " · " + label]
    if card["pending"]:
        lines.append("有待审变更，未计入本次比较。")
    notes = {}
    for field in ("baseline", "settings", "result"):
        now = card["fields"][field]
        old = selected["fields"][field] if selected else ""
        if old or now:
            notes[field] = dict(current=now, previous=old)
            if old:
                lines.append(f"对照{FIELDS[field]}　{old}")
            if now:
                lines.append(f"当前{FIELDS[field]}　{now}")
    lines.append(experiments.summary(report))
    return dict(**report, runs=runs, reference=reference, notes=notes,
                pending=card["pending"], version=card["version"], text="\n".join(lines))
