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

## 本地记忆工作台

在配置好的 Python 3.13 环境中运行 `python dashboard.py`，打开 [本地工作台](http://127.0.0.1:8390/)。Windows 可复制 `run_dashboard.bat.example` 为 `run_dashboard.bat` 并填写本机路径。服务只监听回环地址。前端静态文件在 `web/`，无需 npm 或 CDN。

- **查找**　按 `Ctrl K` 搜索标题、文件名、描述和正文。搜索按中日韩双字词组、英文单词和完整短语排序，归档记忆降权。记忆库可以按类型和状态筛选。
- **浏览**　点图谱节点阅读正文和双向关联。拖动画布平移，按加减键缩放，或切换列表。虚线环表示快照。总数排除配置的索引页，索引实体按 Basic Memory 项目统计。
- **记录**　“记录记忆”只生成本地待审提议。通过收件箱预览正文、差异和证据。合并提议同时显示两个文件。驳回可以附原因。
- **批准**　网页二次确认后与命令行共用 `apply_review.py`。预览后文件变化需重新确认。原件和旧索引备份在 `inbox/applied-backups/<id>/`，写入中发生异常时尝试回滚。索引刷新失败会另行提示，已写入的 Markdown 会保留。
- **评测**　将 `eval_golden.example.json` 复制为本地 `eval_golden.json`，替换为自己的问题与目标文件名。在“检索体检”中对比本地全文首位、Basic Memory 原始首位、去索引首位和前三命中率。按笔记去重，执行异常单独计数。结果只留在服务内存中。

其他助手可以直接读取 Markdown 或用只读命令检索，无需启动网页。示例在仓库根目录执行。

```bash
python recall.py "项目 备份位置" -k 3 --json
python -m unittest discover -s tests -v
```

网页、命令行全文搜索、预览和评测都无需调用提取模型。原有周度 `harvest.py` 会将选中的会话片段、记忆清单、候选合并正文等交给 `config.json` 配置的模型服务。正则脱敏有局限，启用前请核对来源、服务和数据范围。`--dry-run` 仍会调用模型、生成提议和报告，仅跳过保存游标。提取失败时任务非零退出，保留原游标。每个来源按时间连续读取，超限部分留到下轮，同一毫秒的记录一起处理。

## 组件

| 文件 | 职责 | 调度 |
|---|---|---|
| `curator.py` | volatile 快照过期检查（>30 天提议归档）、fastembed 相似度聚类（>0.85 提议合并）、重建 basic-memory 索引、日报 | 每晚 22:30（无 LLM） |
| `harvest.py` | 增量读取会话日志 → GLM 蒸馏出 ADD/UPDATE/NOOP 建议（带溯源证据）；为相似合并对起草合并稿 | 每周日 21:00（有 LLM） |
| `apply_review.py` | inbox 审批闸门：`--list / --show / --approve / --reject`。approve 时自动备份原件→原子写入→同步 MEMORY.md 索引行→子进程刷新当前项目索引 | 手动 / agent 代审 |
| `lib/memapi.py` | basic-memory 0.20.x 进程内 API（嵌入向量、reindex 装配） | — |
| `lib/logminers.py` | 四个会话日志源的增量读取器（SQLite 成对拷贝只读 + 密钥脱敏） | — |
| `lib/llm.py` | OpenAI 兼容客户端；API key 运行时从外部 JSON 读取，绝不落盘 | — |

## 快速开始

依赖：Windows + Python 3.12~3.13（**3.15 会被 basic-memory 拒绝**，见下方已知坑）、[basic-memory](https://github.com/basicmachines-co/basic-memory)（记忆索引层，自带 MCP server 可挂给任意 agent）、一个 OpenAI 兼容的 LLM API key（如智谱 GLM）。

```bash
# 1) 建 venv（uv 可以用自家镜像拉 Python 3.13）
uv venv --python 3.13 %USERPROFILE%\.local\bm313-venv
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe -m ensurepip --upgrade
%USERPROFILE%\.local\bm313-venv\Scripts\python.exe -m pip install "basic-memory==0.20.3" "fastmcp==3.0.1" "filelock>=3"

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

## 可视化仪表盘（dashboard.py）

实时观察记忆系统是否有效的本地页面：**每次刷新现读数据**，不是静态快照。

```bash
pythonw dashboard.py        # 然后打开 http://127.0.0.1:8390
```

内容：
- **记忆图谱**：节点=每条记忆（颜色=type，虚线=volatile），边=wiki 链接，点节点看详情
- **健康卡片**：记忆总数/状态分布、volatile 新鲜度（30 天内核实比例）、索引规模（实体/FTS/向量）、收件箱待审、**提议接受率**
- **🩺 一键体检**：跑黄金检索集（`eval_golden.json`，10 题），三个口径——recall@1 严格 / 去索引@1（跳过 MEMORY.md 索引文件）/ 去索引@3，逐题显示命中名次和分数
- **收件箱/审批历史** + **最近两份 curator/harvest 报告**全文

开机自启（免管理员）：把 `launch_dashboard.vbs`（内容见下）放进启动文件夹 `shell:startup`：

```vbs
Set sh = CreateObject("WScript.Shell")
sh.Run """C:\Users\你\.local\bm313-venv\Scripts\pythonw.exe"" ""C:\Users\你\memory-system\dashboard.py""", 0, False
```

体检暴露短板的实例：bge-small-en（英文模型）处理中文查询 recall@3 只有 60%，根因清晰可查（嵌入模型语言不匹配）——这正是"可视化观察有效性"的价值。

## 数据边界（重要）

`.gitignore` 挡住了所有本机数据：`inbox/`（记忆提议正文）、`reports/`、`state/`（游标）、`config.json`（真实路径）、`run_*.bat`（真实路径）、`eval_golden.json`（个人问题）。**仓库里只有代码和脱敏模板。** 记忆内容本体（Markdown 目录）从来不在本仓库内。

安全机制：会话文本、记忆清单和合并正文进 LLM 前做常见密钥模式脱敏（`lib/logminers.redact`）；SQLite 源先成对拷贝 db+wal 再只读；LLM 的 key 运行时从外部 JSON 读，不进代码。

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
