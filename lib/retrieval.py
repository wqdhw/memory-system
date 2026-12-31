"""加权全文搜索。中日韩双字词组和拉丁词，完全离线。"""
import math
import re
import unicodedata
from collections import Counter

TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[._-][a-z0-9]+)*|[^\W_]+")
NOISE = {"什么", "怎么", "哪个", "哪些", "哪里", "如何", "多少", "应该", "一个", "the", "how", "what", "is", "to"}


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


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
    freq = Counter()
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
        data.append((m, title, desc, content, body, weighted))
    mean = sum(len(d[3]) for d in data) / max(1, len(data)) or 1
    results = []
    for m, title, desc, content, body, counts in data:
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
        if score:
            if m["status"] == "archived":
                score *= .4
            snippet = m["description"] if offset < 0 else body[max(offset-36, 0):offset+115]
            results.append(dict(file=m["file"], snippet=snippet, score=round(score, 3)))
    return sorted(results, key=lambda r: -r["score"])
