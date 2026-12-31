# memory-system 🌙

**sleep-time 记忆整理系统** —— 一个独立于任何 AI agent（ZCode / opencode / Claude Code / Codex 均可）的本地记忆库后台维护系统。

设计思想来自 memU / claude-mem / Letta 的 "sleep-time compute"：**整理记忆是后台定时任务，不是会话里顺手做的事**。自动化模式为半自动——LLM 起草 + inbox 人工/agent 审批，记忆目录永远是唯一真相源。

```
┌─────────── 读取方（任意 agent / Obsidian）───────────┐
│                                                      │
▼                      ▼（语义检索 MCP）                ▼
═════════════ 记忆目录：纯 Markdown + frontmatter ══════════════
        ▲                                     ▲
        │ 仅经 apply_review.py 审批后原子落盘    │
┌───────┴────────────┐              ┌─────────┴─────────┐
│ curator.py（每晚）   │              │ harvest.py（每周日）│
│ · volatile 过期检查  │              │ · 增量读会话日志     │
│ · fastembed 相似聚类 │              │ · GLM 蒸馏 ADD/     │
│ · 重建语义索引       │◄──合并对起草──│   UPDATE/NOOP+溯源  │
└────────────────────┘              └───────────────────┘
        │ 提议只进 inbox/（待审批）            │
        ▼                                   ▼
      reports/ 日报                    apply_review.py 审批闸门
```

## 组件

| 文件 | 职责 | 调度 |
|---|---|---|
| `curator.py` | volatile 快照过期检查（>30 天提议归档）、fastembed 相似度聚类（>0.85 提议合并）、重建 basic-memory 索引、日报 | 每晚 22:30（无 LLM） |
| `harvest.py` | 增量读取会话日志 → GLM 蒸馏出 ADD/UPDATE/NOOP 建议（带溯源证据）；为相似合并对起草合并稿 | 每周日 21:00（有 LLM） |
| `apply_review.py` | inbox 审批闸门：`--list / --show / --approve / --reject`。approve 时自动备份原件→原子写入→同步 MEMORY.md 索引行→子进程重索引 | 手动 / agent 代审 |
| `lib/memapi.py` | basic-memory 0.20.x 进程内 API（嵌入向量、reindex 装配） | — |
| `lib/logminers.py` | 四个会话日志源的增量读取器（SQLite 成对拷贝只读 + 密钥脱敏） | — |
| `lib/llm.py` | OpenAI 兼容客户端；API key 运行时从外部 JSON 读取，绝不落盘 | — |

## 快速开始

依赖：Windows + Python 3.12~3.13（**3.15 会被 basic-memory 拒绝**，见下方已知坑）、[basic-memory](https://github.com/basicmachines-co/basic-memory)（记忆索引层，自带 MCP server 可挂给任意 agent）、一个 OpenAI 兼容的 LLM API key（如智谱 GLM）。

```bash
# 1) 建 venv（uv 可以用自家镜像拉 Python 3.13）
uv venv --python 3.13 %USERPROFILE%\.local\bm313-venv
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe -m ensurepip --upgrade
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe -m pip install "basic-memory==0.20.3" "fastmcp==3.0.1"

# 2) 配置
copy config.example.json config.json   # 填入真实路径
copy run_curator.bat.example run_curator.bat
copy run_harvest.bat.example run_harvest.bat

# 3) 手动跑一次维护层
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe curator.py

# 4) 试跑提取层（不推进游标）
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe harvest.py --days 7 --dry-run

# 5) 审批收件箱
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe apply_review.py --list
```

注册 Windows 计划任务（git bash 下加 `MSYS_NO_PATHCONV=1`）：

```bash
schtasks /create /tn "MemoryCurator-Nightly" /tr "\"C:\Users\你\memory-system\run_curator.bat\"" /sc daily /st 22:30 /f
schtasks /create /tn "MemoryHarvest-Weekly"  /tr "\"C:\Users\你\memory-system\run_harvest.bat\"" /sc weekly /d SUN /st 21:00 /f
```

## 数据边界（重要）

`.gitignore` 挡住了所有本机数据：`inbox/`（记忆提议正文）、`reports/`、`state/`（游标）、`config.json`（真实路径）、`run_*.bat`（真实路径）。**仓库里只有代码和脱敏模板。** 记忆内容本体（Markdown 目录）从来不在本仓库内。

安全机制：所有文本进 LLM 前过密钥正则脱敏（`lib/logminers.redact`）；SQLite 源先成对拷贝 db+wal 再只读；LLM 的 key 运行时从外部 JSON 读，不进代码。

## 已知坑（踩过并修掉的）

1. **Python 3.15**：basic-memory 全部正式版 `requires-python <3.15`，pip 只能解析到 0.0.0 占位包 → 用 3.12/3.13 venv
2. **fastmcp 版本三体**：basic-memory 0.20.3 需 `fastmcp>=3.0.1,<4`；3.4.x 删了 `from fastmcp import Context`；2.x 缺 auth 模块 → 钉 3.0.1
3. **sqlite-vec 0.1.9 Windows 路径 bug**：`loadable_path()` 忘加 `.dll` 后缀（DLL 明明在包里）→ 打两行补丁
4. **basic-memory 连接级加载缺口**：部分 SQL 路径没加载 vec0 扩展就操作虚拟表 → 在 `db.py` 的连接钩子补加载（需解包 SQLAlchemy 的 `AsyncAdapt_aiosqlite_connection`）
5. **镜像网络**：某些国内 pip 镜像对 uv 的下载客户端会 RST，对 pip 没事 → 「uv 出解释器、pip 出装包」分工
6. **思考模型小预算空回复**：GLM 思考模型 max_tokens 太小会被思考吃光 → 带 `thinking:{type:disabled}` 或加大预算

## 评测指标（怎么知道它好不好）

- **黄金检索集 recall@1**（核心）：列「问题→应命中哪条记忆」用 bm_search 回归
- **提议接受率**：approve / (approve+reject)，>60% 为健康
- **新鲜度达标率**：volatile 快照 30 天内核实比例（curator 日报自动算）
- **误报率**：merge 提议中真重复占比；重复起草拦截（重跑 0 重复）
- 学术基准参考：LoCoMo / LongMemEval / MemoryAgentBench（适合系统间相对比较，个人库不必全套跑）

## 适配其他 agent

系统本身零 agent 依赖（Python 脚本 + 文件 + 定时任务）。agent 只需两件事：
1. 把 basic-memory 的 MCP server 挂进该 agent 的配置（opencode / Claude Code / Cursor 均支持）
2. 在该 agent 的全局指令文件里加一段「记忆收件箱」说明（inbox 位置 + 审批命令 + 审批准则），让会话能代审
