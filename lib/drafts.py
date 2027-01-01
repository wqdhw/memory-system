"""从用户选定的本地会话摘录生成可编辑的项目候选，预览不写文件。"""
import re
import sqlite3

from lib import config, sessions

LIMIT = 6
FIELDS = ("project", "environment", "progress", "next_step", "blockers")
LABEL = re.compile(r"^(项目名称|项目名|项目|环境名称|环境名|环境|project|environment|env)\s*[:：=]\s*(.+)$", re.I)
ENV = re.compile(r"(?:生产|测试|开发|演示|本地|线上|线下|集成|预发|验证|仿真|灰度)(?:环境|区)(?:[ ]?[A-Z]\d*)?"
                 r"|本地|线上|线下|开发机|测试机|正式环境|\b(?:staging|production|localhost|dev|prod|uat)\b", re.I)
PROJECT = re.compile(r"^(?:(?:请|帮我|关于|针对|继续优化|优化|完善|部署|更新|维护|修复|开发|我的|这个|这套)\s*)*"
                     r"([\w.-]{2,18}?(?:系统|平台|服务|项目|工作台|框架|工具))(?=在|已|的|还|上|[ ：:]|$)")
REQUEST = re.compile(r"^(?:请|帮我|帮忙|麻烦|需要|希望|你来|能否|能不能|可以帮|please\b|can you\b)", re.I)
ACTION = re.compile(r"整理|修改|更新|优化|处理|生成|检查|验证|增加|新增|支持|提供|创建|添加|提取|转换|部署|启动|运行|"
                    r"实现|合并|总结|分析|查看|执行|安装|调整|导出|下载|编写|撰写|设计|对比|搜集|查询|修复|跟踪|"
                    r"构建|补充|对齐|同步|测试|配置|刷新|重试|监控|研究|评估|集成|接入|迁移|打造|完善|发布|扩展|"
                    r"拉取|汇总|输出|看一下|看下|看看|跑一下|改一下|重构|优化下|写一个|记录|升级|补齐|比较")
DIRECT = re.compile(r"^(?:请|先|再|继续|接着|帮我|帮忙|给我|你来|麻烦|现在|然后|去|再来|重新|直接|\s)*"
                    r"(?:" + ACTION.pattern + r").{2,}$")
INTENT = re.compile(r"^(?:把|将|需要|我想|我要|我需要|按照|根据|基于|针对|能不能|给我|希望|用|再|让|请|帮|你|先)")
TENTATIVE = re.compile(r"不|没|未|已经|已完成|完成了|失败|报错|结果|异常|之后|之前|如果|假设|计划中|刚才|曾经|不要|取消|"
                       r"问题|是否|完成后|后再|后就|成功|权限|删除|移除|清空|批准|同意|重置|授权|账号|命令|请问|么|为何|示例")
NEXT = re.compile(r"^(?:下一步|接下来|待办|后续计划|后续要|明天要|计划|todo\b|next step\b)\s*[:：]?\s*", re.I)
BLOCK = re.compile(r"待核实|待确认|阻碍|阻塞|卡在|卡住|没解决|未解决|暂时无法|仍然?无法|依然|报错|失败|超时|异常|"
                   r"无法|未通过|还没完成|尚未完成|\b(?:blocked|blocking|blocker|failed|timeout)\b", re.I)
DONE = re.compile(r"已(?:经)?(?:全部|成功|顺利)?(?:完成|通过|验证|部署|发布|修复|合并|更新|上线|解决|提交|确认|核对|安装|迁移|导出)"
                  r"|完成了|部署成功|验证通过|测试通过|修复了|做完了|装好了|已经完成|已经.{1,16}(?:好了|成功了|完了)|\b(?:completed|deployed|resolved|passed)\b", re.I)
UNSURE = re.compile(r"[?？]|吗|么|是否|有没有|如何|怎么|能否|帮我|请|要求|需要|希望|确认一下|检查一下|"
                    r"如果|假设|举例|例如|比如|示例|假如|可能|预计|计划|打算|准备|目标|应该|之后|以后|再去|之前|"
                    r"^(?:等|待|检查|验证一下|确认是否|假定|假装|看看|看下|查询|分析|统计|展示|列出|整理|总结|查看|把|将|一旦)|"
                    r"(?:通过|完成|成功|上线|部署|解决|修复)(?:后|再|就|的话|才能|才可以)|"
                    r"不|没|未|尚|先确认|检查是否|待|条件|后再|后就|取消|撤销|回退|回滚|据说|听说|好像|貌似|似乎|待验证|待确认|"
                    r"\b(?:if|not|never|maybe|once|when|before|after|should|please|could|is it|was it)\b", re.I)
CORRECTION = re.compile(r"更正|纠正|改为|改成|不要|不用|取消|撤销|回滚|回退|说错|以此为准|不再|已解决|已恢复|已失效|作废")
# 同一句话可能带有多个字段。先保留完整问句的语气，再拆出短语。
BOUNDARY = re.compile(r"[,，、]|\s+(?=(?:项目(?:名称)?|环境(?:名称)?|下一步|进展|待办|阻碍|已完成)\s*[:：])")


def _selected(data):
    source, refs = data.get("session_source"), data.get("session_refs")
    if ("session_ref" in data or source not in tuple(sessions.SOURCES) or not isinstance(refs, list)
            or not 1 <= len(refs) <= LIMIT or not all(isinstance(r, str) and re.fullmatch("[a-f0-9]{64}", r) for r in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError("请选择同一会话、同一天的 1 至 6 条不同摘录")
    opt = config.load(refresh=True).get("harvest", {}).get("sources", {}).get(source, {})
    if not opt.get("enabled"):
        raise ValueError("会话来源已停用，请刷新")
    found = {}
    try:
        for sid, item in sessions._entries(source, opt, set()):
            if item["ref"] in refs:
                found[item["ref"]] = (sid, item)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
        raise ValueError("会话来源暂不可用，请刷新") from None
    if len(found) != len(refs):
        raise ValueError("有摘录已变化、过期或无法读取，请重新选择")
    if len({(sid, item["time"][:10]) for sid, item in found.values()}) != 1:
        raise ValueError("请仅选择同一会话、同一天的摘录")
    return source, [found[r][1] for r in refs]


def evidence(data):
    """送审时再从本机按标识读取，客户端传来的文字和候选不作为来源证明。"""
    source, items = _selected(data)
    return dict(evidence=[m["text"] for m in items], source_refs=[
        dict(evidence_index=i, source=sessions.SOURCES[source], ts=m["ts"], message=m["ref"][:12], excerpt=True)
        for i, m in enumerate(items)])


def _analyse(items):
    candidates = {key: [] for key in FIELDS}
    warnings = []

    def add(key, value, reason, auto=False):
        value = value.strip()
        if not value or len(value) > (60 if key in ("project", "environment") else 220):
            return
        if any(mark in value for mark in ("〔地址已隐藏〕", "…", "## ", "://")) or not value.isprintable():
            return
        if key in ("project", "environment") and re.search(r"[\[\]，。；：!?？]", value):
            return
        bucket = candidates[key]
        if not any(c["value"] == value for c in bucket):
            bucket.append(dict(value=value, index=index, reason=reason, auto=auto))

    for index, m in enumerate(items):
        text = m["text"]
        if CORRECTION.search(text):
            warnings.append("摘录含变更或撤销表述，请按时间核对最新要求。")
        for sentence in re.split(r"(?<=[。！？!?;；])", text):
            question = bool(re.search(r"[?？]|是否|吗|能否|有没有", sentence))
            uncertain = bool(UNSURE.search(sentence))
            for part in BOUNDARY.split(sentence):
                clause = part.strip(" \t。；;！!")
                if not clause or "〔地址已隐藏〕" in clause or "…" in clause:
                    continue
                label = LABEL.fullmatch(clause)
                if label:
                    field = "project" if label[1].startswith("项目") or label[1].lower() == "project" else "environment"
                    add(field, label[2], "明确名称", not question)
                    continue
                for match in ENV.finditer(clause):
                    add("environment", match[0], "环境线索")
                project = PROJECT.match(clause)
                if project and not re.search(r"我|你|之前|现在|假设|如何|这个|其他|哪个|是否|当前|如果", project[1]):
                    add("project", project[1], "名称线索")
                if re.search(r"不要|取消|作废|不用|不再|回滚|撤销|别再", clause):
                    continue
                planned = NEXT.match(clause)
                if planned and not re.search(r"[?？]|吗", sentence):
                    add("next_step", clause[planned.end():], "明确计划", not TENTATIVE.search(clause))
                    continue
                if question:
                    continue
                done = DONE.search(clause)
                problem = BLOCK.search(clause)
                if re.search(r"没有异常|未出现|已恢复|排除|避免|防止|未发现|确认无|无异常|无报错|没报错", clause):
                    problem = None
                resolved = re.search(r"已(?:经)?(?:解决|恢复|修复)|修复了|解决了", clause)
                if done and not uncertain and (not problem or resolved):
                    add("progress", clause, "完成表述", True)
                elif problem and not resolved and not REQUEST.match(clause):
                    add("blockers", clause, "待核实现象")
                elif not done and (REQUEST.match(clause) or DIRECT.match(clause)
                                   or (INTENT.match(clause) and ACTION.search(clause))):
                    if len(clause) >= 4:
                        add("next_step", clause, "历史请求", bool(DIRECT.match(clause)) and
                            not TENTATIVE.search(sentence) and len(clause) <= 100)
                elif not done and ACTION.search(clause) and not TENTATIVE.search(clause):
                    add("next_step", clause, "任务线索")

    if any(len(candidates[k]) > 1 for k in ("project", "environment")):
        warnings.append("摘录可能涉及不同项目或环境，请只保留同一范围的记录。")
    if candidates["blockers"] and candidates["progress"]:
        warnings.append("同时发现进展与异常，请确认哪些仍未解决。")
    warnings = list(dict.fromkeys(warnings))
    fill = {k: rows[0]["value"] for k, rows in candidates.items()
            if len(rows) == 1 and rows[0]["auto"] and not warnings}
    return dict(candidates=candidates, fill=fill, warnings=warnings)


def preview(data):
    source, items = _selected(data)
    items.sort(key=lambda m: m["ts"], reverse=True)
    return dict(source=source, name=sessions.SOURCES[source], items=items, **_analyse(items))
