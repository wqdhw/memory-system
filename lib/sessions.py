"""按需读取用户输入。不调用模型，不消费提取游标，不保存会话副本。"""
import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path

from lib import config, logminers, retrieval, vault

SOURCES = {"codex_sessions": "Codex", "zcode_db": "ZCode", "opencode_db": "OpenCode"}
TOPICS = {
    "要求变更": r"不要|不用|不需要|别再|改成|改为|纠正|不是|应该是|以后|记住|优先|希望|必须|只允许",
    "部署环境": r"部署|集群|服务器|远程|机器|节点|端口|环境|容器|docker|gpu|npu",
    "实验验证": r"实验|验证|对比|评测|测试|基线|数据集|推理|训练|性能|精度",
    "故障排查": r"故障|异常|报错|修复|失败|排查|卡住|日志|error|traceback",
    "工作进展": r"进度|进展|待办|计划|下一步|接着|继续|之前|上次|跟踪|监控|还剩",
    "文档整理": r"文档|整理|报告|总结|汇报|表格|周报|markdown|ppt",
}
# 保守地略过整条可疑消息。规则不能覆盖所有隐私信息。
SENSITIVE = re.compile(
    r"密[码钥]|口令|令牌|凭据|凭证|验证码|私钥|账号|账户|身份证|银行卡|登录信息|助记词|"
    r"passw(?:or)?d|\bpwd\b|secret|token|api[ _-]?key|bearer|authorization|cookie|ssh[- ]|"
    r"github_pat_|gh[pousr]_|(?:^|\W)sk-|-----BEGIN |[a-z0-9_+/=-]{36,}|"
    r"(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]+@[\w.-]+\.\w+|"
    r"[a-z]+://[^\s/]*@|[?&]\w+=", re.I)
LOCATION = re.compile(
    r"(?:https?|ftp|file)://[^\s，。！？、；]+|(?:[a-z]:[\\/]|\\\\|(?<![\w<])/|~/)[^\s，。！？、；]+|"
    r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?|(?:[\da-f]{0,4}:){3,}[\da-f:.]*|"
    r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", re.I)
FILLER = re.compile(r"(?:好|的|行|那|请|可以|嗯|ok|是|对|确认|收到|谢谢|继续|接着|优化|吧|做|执行|完善|[ ，。!！,.])+", re.I)
DAYS = 30
PAGE = 12


def excerpt(raw):
    text = raw.strip()
    if (not text or len(text) > 2000 or text.count("\n") > 12 or
            text.startswith(("<", "# AGENTS.md", "```", '{"', "[{", "You are ")) or
            SENSITIVE.search(text) or logminers.redact(text) != text):
        return ""
    text = " ".join(LOCATION.sub("〔地址已隐藏〕", text).split())
    if len(text.replace("〔地址已隐藏〕", "")) < 4 or FILLER.fullmatch(text):
        return ""
    return text[:220] + ("…" if len(text) > 220 else "")


def _scan(source, path, since, issues):
    if source == "codex_sessions":
        if not path.is_dir():
            raise FileNotFoundError
        return logminers.iter_codex_sessions(since, root=path, warnings=issues)
    if not path.is_file():
        raise FileNotFoundError
    reader = logminers.iter_zcode_db if source == "zcode_db" else logminers.iter_opencode_db
    return reader(since, live_path=path)


def _entries(source, opt, issues, now=None):
    if now is None:
        now = int(time.time()*1000)
    since = now - DAYS*86400000
    for row in _scan(source, Path(opt["path"]), since, issues):
        ts = row["ts"]
        if not since < ts <= now or not row.get("sid") or row.get("mid") is None:
            continue
        text = excerpt(row["text"])
        if not text:
            continue
        location = [source, row["sid"], row["mid"], ts, row["text"]]
        key = vault.digest(json.dumps(location, ensure_ascii=False).encode())
        topics = [tag for tag, pattern in TOPICS.items() if re.search(pattern, text, re.I)]
        yield row["sid"], dict(ref=key, text=text, topics=topics, ts=ts,
                              time=dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M"))


def query(data):
    """同一条摘录必须包含全部查询词。按来源和会话 ID 分组，永不按标题拼接。"""
    source, topic = data.get("source", ""), data.get("topic", "")
    q, page = data.get("q", ""), data.get("page", 1)
    if (source not in ("", *SOURCES) or topic not in ("", *TOPICS) or
            not isinstance(q, str) or len(q) > 120 or type(page) is not int or not 1 <= page <= 10000):
        raise ValueError("请检查来源、主题、关键词或页码")
    thread = data.get("thread")
    if thread is not None and (not source or not isinstance(thread, str)
                               or not re.fullmatch("[0-9a-f]{64}", thread)):
        raise ValueError("请重新选择会话")
    day = data.get("day")
    now = int(time.time()*1000)
    today = dt.datetime.fromtimestamp(now / 1000).date()
    oldest = (today - dt.timedelta(days=DAYS-1)).isoformat()
    if day is not None and day != "previous":
        if (not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
                or not oldest <= day <= today.isoformat() or vault.parse_date(day) is None):
            raise ValueError("请选择近 30 天内的本机日期")
    terms = retrieval.normalize(q).split()
    cfg = config.load(refresh=True).get("harvest", {}).get("sources", {})
    info, groups = [], {}
    for key, name in SOURCES.items():
        opt = cfg.get(key, {})
        state = dict(id=key, name=name, enabled=bool(opt.get("enabled")),
                     local=opt.get("local_only", key == "codex_sessions") is not False,
                     issue="", count=0)
        info.append(state)
        if not state["enabled"] or (source and source != key):
            continue
        issues = set()
        try:
            for sid, item in _entries(key, opt, issues, now):
                if topic and topic not in item["topics"]:
                    continue
                if terms:
                    normalized = retrieval.normalize(item["text"])
                    if not all(t in normalized for t in terms):
                        continue
                # 先按本机自然日分组，避免同一句话今天重复出现时覆盖昨天的记录。
                date = item["time"][:10] if day else None
                if day and date < oldest:
                    continue
                items = groups.setdefault((key, sid, date), {})
                old = items.get(item["text"])
                if not old or item["ts"] > old["ts"]:
                    items[item["text"]] = item
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
            issues.add("来源不可用，请检查路径或权限")
        state["issue"] = "，".join(sorted(issues))
    calendar = {}
    if day:
        current = today.isoformat()
        yesterday = (today - dt.timedelta(days=1)).isoformat()
        dates = {current: 0, yesterday: 0}
        for _, _, date in groups:
            dates[date] = dates.get(date, 0) + 1
        if day == "previous":
            day = max((d for d, count in dates.items() if d < current and count), default=current)
        dates.setdefault(day, 0)
        calendar = dict(day=day, today=current, yesterday=yesterday,
                        dates=[dict(date=d, count=dates[d]) for d in sorted(dates, reverse=True)])
    for state in info:
        state["count"] = sum(k == state["id"] and d == day for k, _, d in groups)
    cards = []
    for (key, sid, date), items in groups.items():
        if date != day:
            continue
        entries = sorted(items.values(), key=lambda x: x["ts"], reverse=True)
        tag = vault.digest(json.dumps([key, sid], ensure_ascii=False).encode())
        if thread is not None:
            if tag != thread:
                continue
            offset = (page-1)*PAGE
            return dict(source=key, name=SOURCES[key], total=len(entries), page=page,
                        page_size=PAGE, items=entries[offset:offset + PAGE])
        chosen = entries[:2] + (entries[-1:] if len(entries) > 2 else [])
        cards.append(dict(source=key, name=SOURCES[key], thread=tag, count=len(entries), items=chosen))
    if thread is not None:
        raise ValueError("会话已变化、过期或来源不可用，请刷新")
    cards.sort(key=lambda card: card["items"][0]["ts"], reverse=True)
    offset = (page-1)*PAGE
    return dict(sources=info, topics=list(TOPICS), days=DAYS, total=len(cards),
                page=page, page_size=PAGE, cards=cards[offset:offset + PAGE], **calendar)


def resolve(source, ref):
    """证据从已启用来源重新读取，忽略客户端提供的原文。"""
    if source not in tuple(SOURCES) or not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{64}", ref):
        raise ValueError("会话来源无效")
    opt = config.load(refresh=True)["harvest"]["sources"].get(source, {})
    if opt.get("enabled"):
        try:
            for _, item in _entries(source, opt, set()):
                if item["ref"] == ref:
                    return item
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
            pass
    raise ValueError("会话摘录已变化或暂不可用，请刷新后重试")


def evidence(data):
    """只把明确选中的一条摘录保存为审批依据，不带其他会话条目。"""
    if "session_ref" not in data and "session_source" not in data:
        return {}
    source, ref = data.get("session_source"), data.get("session_ref")
    entry = resolve(source, ref)
    return dict(evidence=[entry["text"]], source_refs=[
        dict(evidence_index=0, source=SOURCES[source], ts=entry["ts"],
             message=ref[:12], excerpt=True)])
