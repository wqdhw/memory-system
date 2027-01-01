"""全文 / 语义 / 混合。模型为可选依赖，只有显式建好的本机索引才参与检索。"""
from lib import retrieval, semantic
from lib.catalog import search as lexical_search

MODES = ("lexical", "semantic", "hybrid")
ALGORITHM = "MiniLM-int8+RRF-v2"


def fuse(lexical, meaning):
    """加权倒数排名融合。低分词面重合只提供少量支持，分数不表示概率。"""
    top = lexical[0]["score"] if lexical else 0
    if not meaning:
        if top < 5 and not any("exact" in row["fields"] for row in lexical):
            return []
        return [dict(r, lexical_rank=i, semantic_rank=None) for i, r in enumerate(lexical, 1)]
    weight = min(1., (top / 8.) ** 2)
    a = {r["file"]:(i,r) for i,r in enumerate(lexical,1)}
    b = {r["file"]:(i,r) for i,r in enumerate(meaning,1)}
    result = []
    for name in dict.fromkeys([*a, *b]):
        i, lex = a.get(name, (None, None))
        j, sem = b.get(name, (None, None))
        if not sem and top < 5:
            continue
        points = (weight/(5+i) if lex else 0) + (1/(5+j) if sem else 0)
        row = dict(lex or sem, score=round(100*points, 4), lexical_rank=i, semantic_rank=j)
        if sem:
            row.update(cosine=sem["cosine"], matched=sem["matched"])
            if lex:
                row["fields"] = [*lex["fields"], "semantic"]
                if (not lex["snippet"] or top < 5) and sem["snippet"]:
                    row["snippet"] = sem["snippet"]
        result.append(row)
    result.sort(key=lambda r:-r["score"])
    # 两条强词面匹配可能指向不同笔记。保留前三名中的一个位置给接近的候选。
    if top >= 12 and len(lexical) >= 2 and lexical[1]["score"] >= top * 2/3:
        for item in lexical[:2]:
            pos = next(i for i,r in enumerate(result) if r["file"] == item["file"])
            if pos >= 3:
                candidate = result.pop(pos)
                candidate["reserved"] = True
                result.insert(2, candidate)
    # 两个强词面分数非常接近，或词面弱且语义首位优势明显时，在前三条内消歧。
    if meaning and lexical:
        winner = meaning[0]["file"]
        margin = meaning[0]["score"] - (meaning[1]["score"] if len(meaning)>1 else .32)
        tied = (top >= 12 and len(lexical) >= 2 and lexical[1]["score"] >= .95*top
                and winner in {r["file"] for r in lexical[:2]})
        if tied or (top < 5 and margin >= .09):
            for i, row in enumerate(result[:3]):
                if row["file"] == winner and i:
                    result.insert(0, dict(result.pop(i), disambiguated=True))
                    break
    return result


def semantic_results(index, query, lexical):
    # 编号始终按原文精确过滤，不允许向量补入其他项目。
    allowed = {r["file"] for r in lexical} if retrieval.identifiers(query) else None
    if allowed == set():
        return []
    return index.rank(query, allowed)


def run(query, mode="hybrid"):
    if mode not in MODES:
        raise ValueError("无效检索模式")
    query = query.strip()
    if not query:
        return [], mode, None
    if mode == "lexical":
        return lexical_search(query), "lexical", None
    try:
        docs = semantic.snapshot()
        lexical = retrieval.rank(query, docs.values())
        index = semantic.Index(docs)
        meaning = semantic_results(index, query, lexical)
        if mode == "semantic":
            return meaning, "semantic", None
        merged = fuse(lexical, meaning)
        return merged, "hybrid", None
    except Exception as exc:
        # 包括未安装 ONNX Runtime、模型不兼容、文件发生变化等情况。
        msg = str(exc) if isinstance(exc, semantic.Unavailable) else "本机语义模型暂不可用"
        return lexical_search(query), "lexical", msg + "，已使用全文检索"
