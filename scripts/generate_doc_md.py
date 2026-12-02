"""Generate 源程序文档 — 完整 markdown 格式"""
import os
import re
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "软著材料", "源程序文档_完整版.md")

SKIP_DIRS = {"__pycache__", ".git", ".claude", "node_modules", "dist",
             "scripts", "data", "软著材料", "frontend", "docker", ".vscode"}

def rel(path):
    return os.path.relpath(path, ROOT).replace("\\", "/")

def collect_py_files():
    files = []
    for root, dirs, filenames in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in filenames:
            if f.endswith(".py"):
                files.append(os.path.join(root, f))
    return sorted(files)

def extract_docstring(filepath):
    """Extract module docstring and key classes/functions."""
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except:
        return "", [], [], []

    # Module docstring
    mod_doc = ""
    lines = content.split("\n")

    # Find module docstring
    in_doc = False
    doc_lines = []
    for line in lines[:50]:
        stripped = line.strip()
        if stripped.startswith('"""') or stripped.startswith("'''"):
            if in_doc:
                break
            in_doc = True
            if len(stripped) > 3:
                doc_lines.append(stripped[3:].rstrip('"""').rstrip("'''"))
            continue
        if in_doc:
            doc_lines.append(stripped)
    mod_doc = " ".join(doc_lines).strip()[:500]

    # Find classes
    classes = re.findall(r'^class\s+(\w+)\s*(?:\(([^)]*)\))?:', content, re.MULTILINE)
    class_list = [(name, bases.strip() if bases else "") for name, bases in classes]

    # Find top-level functions
    funcs = re.findall(r'^def\s+(\w+)\s*\([^)]*\)\s*(?:->\s*\S+)?\s*:', content, re.MULTILINE)
    # Filter out private/internal functions for listing
    public_funcs = [f for f in funcs if not f.startswith("_")][:30]
    private_funcs = [f for f in funcs if f.startswith("_") and not f.startswith("__")][:10]

    return mod_doc, class_list, public_funcs, private_funcs


def build_module_doc():
    """Generate module-by-module documentation."""
    sections = []
    files = collect_py_files()

    # Group by directory
    groups = {}
    for f in files:
        d = os.path.dirname(rel(f))
        groups.setdefault(d, []).append(f)

    for dirname in sorted(groups.keys()):
        section_id = dirname.replace("/", "-").replace(".", "")
        if not section_id:
            section_id = "root"

        sections.append(f"\n## 模块目录: `{dirname}/`\n")

        for fpath in groups[dirname]:
            fname = os.path.basename(fpath)
            mod_doc, classes, funcs, priv_funcs = extract_docstring(fpath)

            sections.append(f"### `{fname}`\n")
            sections.append(f"**路径**: `{rel(fpath)}`  \n")

            # Line count
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    line_count = len(f.readlines())
                sections.append(f"**行数**: {line_count}  \n")
            except:
                pass

            if mod_doc:
                sections.append(f"\n{mod_doc}\n")

            if classes:
                sections.append("\n**类**:\n")
                for cname, bases in classes:
                    base_str = f" ({bases})" if bases else ""
                    sections.append(f"- `{cname}{base_str}`\n")

            if funcs:
                sections.append(f"\n**主要函数** ({len(funcs)}个): ")
                sections.append(", ".join(f"`{f}`" for f in funcs))
                sections.append("\n")

            if priv_funcs:
                sections.append(f"\n**内部函数**: ")
                sections.append(", ".join(f"`{f}`" for f in priv_funcs))
                sections.append("\n")

            sections.append("\n---\n")

    return "".join(sections)


def build_architecture_doc():
    """Build architecture overview."""
    return r"""
## 系统架构概述

### 整体分层

```
┌─────────────────────────────────────────────────────────┐
│                    接入层 (API Layer)                     │
│  FastAPI REST Server  +  React SPA Web Frontend         │
│  JWT Auth  +  CORS  +  Streaming SSE                   │
├─────────────────────────────────────────────────────────┤
│                   编排层 (Orchestration)                  │
│  Dynamic Agent Router  +  Planner  +  Replanner         │
│  AgentRegistry (YAML-driven)  +  CommunicationBus       │
├─────────────────────────────────────────────────────────┤
│                 Agent 运行时 (Agent Runtime)              │
│  SubAgent (ReAct Loop)  +  TaskTool (Delegation)       │
│  ContextIsolation (Fork-Merge-Clean)                    │
│  ContextCompressor (3-tier compression)                 │
├─────────────────────────────────────────────────────────┤
│                 基础设施 (Infrastructure)                 │
│  Redis (Cache)  +  ChromaDB (Vector DB)                │
│  CompositeBackend (Virtual FS)  +  SecuritySandbox      │
│  Skills System (4-stage lifecycle)  +  MCP Server       │
└─────────────────────────────────────────────────────────┘
```

### 核心设计理念: Agent = Model + Harness

| 层次 | 职责 | 组件 |
|------|------|------|
| **Model** | 推理、分析、生成能力 | 大语言模型 (DeepSeek / OpenAI 兼容) |
| **Harness** | 记忆、工具、安全、协作 | 15+ 工程组件 |

### 数据流

```
用户提交 Bug 代码 + 任务描述
        │
        ▼
  [动态路由] 关键词匹配 → Agent 组合选择
   (关键词命中 → 零LLM调用 | 关键词未命中 → LLM分类回退)
        │
        ▼
  [Skill 匹配] ChromaDB 语义检索 → 渐进式披露 (800字摘要)
        │
        ▼
  [SubAgent 流水线]
  Reviewer → Analyzer → Fixer → Validator
     │          │         │         │
     └─ DiscussionProtocol ─┘    └─ FeedbackProtocol (≤3轮迭代) ─┘
        │
        ▼
  [HITL 审批] → 返回 Patch + FixedCode + 验证报告
```

### 15+ 核心组件

| # | 组件 | 文件 | 功能 |
|---|------|------|------|
| 1 | CompositeBackend | backends/composite.py | 虚拟文件系统，透明路由 LocalFS/Redis/ChromaDB |
| 2 | ContextIsolation | context_isolation.py | 上下文隔离 Fork-Execute-Merge |
| 3 | SecuritySandbox | sandbox/sandbox.py | Docker 容器隔离执行 |
| 4 | ContextCompressor | context_compressor.py | Token 计数 + 滑动窗口 + LLM 摘要 |
| 5 | AgentRegistry | delegation/agent_registry.py | YAML 驱动 Agent 注册中心 |
| 6 | SubAgent | delegation/sub_agent.py | 子 Agent 运行时 ReAct 循环 |
| 7 | TaskTool | delegation/task_tool.py | 主 Agent 动态委派子 Agent |
| 8 | CommunicationBus | communication.py | Agent 间消息 + 讨论/反馈协议 |
| 9 | HierarchicalMemory | redis_memory.py | 分层记忆 (短期 Redis + 长期 ChromaDB) |
| 10 | TrajectoryStore | trajectory_store.py | Think/Act/Observe 全链路轨迹 |
| 11 | HITLManager | human_in_the_loop.py | 双层人机协同中断 |
| 12 | TaskPersistence | task_persistence.py | 任务快照 + 崩溃恢复 |
| 13 | SkillManager | skills/manager.py | Skills 四阶段生命周期 |
| 14 | SkillRouter | skills/skill_router.py | Skill → Agent 自动匹配 |
| 15 | IntentMatcher | intent_matcher.py | Embedding + LLM 两层匹配 |
| 16 | Planner/Replanner | planner.py / replanner.py | 任务生成 + 失败重规划 |
| 17 | MCP Server | mcp_server/mcp_server.py | JSON-RPC 2.0 标准化工具接口 |
"""


def build_api_doc():
    """API documentation."""
    return r"""
## API 接口文档

### 基础信息

- **基础路径**: `http://host:port/api`
- **认证方式**: JWT Token (Bearer)
- **响应格式**: JSON

### Bug 修复接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/bug/submit` | 提交 Bug 修复任务 (异步) |
| POST | `/api/bug/submit-sync` | 提交 Bug 修复任务 (同步) |
| GET | `/api/bug/task/{task_id}` | 查询任务状态 |
| GET | `/api/bug/tasks` | 列出所有任务 |

### Skill 管理接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/skills` | 列出所有 Skill |
| GET | `/api/skills/{name}` | 获取 Skill 详情 |
| POST | `/api/skills` | 创建新 Skill |
| PUT | `/api/skills/{name}` | 更新 Skill |
| DELETE | `/api/skills/{name}` | 删除 Skill |
| POST | `/api/skills/search` | 语义搜索 Skill |

### 系统接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/agents` | 列出可用 Agent |
| GET | `/api/stats` | 系统统计 |
| POST | `/api/register` | 用户注册 |
| POST | `/api/login` | 用户登录 |
| GET | `/api/hitl/pending` | 待审批列表 |
| POST | `/api/hitl/approve` | 审批操作 |
| POST | `/api/session/resume` | 恢复崩溃会话 |

### MCP 工具接口 (13个标准工具)

| 类别 | 工具 | 说明 |
|------|------|------|
| BugFix | `analyze_code` | Reviewer + Analyzer 协同分析 |
| BugFix | `generate_patch` | Fixer 生成修复补丁 |
| BugFix | `run_test` | Validator 验证修复 |
| BugFix | `query_defects4j` | 查询 Defects4J 数据集 |
| BugFix | `full_bugfix` | 完整四阶段修复 |
| Skill | `search_skills` | ChromaDB 语义搜索 |
| Skill | `list_skills` | 列出所有 Skill |
| Skill | `load_skill` | 加载完整 Skill |
| Skill | `create_skill` | 创建新 Skill |
| Skill | `update_skill` | 更新 Skill |
| Skill | `recommend_skill_action` | 创建/更新建议 |
| Skill | `download_skill` | 下载 Skill |
| Skill | `assign_skill` | 移动 Skill scope |
"""


def build_core_design_doc():
    """Core design document chapters."""
    return r"""
## 第一章 软件概述

### 1.1 基本信息

| 项目 | 内容 |
|------|------|
| 软件全称 | OpenHarness BugFix 多智能体协作自动化代码修复平台 |
| 软件简称 | OpenHarness BugFix Agent |
| 版本号 | V3.0 |
| 开发语言 | Python (后端) / TypeScript (前端) / YAML (配置) |
| 软件类型 | 人工智能应用软件 |

### 1.2 软件定位

本软件是一个基于大语言模型的多智能体协作自动化代码修复平台。核心思路是将代码修复拆解为**审查、分析、修复、验证**四个环节，每个环节交由独立的 AI Agent 负责，Agent 之间以流水线方式协作。

采用 **Agent = Model + Harness** 的设计理念，将大语言模型的推理能力与工程骨架系统深度整合。

### 1.3 适用场景

- 软件开发团队的代码审查自动化
- CI/CD 流水线中的自动 Bug 检测与修复
- 遗留代码库的安全漏洞排查
- 编程教学中的代码质量评估
- 企业内部的代码规范检查与自动化整改

---

## 第二章 系统架构设计

### 2.1 整体分层架构

**第一层 (接入层)**: FastAPI Web 服务器 + React Web 前端，提供 REST API 与人机交互界面。

**第二层 (编排层)**: 动态路由 + Agent 调度 + 结果汇总，负责任务分解与流程控制。

**第三层 (Agent 运行时)**: SubAgent 独立上下文 + ReAct 循环推理 + 工具调用执行。

**第四层 (基础设施层)**: ChromaDB 向量库、Redis 缓存、Docker 沙箱、虚拟文件系统。

### 2.2 核心设计理念: Agent = Model + Harness

| 层次 | 职责 | 说明 |
|------|------|------|
| Model (模型层) | 推理、分析、生成 | 大语言模型提供核心智能 |
| Harness (工程骨架) | 记忆、工具、安全、协作 | 15+ 组件为模型赋能 |

同一个基础模型，加上 Harness 之后，从简单的 API 调用脚本升级为完整的 Agent 系统。

### 2.3 四大核心模块

1. **动态 Agent 路由**: 关键词匹配 + LLM 分类双层决策，平均节省 43.6% 大模型调用
2. **动态委派架构**: YAML 驱动 + 注册中心 + SubAgent 独立上下文与 ReAct 循环
3. **双层上下文管理**: 压缩层 (Token计数+滑动窗口+摘要卸载) + 隔离层 (Fork-Execute-Merge)
4. **Skills 自我进化**: 增量同步 + 渐进式披露 + 自主扩展 + ChromaDB/Redis 跨会话持久化

---

## 第三章 核心功能设计

### 3.1 动态 Agent 路由

传统多 Agent 方案采用固定串行管道——不论任务简单或复杂，所有 Agent 全部运行，造成大量 LLM 调用浪费。本软件设计双层路由策略：

- **第一层 (关键词匹配)**: 解析任务描述中的关键词直接匹配 Agent 组合，零 LLM 调用、零延迟
- **第二层 (LLM 分类)**: 关键词未命中时回退到大模型进行语义分类决策
- **依赖补全**: 自动确保 Agent 序列完整 (修复必须验证，分析必须审查先行)

Benchmark 测试 30 条用例，综合节省约 **43.6%** 的 LLM 调用量。

### 3.2 YAML 驱动 Agent 架构

每个 Agent 由独立 YAML 文件定义，包含五个核心字段：

| 字段 | 说明 |
|------|------|
| `name` | Agent 标识名 |
| `system_prompt` | 系统提示词，定义角色和任务 |
| `tools` | 可用工具列表 |
| `skills` | 关联领域技能 |
| `output_schema` | 结构化输出规范 |

AgentRegistry 启动时自动扫描 `config/agents/` 目录并加载所有定义。新增 Agent 仅需添加一份 YAML 文件，无需修改任何代码。

### 3.3 SubAgent 运行时与 ReAct 循环

主 Agent 通过 TaskTool 动态创建 SubAgent 实例，SubAgent 在独立上下文中执行 ReAct 循环:

- **Think 阶段**: LLM 分析当前状态，输出 JSON 格式决策 (动作类型、参数)
- **Act 阶段**: 程序解析 JSON，执行对应工具调用
- **Observe 阶段**: 执行结果回传 LLM，进入下一轮推理
- **Reflect 阶段**: 评估上一步结果，必要时修正策略

每 Agent 最多迭代 **3 轮**，完成后汇总为结构化 JSON 报告，SubAgent 实例自动销毁。

### 3.4 代码审查、分析、修复、验证流水线

| Agent | 职责 | 输出 |
|-------|------|------|
| **审查 Agent (reviewer)** | 六维度静态分析 (空指针/异常/线程安全/边界/逻辑/性能) | 含严重级别和行号的 Bug 列表 |
| **分析 Agent (analyzer)** | 判定真伪阳性，追溯根因，评估影响，对比方案 | 分析报告 + 修复建议 |
| **修复 Agent (fixer)** | 生成 Unified diff 精确补丁 | 补丁 + 修复后代码 |
| **验证 Agent (validator)** | 编译/逻辑/副作用/回归 四维验证 | 验证报告 |

验证不通过自动打回重新生成补丁，循环迭代直至修复达标。

### 3.5 Skills 知识库自我进化

四阶段机制实现知识持续积累与高效利用:

| 阶段 | 机制 | 效果 |
|------|------|------|
| 一. 增量同步 | 新增 Skill 自动切块、向量嵌入、入库 ChromaDB | 知识即插即用 |
| 二. 渐进式披露 | 语义匹配后仅注入 800 字符摘要 | Token 从 ~5000 降至 ~500 (↓90%) |
| 三. 自主扩展 | Agent 发现未知问题时自动创建/更新 Skill | 知识越用越丰富 |
| 四. 跨会话持久化 | ChromaDB 持久化 + Redis 热缓存 | 新 Skill 立即可用 |

### 3.6 上下文智能管理

同时解决**上下文窗口溢出**和**Agent 间信息污染**两个问题:

**压缩层 (ContextCompressor)**:
- 精确 Token 计数 (tiktoken)
- 上下文超限时自动触发 LLM 摘要压缩
- 历史消息转存 ChromaDB 长期记忆，需要时可检索回调

**隔离层 (ContextIsolation)**:
- **Fork**: 从父边界派生子边界，过滤敏感字段
- **Execute**: 子 Agent 在独立边界内运行
- **Merge**: 仅回传结构化结论，私有上下文随子边界销毁
- **三态继承**: 公开全量继承 / 敏感不可见 / 中间过程留子边界

### 3.7 人机协同安全机制 (HITL)

双层 HITL (Human-in-the-Loop) 机制:

| 层级 | 触发条件 | 行为 |
|------|---------|------|
| 第一层 | Agent 缺少输入信息 | 主动中断，向用户发起补充请求 |
| 第二层 | 文件写入/命令执行等高风险操作 | 暂停等待人工审批 |
| 通用策略 | 审批超时 | 默认拒绝执行 |

所有审批决策有完整审计记录，支持事后回溯。

### 3.8 MCP 标准化工具服务

内置符合 **Model Context Protocol (MCP)** 标准的 JSON-RPC 2.0 服务端:
- 将代码分析、补丁生成、Skill 管理等核心能力封装为 **13 种标准工具**
- 支持 **stdio** 和 **HTTP SSE** 两种传输模式
- 任何兼容 MCP 协议的 AI 客户端均可通过统一接口发现和调用

### 3.9 Web 可视化操作界面

基于 React 的 Web 前端提供:
- 代码在线提交 (支持多语言代码片段)
- Agent 执行进度实时可视化
- 修复前后代码差异对比
- 历史任务列表与详细执行报告
- Skill 知识库浏览与管理

---

## 第四章 数据处理流程

### 4.1 整体数据流

```
用户提交代码 + 任务描述
    → 路由规划 (关键词匹配 / LLM 分类)
    → Skill 语义匹配 (ChromaDB 检索)
    → SubAgent ReAct 循环执行
    → Agent 间上下文接力 (前序结果注入后续 context)
    → 汇总持久化
    → 返回响应
```

### 4.2 数据安全设计

| 机制 | 说明 |
|------|------|
| 上下文隔离 | 每个 SubAgent 在独立边界运行，敏感字段不可见 |
| 安全沙箱 | 高风险代码通过 Docker 容器隔离执行，执行完自动销毁 |
| 审批机制 | 写文件、执行命令等操作前需人工审批 |
| 轨迹审计 | 所有 Think-Act-Observe 步骤完整记录可回溯 |

---

## 第五章 安全设计

### 5.1 安全设计原则

| 原则 | 说明 |
|------|------|
| 最小权限 | 每个 Agent 仅获取完成当前任务所需的最小数据集 |
| 纵深防御 | 上下文隔离 + Docker 沙箱 + 人工审批 三层防护 |
| 审计完备 | 所有关键操作有完整的时间戳和决策记录 |
| 默认拒绝 | 审批超时或无法判定时默认拒绝执行 |

### 5.2 隔离机制

**上下文隔离三态继承**:
- 公开信息全量继承
- 敏感信息 (API Key, 用户凭证) 不可见
- 中间过程留在子边界，随子边界销毁

**Docker 安全沙箱**:
- 网络隔离 (`--network=none`)
- 只读挂载项目目录
- CPU 与内存资源限制
- Docker 不可用时自动降级为本地文件系统执行

### 5.3 全链路容错降级

| 层级 | 故障 | 降级方案 |
|------|------|---------|
| 认证 | JWT 过期/无效 | 自动降级 anonymous |
| 数据 | Redis 不可用 | Python dict 内存后备 |
| 执行 | Docker 不可用 | LocalFSBackend 本地文件系统 |
| Agent | 单 Agent 失败 | Replanner 重规划 (≤3次) |
| 进程 | 进程崩溃 | TaskPersistence 快照恢复 + Session Resume |
| Skill | YAML 不可用 | 硬编码 fallback 定义 |

---

## 第六章 技术指标

### 6.1 性能指标

| 指标 | 数值 |
|------|------|
| 单次简单代码审查 | 3-5 秒 |
| 完整四 Agent 修复流程 | 15-30 秒 |
| 动态路由 LLM 调用节省率 | 约 43.6% |
| 渐进式披露 Token 节省率 | 约 90% (5,000 → 500 tokens) |
| SubAgent 最大迭代次数 | 3 轮 |

### 6.2 兼容性

| 维度 | 支持范围 |
|------|---------|
| 编程语言 | Java, Python |
| 大模型 | DeepSeek 及 OpenAI 兼容接口 |
| 通信协议 | MCP (JSON-RPC 2.0), REST API |
| 存储后端 | ChromaDB (向量), Redis (缓存), 本地文件系统 |
| 操作系统 | Linux / Windows / macOS |
| 部署方式 | Docker Compose 一键部署 |

---

## 第七章 项目目录结构

```
openharness-bugfix-agent/
├── server.py                         # FastAPI 主入口，流水线编排
├── agent/
│   ├── backends/                     # 虚拟文件系统
│   │   ├── composite.py              # CompositeBackend 路由层
│   │   ├── local.py                  # LocalFSBackend 本地文件系统
│   │   ├── memory.py                 # MemoryBackend 内存后端
│   │   └── skills.py                 # SkillsBackend 技能存储
│   ├── delegation/                   # 多 Agent 委派系统
│   │   ├── agent_definition.py       # YAML 驱动的 Agent 定义结构
│   │   ├── agent_registry.py         # Agent 注册中心 (全局单例)
│   │   ├── sub_agent.py              # 子 Agent 运行时 (ReAct 循环)
│   │   └── task_tool.py              # 任务委派工具 (主→子)
│   ├── sandbox/                      # Docker 安全沙箱
│   │   └── sandbox.py                # 容器管理 + 执行隔离
│   ├── skills/                       # Skills 技能系统
│   │   ├── manager.py                # SkillManager (4-Stage 生命周期)
│   │   ├── skill_router.py           # Skill→Agent 分级关键词匹配
│   │   ├── progressive.py            # 渐进式披露 + Frontmatter 解析
│   │   ├── persistence.py            # ChromaDB + Redis 持久化
│   │   ├── tools.py                  # MCP 工具定义 + Agent 工具包装
│   │   └── bundled/                  # 内置 5 个 Skill
│   ├── context_isolation.py          # 上下文隔离 (Fork-Merge-Clean)
│   ├── context_compressor.py         # 上下文压缩 (三层递进)
│   ├── human_in_the_loop.py          # HITL 人机协同 (双层中断)
│   ├── task_persistence.py           # 任务持久化 + 崩溃恢复
│   ├── communication.py              # Agent 通信总线 + Discussion/Feedback 协议
│   ├── redis_memory.py               # 分层记忆 (短期 Redis + 长期 ChromaDB)
│   ├── trajectory_store.py           # 全链路轨迹记录
│   ├── intent_matcher.py             # 意图匹配引擎 (Embedding + LLM)
│   ├── planner.py                    # 任务计划生成
│   ├── executor.py                   # Agent 步骤执行器
│   └── replanner.py                  # 失败重规划
├── config/agents/                    # Agent YAML 配置定义
│   ├── code-reviewer.yaml
│   ├── bug-analyzer.yaml
│   ├── code-fixer.yaml
│   └── test-validator.yaml
├── mcp_server/                       # MCP JSON-RPC 服务端
│   └── mcp_server.py
├── frontend/                         # React SPA 前端
│   └── src/
│       ├── pages/
│       │   ├── Dashboard.jsx         # 控制台首页
│       │   ├── LoginPage.jsx         # 登录页
│       │   └── TaskDetail.jsx        # 任务详情
│       └── components/
│           ├── CodeForm.jsx          # Bug 提交表单
│           ├── PipelineProgress.jsx  # 流水线进度
│           ├── ResultsPanel.jsx      # 结果展示
│           ├── StatsCards.jsx        # 统计卡片
│           └── TaskHistory.jsx       # 历史任务
├── docker/                           # Docker 部署配置
├── data/benchmark/                   # 基准测试套件
├── data/workspace/                   # Agent 工作区
├── pyproject.toml                    # 项目元数据
├── docker-compose.yml                # 一键部署
└── requirements.txt                  # Python 依赖
```

---

## 第八章 Agent 配置说明

### 8.1 Agent 定义结构

每个 Agent 由一个 YAML 文件定义，核心字段:

```yaml
name: code-reviewer
description: 代码审查专家，发现潜在缺陷
version: "3.0"
tags: [code-review, bug-detection, static-analysis]
system_prompt: |
  你是一位资深代码审查专家...
capabilities:
  - 静态代码分析
  - 空指针检测
  - 线程安全检查
tools:
  - read_file
  - grep_search
  - glob_search
skills:
  - code-review
  - null-safety
output_schema:
  type: object
  properties:
    bugs:
      type: array
      ...
```

### 8.2 内置 Agent 类型

| Agent | YAML | 职责 |
|-------|------|------|
| code-reviewer | config/agents/code-reviewer.yaml | 多维度静态分析，发现潜在 Bug |
| bug-analyzer | config/agents/bug-analyzer.yaml | 根因分析，真伪判定，影响评估 |
| code-fixer | config/agents/code-fixer.yaml | 生成 Unified diff 格式精确补丁 |
| test-validator | config/agents/test-validator.yaml | 编译/逻辑/副作用/回归验证 |

### 8.3 新增 Agent 步骤

1. 在 `config/agents/` 创建 `{agent-name}.yaml`
2. 填写 name, system_prompt, tools, skills, output_schema
3. 重启服务 (或调用 API 触发热加载)
4. 无需修改任何 Python 代码

---

## 第九章 Skill 知识库管理

### 9.1 Skill 概念

- **与 Agent 的区别**: Agent 是执行角色，Skill 是知识资产
- **与 Tool 的区别**: Tool 执行操作，Skill 指导如何操作

### 9.2 Skill 文件格式

```markdown
---
name: null-safety-check
description: 空指针安全检查最佳实践
tags: [java, null-safety, code-review]
version: "1.0"
scope: global
---

# 空指针安全检查

## 检测步骤
1. 检查所有变量声明是否可能为 null
2. 追踪 Optional 的使用情况
...
```

### 9.3 Skill 生命周期

```
创建 (手动/Agent自动) → 入库 (切块+向量化+ChromaDB)
  → 检索 (语义搜索) → 使用 (800字摘要注入)
  → 更新 (Agent自动扩展) → 淘汰 (归档/删除)
```

### 9.4 渐进式披露

| 方式 | Token 消耗 | 效果 |
|------|-----------|------|
| 全量注入 (4个Skill) | ~5,000 | 完整信息 |
| 渐进式披露 | ~500 | 节省 90%，按需加载 |

800 字符阈值为实验验证的最优平衡点。

---

## 第十章 安装部署指南

### 10.1 环境要求

- Python 3.10+
- Docker Desktop (可选，用于安全沙箱)
- Redis (可选，无 Redis 时自动降级为内存存储)
- Node.js 18+ (前端)

### 10.2 安装步骤

```bash
# 1. 克隆仓库
git clone https://github.com/shilv520/openharness-bugfix-agent.git
cd openharness-bugfix-agent

# 2. 配置环境
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY 等

# 3. 安装依赖
pip install -r requirements.txt
cd frontend && npm install && cd ..

# 4. 启动服务
# 方式一: Docker Compose
docker-compose up -d

# 方式二: 手动启动
uvicorn server:app --host 0.0.0.0 --port 8000 --reload
# 另开终端: cd frontend && npm run dev
```

### 10.3 验证部署

```bash
curl http://localhost:8000/api/health
# 预期: {"status": "healthy", "components": {...}}
```

---

## 第十一章 术语表

| 术语 | 说明 |
|------|------|
| **Agent** | 智能体，具备独立推理和行动能力的 AI 单元 |
| **ReAct** | Reasoning + Acting，推理与行动交替的 Agent 执行模式 |
| **SubAgent** | 子 Agent，由主 Agent 动态创建，独立上下文执行，执行完销毁 |
| **Harness** | 工程骨架，为 LLM 提供记忆、工具、安全等能力的组件集合 |
| **Skill** | 可复用知识包，封装特定场景的检测步骤和修复策略 |
| **HITL** | Human-in-the-Loop，关键决策保留人工干预 |
| **MCP** | Model Context Protocol，大模型工具调用标准化协议 |
| **ChromaDB** | 开源向量数据库，用于语义检索和长期记忆 |
| **Redis** | 开源内存数据库，用于会话缓存和热数据加速 |
| **Docker** | 容器化平台，用于服务部署和安全沙箱隔离 |
| **Token** | 大语言模型处理文本的最小语义单元 |
| **Unified Diff** | 标准的代码差异/补丁表示格式 |
| **JSON-RPC** | 基于 JSON 编码的远程过程调用协议 |
| **JWT** | JSON Web Token，无状态身份认证机制 |
"""


def build_source_listing():
    """Append all source code as documentation appendix."""
    lines = ["\n---\n\n# 附录: 完整源代码清单\n"]

    files = collect_py_files()
    total_lines = 0

    for fpath in files:
        rp = rel(fpath)
        lines.append(f"\n## `{rp}`\n")
        lines.append("\n```python\n")
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
                total_lines += content.count("\n")
                lines.append(content)
        except Exception:
            lines.append("# [无法读取文件]\n")
        lines.append("\n```\n")

    lines.insert(1, f"\n共 {len(files)} 个源文件，约 {total_lines} 行代码\n")
    return "".join(lines), total_lines


def main():
    print("正在生成源程序文档 Markdown...")

    parts = []

    # 封面
    parts.append(f"""# OpenHarness BugFix Agent V3.0 — 源程序文档

**多智能体协作自动化代码修复平台**

版本: V3.0
日期: {datetime.now().strftime('%Y年%m月')}
开发语言: Python / TypeScript / YAML

---
""")

    # 目录
    parts.append("""
## 目录

1. [软件概述](#第一章-软件概述)
2. [系统架构设计](#第二章-系统架构设计)
3. [核心功能设计](#第三章-核心功能设计)
4. [数据处理流程](#第四章-数据处理流程)
5. [安全设计](#第五章-安全设计)
6. [技术指标](#第六章-技术指标)
7. [项目目录结构](#第七章-项目目录结构)
8. [Agent 配置说明](#第八章-agent-配置说明)
9. [Skill 知识库管理](#第九章-skill-知识库管理)
10. [安装部署指南](#第十章-安装部署指南)
11. [术语表](#第十一章-术语表)
12. [系统架构概述](#系统架构概述)
13. [API 接口文档](#api-接口文档)
14. [模块文档](#模块文档)
15. [附录: 完整源代码清单](#附录-完整源代码清单)

---
""")

    print("  [1/5] 核心设计文档...")
    parts.append(build_core_design_doc())

    print("  [2/5] 架构概述...")
    parts.append(build_architecture_doc())

    print("  [3/5] API 文档...")
    parts.append(build_api_doc())

    print("  [4/5] 模块文档...")
    parts.append(build_module_doc())

    print("  [5/5] 源程序代码...")
    source_block, total_lines = build_source_listing()
    parts.append(source_block)

    content = "\n".join(parts)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(content)

    size_kb = os.path.getsize(OUT) / 1024
    print(f"\n=== 完成 ===")
    print(f"输出文件: {OUT}")
    print(f"文件大小: {size_kb:.0f} KB")
    print(f"源代码行数: {total_lines:,}")


if __name__ == "__main__":
    main()
