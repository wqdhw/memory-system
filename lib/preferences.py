"""只提出重复出现的工作习惯。经用户核对和审批的偏好才可用于接续。"""
import datetime as dt
import re
import secrets
from pathlib import Path
import frontmatter
from filelock import FileLock

import apply_review as review
from lib import config, journal, lifecycle, projects, ratings, sessions, vault

SOURCE = "dashboard/preference"
RULES = {
    "language": ("回答语言", "优先使用中文沟通。", r"用中文|中文回答|中文输出|中文回复"),
    "local": ("本机工作", "优先考虑在本机完成工作。", r"本地部署|本机运行|本地运行|在我本地|离线运行"),
    "delivery": ("版本交付", "项目交付时附上提交记录和验证结果。", r"推送到|更新到.{0,5}github|提交到.{0,5}git|同步到.{0,5}github"),
    "continue": ("连续推进", "在已授权的范围内连续完成各步，遇到关键问题再沟通。", r"持续优化|一口气|不用等我|不需要等我|不用每次|持续跟踪"),
    "validation": ("结果核实", "汇报时说明验证方法、结果和未覆盖的情况。", r"验证一下|测试一下|帮我验证|跑一下测试|实测一下|核实一下"),
    "automation": ("重复任务", "重复性任务优先考虑自动化。", r"自动化|自动整理|定时执行|每天自动|自动生成"),
    "brief": ("表达方式", "先给结论，再简要说明依据。", r"简洁一点|简短一点|简单点|直接给我结论|言简意赅"),
}


def _text(value):
    if (not isinstance(value,str) or not 1 <= len(value.strip()) <= 160 or not value.isprintable()
            or sessions.SENSITIVE.search(value) or sessions.LOCATION.search(value)):
        raise ValueError("偏好请填 1 至 160 字的单行文字，勿包含地址、凭据或个人信息")
    return value.strip()


def _read(path, raw):
    post = frontmatter.loads(raw.decode("utf8"))
    k = post.get("preference_id")
    value = _text(post.get("description"))
    if (k not in RULES or path.name != f"pref-{k}.md" or post.get("type")!="preference"
            or post.get("local_only") is not True or post.get("status") not in ("active","archived")
            or post.content != f"# {RULES[k][0]}\n\n{value}"):
        raise ValueError("偏好记录格式不匹配，请检查原文")
    return dict(key=k, value=value, file=path.name, version=vault.digest(raw),
                active=post["status"]=="active")


def records():
    pending = projects._pending()
    approved = set()
    for _, p in review.all_proposals():
        if (p.get("status")!="applied" or p.get("source") not in (SOURCE,"dashboard/restore")
                or not isinstance(p.get("proposed_content"), str)):
            continue
        for t in p.get("target_files") or ():
            if isinstance(t,str) and Path(t).name.startswith("pref-"):
                path = vault.note_path(Path(t).name)
                if lifecycle._belongs(p,path):
                    approved.add((path.name,vault.digest(p["proposed_content"].encode())))
    rows = []
    for k,(title,default,_) in RULES.items():
        filename=f"pref-{k}.md"
        row = dict(key=k,title=title,pending=filename in pending,active=False,version="",value=default)
        try:
            path = vault.note_path(filename)
            if path.exists():
                row.update(_read(path,path.read_bytes()))
                ratings.annotate([row])
                row["held"] = ((filename,row["version"]) not in approved or
                               row.get("rating") in ("review",ratings.UNAVAILABLE))
        except Exception:
            row["held"] = True
        row["usable"] = row["active"] and not row["pending"] and not row.get("held")
        rows.append(row)
    return rows


def suggestions():
    today = dt.date.today()
    items, issues = journal.entries(today-dt.timedelta(days=sessions.DAYS-1),today)
    rows = records()
    for r in rows:
        matches = {}
        for item in items:
            if re.search(RULES[r["key"]][2], item["text"], re.I) and not re.search(
                    r"不用|不要|无需|取消|不再|禁止|不能|不想|别再|不需要自动|[?？]",item["text"]):
                matches.setdefault((item["day"],item["thread"]),item)
        r["count"] = len(matches)
        r["examples"] = [dict(name=m["name"],day=m["day"],text=m["text"]) for m in list(matches.values())[:3]]
    rows.sort(key=lambda r: (r["usable"],r["count"]),reverse=True)
    return dict(rows=rows,issues=issues)


def validate(p,path,before,body):
    _read(path,body.encode())
    if before is not None:
        _read(path,before)
        if p.get("base_hashes",{}).get(path.name)!=vault.digest(before):
            raise ValueError("偏好已变化，请重新核对")


def propose(data):
    key = data.get("key")
    if not isinstance(key,str) or key not in RULES or data.get("confirmed") is not True:
        raise ValueError("请核对偏好")
    value = _text(data.get("value"))
    with FileLock(str(config.state_dir()/"review.lock"),timeout=5):
        path = vault.note_path(f"pref-{key}.md")
        if path.name in projects._pending():
            raise ValueError("已有待审偏好，请先处理收件箱")
        raw = path.read_bytes() if path.exists() else None
        previous = _read(path,raw) if raw is not None else {}
        if previous.get("version","") != data.get("version"):
            raise ValueError("偏好已变化，请重新打开")
        active = data.get("active")
        if type(active) is not bool or (not active and (not previous or value!=previous["value"])):
            raise ValueError("撤销时应保留原有偏好内容")
        if previous.get("active")==active and previous.get("value")==value:
            raise ValueError("偏好尚未变化")
        title = RULES[key][0]
        now = dt.datetime.now()
        post = frontmatter.Post(f"# {title}\n\n{value}", name=path.stem,title=title,description=value,
                                preference_id=key,type="preference",local_only=True,
                                status="active" if active else "archived", updated=str(now.date()))
        pid = "pref-"+secrets.token_hex(10)
        p=dict(id=pid,status="pending",source=SOURCE,kind="update" if previous else "new",
               created_at=now.isoformat(timespec="seconds"),target_files=[str(path)],
               base_hashes={path.name:previous["version"]} if previous else {},
               proposed_content=frontmatter.dumps(post,sort_keys=False),
               reason=("更新偏好" if active else "停用偏好")+" · "+title+"。仅保存人工核对后的内容。")
        review.prepare(p)
        vault.write_json(config.inbox_dir("updates" if previous else "new-notes")/(pid+".json"),p)
        return dict(id=pid, message="已送审，批准后生效")
