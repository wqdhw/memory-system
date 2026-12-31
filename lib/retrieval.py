"""加权全文搜索。中日韩双字词组和拉丁词，完全离线。"""
import math
import re
import unicodedata
from collections import Counter

TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[._-][a-z0-9]+)*|[^\W_]+")
NOISE = {"什么", "怎么", "哪个", "哪些", "哪里", "如何", "多少", "应该", "一个", "the", "how", "what", "is", "to"}


# 只扩展检索词，不改写记忆。同一概念在每个字段中只计一次。
CONCEPTS = (
    ("用户", "个人资料", "user", "profile"),
    ("偏好", "习惯", "preference", "preferences", "prefer", "prefers"),
    ("语言", "语种", "language", "languages"),
    ("交流", "沟通", "communicate", "communication"),
    ("绘图", "画图", "作图", "图表", "draw", "drawing", "diagram", "diagrams", "chart", "charts"),
    ("工具", "tool", "tools", "utility", "utilities"),
    ("软件", "software", "applications"),
    ("脚本", "script", "scripts"),
    ("文件夹", "目录", "folder", "directory", "directories"),
    ("部署", "deploy", "deployment"),
    ("证书", "certificate", "certificates"),
    ("网络", "network", "networking"),
    ("服务器", "server", "servers"),
    ("安装", "install", "installation"),
    ("配置", "设置", "configuration", "config", "settings"),
    ("报错", "错误", "error", "errors"),
    ("超时", "timeout", "timeouts"),
    ("依赖", "dependency", "dependencies"),
    ("升级", "更新", "upgrade", "update"),
    ("补丁", "patch", "patches"),
    ("审批", "批准", "审核", "approve", "approval"),
    ("备份", "backup", "backups"),
    ("恢复", "还原", "restore", "recovery"),
    ("删除", "移除", "delete", "remove"),
    ("索引", "index", "indexing"),
    ("检索", "搜索", "search", "retrieval"),
    ("记忆", "memory", "memories"),
    ("网页", "页面", "webpage", "page", "pages"),
)
# 长编号比“项目”“目录”等共现词更能标识目标。中文前缀取紧邻连字符的两个字。
IDENTIFIER = re.compile(
    r"(?:(?<![a-z0-9])[a-z][a-z0-9]{0,31}-[a-z]{0,6}|[\u3400-\u9fff]{2}-)\d{3,}[a-z]?(?![a-z0-9])"
)


def identifiers(query):
    return set(IDENTIFIER.findall(normalize(query)))


def concept_patterns(phrase):
    patterns = []
    for group in CONCEPTS:
        keys = [re.escape(t) if not t.isascii() else rf"(?<![a-z0-9]){t}(?![a-z0-9])" for t in group]
        others = [key for key in keys if not re.search(key, phrase)]
        if 0 < len(others) < len(keys):
            patterns.append(re.compile("|".join(others)))
    return patterns


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("‐", "-").replace("‑", "-")


def terms(text):
    for word in TOKEN.findall(normalize(text)):
        if "\u3400" <= word[0] <= "\u9fff":
            for i in range(len(word) - 1):
                yield word[i:i+2]
        else:
            yield word
            if re.search(r"[._-]", word):
                yield from (part for part in re.split(r"[._-]", word) if len(part) > 1)


def rank(query, docs):
    phrase = normalize(query).strip()
    if not phrase:
        return []
    words = set(terms(phrase)) - NOISE
    parts = set(phrase.split())
    required = identifiers(phrase)
    aliases = concept_patterns(phrase)
    freq = Counter()
    related_freq = Counter()
    data = []
    for m, body in docs:
        title = normalize(" ".join([m["title"], m["name"], m["file"]]))
        desc = normalize(m["description"])
        content = normalize(body)
        counts = Counter(terms(title))
        counts.update(terms(desc))
        weighted = Counter({k: v*3 for k, v in counts.items() if k in words})
        weighted.update(w for w in terms(content) if w in words)
        freq.update(weighted.keys())
        codes = set(IDENTIFIER.findall("\n".join((title, desc, content)))) if required else set()
        related = [(i, field) for i, pattern in enumerate(aliases)
                   for field, part in (("title",title), ("description",desc), ("body",content))
                   if pattern.search(part)]
        related_freq.update(related)
        data.append((m, title, desc, content, body, weighted, related, codes))
    mean = sum(len(d[3]) for d in data) / max(1, len(data)) or 1
    results = []
    for m, title, desc, content, body, counts, related, codes in data:
        if required and not required.intersection(codes):
            continue
        score = 0
        best, offset = 0, -1
        for term, n in counts.items():
            idf = math.log(1 + (len(data) - freq[term] + .5) / (freq[term] + .5))
            weight = idf * (1 + .4 * min(6, len(term) - 2))
            score += weight * (n * 2.4 / (n + 1.4 * (.65 + .35 * len(content)/mean))
                               + 1.8 * (term in title) + .8 * (term in desc))
            if weight > best and term in content:
                best, offset = weight, content.index(term)
        if phrase in title or phrase in desc or phrase in content:
            score += 12 + 12 * (phrase in title)
            if phrase in content:
                offset = content.index(phrase)
        if len(parts) > 1:
            matches = [t for t in sorted(parts) if t in title or t in desc or t in content]
            if matches:
                score += 10 * (len(matches) / len(parts)) ** 2
                if offset < 0:
                    offset = next((content.index(t) for t in matches if t in content), -1)
        # 按字段单独计算稀有度，避免正文常见词淹没标题中的主题。
        # 折扣孤立的同义词关联。两个或更多独立概念共同出现时用完整权重。
        expansion_weight = 1 if len({i for i,_ in related}) >= 2 else .65
        for i, field in related:
            idf = math.log((len(data) + 1) / (related_freq[i,field] + .5))
            score += expansion_weight * idf * {"title":1.8, "description":.8, "body":1}[field]
            if offset < 0 and field == "body":
                offset = aliases[i].search(content).start()
        if score:
            if m["status"] == "archived":
                score *= .4
            snippet = m["description"] if offset < 0 else body[max(offset-36, 0):offset+115]
            fields = [name for name,field in (("title",title),("description",desc),("body",content))
                      if phrase in field or any(k == name for _, k in related) or any(t in field for t in counts) or
                      (len(parts)>1 and any(t in field for t in parts))]
            if related:
                fields.append("related")
            if any(phrase in f for f in (title,desc,content)):
                fields.append("exact")
            results.append(dict(file=m["file"], snippet=snippet, score=round(score, 3), fields=fields))
    return sorted(results, key=lambda r: -r["score"])
