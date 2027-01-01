"""带来源的关系视图。精确档案键和可唯一解析的双链才参与关联。"""
import re

from lib import catalog, daily, incidents, layers, preferences, projects, quality, vault

TECH = ("Python","Git","GitHub","SQL","SQLite","Docker","Kubernetes","Linux","Windows","PowerShell",
        "Markdown","Obsidian","JavaScript","TypeScript","Java","Rust","Redis","PostgreSQL","MySQL",
        "CUDA","PyTorch","ONNX","MiniLM","Basic Memory","MCP","Codex","OpenCode","ZCode")
TERMS = {word:re.compile(r"(?<![a-z0-9_])"+re.escape(word)+r"(?![a-z0-9_])",re.I) for word in TECH}


def network():
    notes, skipped = catalog.load_memories()
    eligible = {m["file"] for m in layers.inventory()["rows"] if m["tier"]==0}
    ready = {p["file"]:p for p in daily.board()["ready"]}
    faults = {i["file"]:i for i in incidents.library()["cards"] if i["eligible"]}
    confirmed = {p["file"] for p in preferences.records() if p["usable"]}
    pending = projects._pending()
    nodes, edges = {}, set()

    def vertex(key, kind, title, source=""):
        nodes[key] = dict(id=key,kind=kind,title=title,source=source)

    def edge(a,b,kind):
        if a!=b:
            edges.add((a,b,kind))

    for n in notes:
        fn = n["file"]
        if fn not in eligible or fn.casefold() in pending:
            continue
        try:
            meta, body = catalog.note_data(vault.note_path(fn))
        except (OSError,ValueError):
            continue
        if ((meta.get("work_profile") and fn not in ready) or
                (meta.get("incident_profile") and fn not in faults) or
                (meta.get("preference_id") and fn not in confirmed)):
            continue
        kind = "项目" if fn in ready else "故障" if fn in faults else "记忆"
        vertex(fn,kind,n["title"],fn)
        text = n["title"]+"\n"+body
        for word, term in TERMS.items():
            if term.search(text):
                vertex("tech:"+word,"技术",word)
                edge(fn,"tech:"+word,"提到")
        if fn in ready:
            profile = ready[fn]
            for key,label,verb in (("decision","决策","采用"),("blockers","阻碍","待解决")):
                if profile[key]:
                    vertex(key+":"+fn,label,profile[key][:160],fn)
                    edge(fn,key+":"+fn,verb)
    for start,targets in quality.references(notes):
        if len(targets)==1 and start in nodes:
            end = next(iter(targets))
            if end in nodes:
                edge(start,end,"引用")
    for fn,fault in faults.items():
        profile = projects.filename(fault["project"],fault["environment"])
        if fn in nodes and profile in nodes:
            edge(profile,fn,"同环境经验")
    return dict(nodes=list(nodes.values()), edges=[dict(a=a,b=b,kind=k) for a,b,k in sorted(edges)],
                hidden=len(notes)+len(skipped)-sum(m["file"] in nodes for m in notes))
