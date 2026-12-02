"""Generate 软件著作权鉴别材料 (source code 60 pages + documentation 60 pages)"""
import os

SOFTWARE_NAME = "OpenHarness BugFix Agent"
VERSION = "V3.0"
LINES_PER_PAGE = 50
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def collect_source_files():
    files = []
    skip_dirs = {"__pycache__", ".git", ".claude", "node_modules", "dist", "scripts", "data", "frontend"}
    skip_patterns = ("benchmark", "demo_", "test_")
    for root, dirs, filenames in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in sorted(filenames):
            if f.endswith(".py") and not any(p in f for p in skip_patterns):
                files.append(os.path.join(root, f))
    files.sort()
    return files


def read_all_lines(files):
    lines = []
    for fpath in files:
        rel = os.path.relpath(fpath, ROOT).replace("\\", "/")
        lines.append(f"# ====== {rel} ======")
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    lines.append(line.rstrip("\n").rstrip("\r"))
        except Exception:
            pass
    return lines


def format_pages(lines, start_page, num_pages, total_pages):
    output = []
    for i in range(num_pages):
        page_no = start_page + i
        line_start = page_no * LINES_PER_PAGE
        line_end = line_start + LINES_PER_PAGE
        page_lines = lines[line_start:line_end]
        if not page_lines:
            break
        output.append(f"{SOFTWARE_NAME}  {VERSION}                                    第 {page_no + 1} 页 / 共 {total_pages} 页")
        output.append("-" * 70)
        output.extend(page_lines)
        output.append("")
    return output


def build_documentation():
    lines = []
    # ── README ──
    readme = os.path.join(ROOT, "README.md")
    if os.path.exists(readme):
        with open(readme, "r", encoding="utf-8") as f:
            for line in f:
                lines.append(line.rstrip("\n").rstrip("\r"))

    # ── ARCHITECTURE ──
    arch = os.path.join(ROOT, "ARCHITECTURE.md")
    if os.path.exists(arch):
        lines.append("")
        with open(arch, "r", encoding="utf-8") as f:
            for line in f:
                lines.append(line.rstrip("\n").rstrip("\r"))

    # ── Additional content to reach minimum page count ──
    extra = [
        "",
        "=" * 60,
        "附录 A  软件版本历史",
        "=" * 60,
        "",
        "V1.0（2026.02）：",
        "    初始版本，实现基本的四 Agent 串行管道（Reviewer-Analyzer-Fixer-Validator）。",
        "    支持 Java 代码的空指针 Bug 检测和基础修复。",
        "    采用 LangGraph 编排 Agent 协作流程。",
        "",
        "V2.0（2026.03）：",
        "    重构为 YAML 驱动 Agent 架构，Agent 定义从硬编码改为配置文件。",
        "    实现 SubAgent 运行时和 ReAct 循环，主 Agent 动态委派子 Agent。",
        "    引入双层上下文管理（ContextCompressor + ContextIsolation）。",
        "    添加 Skills 增量同步和渐进式披露机制（Token 消耗降低约 90%）。",
        "",
        "V3.0（2026.05）：",
        "    实现动态 Agent 路由（关键词 + LLM 双层决策，节省约 43.6% LLM 调用）。",
        "    添加完整的人机协同（HITL）双层中断机制。",
        "    添加 MCP JSON-RPC 2.0 标准化工具服务。",
        "    添加 ChromaDB 向量检索 + Redis 热缓存双层存储。",
        "    添加安全沙箱（Docker 容器隔离执行）。",
        "    添加 Skills 自主扩展（Agent 自动创建/更新 Skill）。",
        "    添加 TaskPersistence 任务持久化与崩溃恢复。",
        "    添加 TrajectoryStore 全链路轨迹追踪。",
        "    添加 React Web 前端界面。",
        "    支持通过 Docker Compose 一键部署。",
        "",
        "=" * 60,
        "附录 B  项目目录结构",
        "=" * 60,
        "",
        "openharness-bugfix-agent/",
        "├── agent/                    # Agent 核心模块",
        "│   ├── backends/            # 虚拟文件系统（Composite/Local/Memory/Skills）",
        "│   ├── delegation/          # 动态委派（Agent 定义/注册/SubAgent/TaskTool）",
        "│   ├── sandbox/            # 安全沙箱（Docker 隔离执行）",
        "│   └── skills/             # Skills 系统（加载/管理/路由/持久化/渐进式披露）",
        "├── config/agents/          # Agent YAML 配置文件（4 种 Agent）",
        "├── graph/                  # LangGraph 编排图",
        "├── mcp_server/             # MCP JSON-RPC 服务端",
        "├── frontend/               # React Web 前端",
        "├── docker/                 # Docker 部署配置",
        "├── server.py               # FastAPI 主服务入口",
        "├── requirements.txt        # Python 依赖清单",
        "├── pyproject.toml          # 项目元数据与 MCP 包定义",
        "└── docker-compose.yml      # 一键部署配置",
        "",
        "=" * 60,
        "附录 C  技术指标汇总",
        "=" * 60,
        "",
        "C.1 性能指标",
        "    单次简单代码审查平均耗时：3-5 秒",
        "    完整四 Agent 修复流程平均耗时：15-30 秒",
        "    动态路由 LLM 调用节省率：约 43.6%",
        "    渐进式披露 Token 节省率：约 90%（5,000 → 500 tokens）",
        "    支持并行 SubAgent 数量：视硬件资源而定，建议 4-8 个",
        "",
        "C.2 质量指标",
        "    Bug 识别准确率（常见模式）：高（空指针/异常处理/边界条件覆盖良好）",
        "    补丁可直接应用率：高（Unified diff 格式，可被 git apply 直接使用）",
        "    误报率：中级（复杂逻辑场景下偶有误报，分析 Agent 负责过滤）",
        "",
        "C.3 兼容性",
        "    支持编程语言：Java、Python（可扩展）",
        "    支持大模型：DeepSeek、OpenAI 兼容接口",
        "    支持通信协议：MCP（JSON-RPC 2.0）、REST API",
        "    支持存储后端：ChromaDB（向量）、Redis（缓存）、本地文件系统",
        "",
        "C.4 安全合规",
        "    认证方式：JWT Token",
        "    审批机制：双层 HITL，超时默认拒绝",
        "    审计追溯：TrajectoryStore 全链路轨迹记录",
        "    安全隔离：Docker 容器 + 上下文隔离双重防护",
    ]
    lines.extend(extra)

    # ── Expanded documentation sections ──
    sections = [
        ("",),
        ("=" * 60, "第一章  软件概述", "=" * 60, "",
         "1.1 基本信息",
         "    软件全称：OpenHarness BugFix 多智能体协作自动化代码修复平台",
         "    软件简称：OpenHarness BugFix Agent",
         "    软件版本：V3.0",
         "    开发语言：Python / TypeScript / YAML",
         "    软件类型：人工智能应用软件",
         "",
         "1.2 软件定位",
         "    本软件是一个基于大语言模型的多智能体协作自动化代码修复平台。",
         "    将代码修复拆解为审查、分析、修复、验证四个环节，",
         "    每个环节交由独立的 AI Agent 负责，Agent 之间以流水线方式协作。",
         "    采用 Agent = Model + Harness 设计理念，",
         "    将大语言模型的推理能力与工程骨架系统深度整合。",
         "",
         "1.3 适用场景",
         "    - 软件开发团队的代码审查自动化",
         "    - CI/CD 流水线中自动 Bug 检测与修复",
         "    - 遗留代码库的安全漏洞排查",
         "    - 编程教学中的代码质量评估",
         "    - 企业内部的代码规范检查与自动化整改",),
        ("",),
        ("=" * 60, "第二章  系统架构", "=" * 60, "",
         "2.1 整体分层架构",
         "    第一层：接入层 — FastAPI Web 服务器，提供 REST API 与 React Web 前端。",
         "    第二层：编排层 — 动态路由与 Agent 调度，负责任务分解、执行与结果汇总。",
         "    第三层：Agent 运行时 — SubAgent 独立上下文执行，内置 ReAct 循环推理。",
         "    第四层：基础设施 — 向量数据库 ChromaDB、缓存 Redis、虚拟文件系统、安全沙箱。",
         "",
         "2.2 核心公式：Agent = Model + Harness",
         "    Model（模型层）：大语言模型提供推理、分析和生成能力。",
         "    Harness（工程骨架）：15+ 组件为模型提供记忆、工具、安全、协作能力。",
         "    同一个基础模型加 Harness 之后，从 API 脚本升级为完整的 Agent 系统。",
         "",
         "2.3 四大核心模块概述",
         "    (1) 动态 Agent 路由：关键词匹配 + LLM 分类双层决策，避免不必要的 LLM 调用。",
         "    (2) 动态委派架构：YAML 驱动 + 注册中心 + SubAgent 独立上下文与 ReAct 循环。",
         "    (3) 双层上下文管理：压缩层（Token 计数+滑动窗口+摘要卸载）+ 隔离层（Fork-Merge）。",
         "    (4) Skills 自我进化：增量同步 + 渐进式披露 + 自主扩展 + ChromaDB/Redis 跨会话持久化。",
         "",
         "2.4 15+ 工程组件列表",
         "    [基础设施层]",
         "    1. CompositeBackend — 虚拟文件系统，统一管理文件/记忆/Skill 读写路径。",
         "    2. ContextIsolation — 上下文隔离，Fork-Execute-Merge 三段式生命周期。",
         "    3. SecuritySandbox — Docker 安全沙箱，网络隔离与资源限制。",
         "    4. SkillLoader — Skills 增量同步，自动向量化入库。",
         "    5. SkillSyncMiddleware — Skills 热加载与跨会话同步。",
         "    [Agent 运行时]",
         "    6. AgentRegistry — Agent 注册中心，YAML 驱动自动加载。",
         "    7. SubAgent — 独立上下文运行时，ReAct 循环 + 结构化输出。",
         "    8. CommunicationBus — Agent 间通信总线。",
         "    9. HierarchicalMemory — 分层记忆，短期+长期记忆管理。",
         "    [编排层]",
         "    10. TaskTool — 动态委派工具，主 Agent 创建子 Agent。",
         "    11. HITLManager — 双层人机协同，请求补充 + 操作审批。",
         "    12. TaskPersistence — 任务持久化，崩溃恢复。",
         "    13. ContextCompressor — 上下文压缩，tiktoken 计数+摘要卸载。",
         "    14. SkillsManager — Skills 全生命周期管理。",
         "    15. SkillRouter — Skills 语义匹配与动态分配。",
         "    16. TrajectoryStore — 全链路轨迹追踪与审计。",
         "    17. MCP Server — JSON-RPC 2.0 标准化工具接口。",),
        ("",),
        ("=" * 60, "第三章  核心功能详解", "=" * 60, "",
         "3.1 动态 Agent 路由",
         "    传统多 Agent 方案采用固定串行管道——无论任务简单还是复杂，",
         "    所有 Agent 全部跑一遍，造成大量 LLM 调用浪费。",
         "    本软件设计了双层路由策略：",
         "    第一层：关键词匹配。用户描述中的关键词（如空指针、SQL 注入）",
         "    直接匹配到对应的 Agent 组合，零 LLM 调用、零延迟。",
         "    第二层：LLM 分类。描述模糊未命中关键词时，回退到 LLM 做一次分类。",
         "    综合节省约 43.6% 的 LLM 调用。",
         "    依赖补全逻辑自动确保 Agent 序列完整——修复必须验证，分析必须审查先行。",
         "",
         "3.2 YAML 驱动 Agent 架构",
         "    旧架构将 Agent 硬编码为 Python 类，新增 Agent 需要改多处代码。",
         "    重构后每个 Agent 由 YAML 配置文件定义：name、system_prompt、",
         "    tools、skills、output_schema 五个核心字段。",
         "    AgentRegistry 启动时自动扫描 config/agents/*.yaml 加载。",
         "    新增 Agent 仅需添加一份 YAML 文件，零代码改动。",
         "",
         "3.3 SubAgent 运行时与 ReAct 循环",
         "    主 Agent 通过动态委派创建 SubAgent 实例，传入任务 prompt 和上下文。",
         "    SubAgent 在独立上下文中执行 ReAct 循环：",
         "    Think 阶段：LLM 分析当前状态，输出 JSON 决策下一步动作。",
         "    Act 阶段：程序根据决策执行工具调用（代码搜索、Skill 加载）。",
         "    Observe 阶段：执行结果回传 LLM，进入下一轮推理。",
         "    最多 3 轮迭代后汇总为结构化 JSON 报告，SubAgent 销毁。",
         "",
         "3.4 代码自动审查与 Bug 识别",
         "    审查 Agent 对源代码进行多维度静态分析，覆盖六大检查维度：",
         "    - 空指针风险：未检查的 Optional、可能为 null 的返回值。",
         "    - 异常处理：捕获过于宽泛、异常被吞没、资源未释放。",
         "    - 线程安全：共享可变状态、不正确的同步机制。",
         "    - 边界条件：数组越界、数值溢出、除零。",
         "    - 逻辑错误：条件判断错误、循环终止条件错误。",
         "    - 性能问题：不必要的对象创建、算法复杂度过高。",
         "    输出结构化 JSON 报告，含严重级别、行号、问题描述、修复建议。",
         "",
         "3.5 Bug 根因追溯与影响分析",
         "    分析 Agent 对审查发现的问题进行深入分析：",
         "    第一步：判定真伪阳性，过滤误报。",
         "    第二步：按类型分类（空指针、线程安全、逻辑错误等）。",
         "    第三步：从表面症状追溯到设计层面的根本原因。",
         "    第四步：评估对上下游代码路径和数据一致性的影响范围。",
         "    第五步：提出 1-3 个修复方案并进行优劣比较。",
         "",
         "3.6 自动补丁生成",
         "    修复 Agent 根据分析结果生成 Unified diff 格式的精确补丁。",
         "    遵守四项原则：最小化修改、风格一致性、防御性编程、向后兼容。",
         "    每条补丁附带变更说明，解释每个修改的原因和预期效果。",
         "",
         "3.7 修复验证与质量闭环",
         "    验证 Agent 多维度验证修复后的代码：",
         "    - 编译检查：代码能否正常编译。",
         "    - 逻辑一致性：修复是否保持了原有业务逻辑。",
         "    - 副作用检查：是否引入新的 Bug。",
         "    - 回归风险评估。",
         "    验证不通过自动打回重新生成补丁，循环迭代直至达标。",
         "",
         "3.8 Skills 知识库自我进化",
         "    四阶段机制实现知识的持续积累与高效利用：",
         "    阶段一（增量同步）：新增 Skill 自动切块、向量化、存入 ChromaDB。",
         "    阶段二（渐进式披露）：语义匹配后仅注入 800 字符摘要，",
         "        完整内容由 Agent 按需通过工具加载，Token 从约 5000 降至约 500。",
         "    阶段三（自主扩展）：Agent 发现未知问题时自动创建或更新 Skill。",
         "    阶段四（跨会话持久化）：ChromaDB 持久化存储 + Redis 热缓存，",
         "        新 Skill 创建后所有 Agent 立即可检索使用。",
         "",
         "3.9 上下文智能管理",
         "    同时解决上下文窗口溢出和 Agent 间信息污染两个问题。",
         "    压缩层：精确 Token 计数 + 滑动窗口 + LLM 自动摘要压缩卸载。",
         "    隔离层：Fork（派生子边界）→ Execute（隔离执行）→ Merge（结论回传）。",
         "    三态继承规则：公开信息全量继承，敏感信息不可见，中间过程留子边界销毁。",
         "",
         "3.10 人机协同安全机制",
         "    双层 HITL（Human-in-the-Loop）机制：",
         "    第一层：Agent 缺少输入信息时主动中断，向用户发起补充请求。",
         "    第二层：执行文件写入等高风险操作前暂停等待人工审批。",
         "    超时默认拒绝，安全优先。所有审批操作有完整的审计记录。",
         "",
         "3.11 MCP 标准化工具服务",
         "    内置符合 Model Context Protocol 标准的 JSON-RPC 2.0 服务端。",
         "    将代码分析、补丁生成、测试执行、Skill 管理等功能封装为 13 种标准工具。",
         "    任何兼容 MCP 协议的 AI 客户端均可通过统一接口调用。",
         "",
         "3.12 Web 可视化操作界面",
         "    基于 React 框架的 Web 前端提供以下功能：",
         "    - 代码在线提交（支持多语言代码片段输入）",
         "    - Agent 执行进度实时查看（每个 Agent 的 Think-Act-Observe 步骤）",
         "    - 修复前后代码差异对比",
         "    - 历史任务列表与详细执行报告",
         "    - Skill 知识库浏览与管理",),
        ("",),
        ("=" * 60, "第四章  数据处理流程", "=" * 60, "",
         "4.1 整体数据流",
         "    用户提交代码和任务描述 → 路由规划（关键词匹配/LLM 分类）→",
         "    Skill 语义匹配（ChromaDB 检索）→ SubAgent ReAct 循环执行 →",
         "    结果传递（Agent 间上下文接力）→ 汇总持久化 → 返回响应。",
         "",
         "4.2 数据安全设计",
         "    上下文隔离：每个 SubAgent 在独立边界运行，敏感字段不可见。",
         "    安全沙箱：高风险代码执行通过 Docker 容器隔离，执行完销毁容器。",
         "    审批机制：写文件、执行命令等操作前需人工审批。",
         "    轨迹审计：所有 Think-Act-Observe 步骤完整记录，可回溯。",),
        ("",),
        ("=" * 60, "第五章  技术特点总结", "=" * 60, "",
         "5.1 架构创新",
         "    基于 Agent = Model + Harness 架构理念，",
         "    将大语言模型推理能力与 15+ 工程组件深度集成。",
         "    YAML 声明式配置驱动 Agent 类型，实现零代码灵活扩展。",
         "",
         "5.2 性能优化",
         "    双层路由策略将关键词匹配与 LLM 分类相结合，",
         "    平均减少约 43.6% 的大模型 API 调用量。",
         "    渐进式技能披露机制仅注入知识摘要而非全文，",
         "    Prompt Token 消耗降低约 90%。",
         "",
         "5.3 知识管理",
         "    Skills 四阶段自我进化机制，使系统知识随使用持续丰富。",
         "    ChromaDB 持久化 + Redis 热缓存，高可用与低延迟兼顾。",
         "",
         "5.4 安全可控",
         "    双层 HITL 人机协同机制，关键操作人工审批。",
         "    上下文隔离 + Docker 沙箱双重安全防护。",
         "    全链路轨迹记录，满足合规审计要求。",
         "",
         "5.5 标准化与开放性",
         "    内置 MCP 标准 JSON-RPC 服务端，与外部 AI 生态无缝对接。",
         "    FastAPI + React 前后端分离架构，易于二次开发和集成。",),
        ("",),
        ("=" * 60, "第六章  运行环境", "=" * 60, "",
         "6.1 硬件要求",
         "    最低配置：CPU 双核以上，内存 8GB 以上，硬盘剩余空间 50GB 以上。",
         "    推荐配置：CPU 四核以上，内存 16GB 以上，NVIDIA GPU（8GB 显存以上）。",
         "",
         "6.2 操作系统",
         "    支持 Linux（Ubuntu 20.04 及以上）、Windows 10 及以上、macOS 12 及以上。",
         "    推荐使用 Docker Compose 一键部署全部服务组件。",
         "",
         "6.3 依赖软件",
         "    运行时依赖：Python 3.10、Redis、ChromaDB、Docker、Node.js。",
         "    开发依赖：VS Code、Git、Docker Desktop。",),
        ("",),
        ("=" * 60, "第七章  API 接口说明", "=" * 60, "",
         "7.1 接口概览",
         "    软件通过 FastAPI 提供 RESTful API 接口，所有接口返回 JSON 格式数据。",
         "    基础路径：http://host:port/api",
         "    认证方式：JWT Token（Bearer 认证）",
         "",
         "7.2 代码修复接口",
         "    POST /api/bugfix — 提交代码修复任务",
         "    请求参数：code（源代码）、language（编程语言）、description（任务描述）",
         "    返回：修复报告、补丁、修复后代码、验证结果、各 Agent 执行详情",
         "",
         "    POST /api/bugfix/analyze — 仅代码分析（不执行修复）",
         "    请求参数：code、language",
         "    返回：Bug 列表、严重级别、修复建议",
         "",
         "    POST /api/bugfix/fix — 根据 Bug 分析结果生成修复补丁",
         "    请求参数：code、bug_list（Bug 列表）",
         "    返回：Unified diff 格式补丁、修复后完整代码",
         "",
         "    POST /api/bugfix/validate — 验证修复结果",
         "    请求参数：original_code、fixed_code、test_cases",
         "    返回：验证通过与否、失败原因、副作用分析",
         "",
         "7.3 Skill 管理接口",
         "    GET /api/skills — 列出所有可用 Skill（名称、描述、版本）",
         "    GET /api/skills/{name} — 获取指定 Skill 的完整内容",
         "    POST /api/skills — 创建新 Skill",
         "    PUT /api/skills/{name} — 更新已有 Skill",
         "    DELETE /api/skills/{name} — 删除指定 Skill",
         "    POST /api/skills/search — 语义搜索 Skill（输入描述，返回匹配列表）",
         "",
         "7.4 会话管理接口",
         "    POST /api/sessions — 创建新会话",
         "    GET /api/sessions/{id} — 获取会话状态",
         "    GET /api/sessions/{id}/history — 获取会话执行历史",
         "    DELETE /api/sessions/{id} — 删除会话及关联数据",
         "",
         "7.5 系统接口",
         "    GET /api/health — 健康检查，返回各组件状态",
         "    GET /api/agents — 列出所有可用 Agent 类型及能力描述",
         "    GET /api/stats — 系统运行统计（总任务数、成功率、平均耗时）",),
        ("",),
        ("=" * 60, "第八章  安装部署指南", "=" * 60, "",
         "8.1 环境准备",
         "    步骤一：安装 Python 3.10 或更高版本，确保 pip 可用。",
         "    步骤二：安装 Docker Desktop，启用 WSL2 后端（Windows 用户）。",
         "    步骤三：安装 Git，用于克隆项目代码。",
         "    步骤四：安装 Node.js 18 或更高版本（如需要前端界面）。",
         "",
         "8.2 获取源代码",
         "    执行命令：git clone https://github.com/shilv520/openharness-bugfix-agent.git",
         "    进入目录：cd openharness-bugfix-agent",
         "",
         "8.3 安装依赖",
         "    后端依赖：pip install -r requirements.txt",
         "    前端依赖：cd frontend && npm install",
         "    MCP 服务：pip install -e .",
         "",
         "8.4 配置环境变量",
         "    复制示例配置：cp .env.example .env",
         "    编辑 .env 文件，填入必要配置项：",
         "    - DEEPSEEK_API_KEY：大模型 API 密钥",
         "    - DEEPSEEK_BASE_URL：大模型 API 地址",
         "    - REDIS_URL：Redis 连接地址",
         "    - CHROMA_PERSIST_DIR：ChromaDB 持久化目录",
         "    - JWT_SECRET_KEY：JWT 签名密钥",
         "    - ADMIN_PASSWORD：管理员初始密码",
         "",
         "8.5 启动服务",
         "    方式一（Docker Compose，推荐）：docker-compose up -d",
         "    方式二（手动启动各组件）：",
         "      终端1：redis-server（启动 Redis）",
         "      终端2：uvicorn server:app --host 0.0.0.0 --port 8000（启动后端）",
         "      终端3：cd frontend && npm run dev（启动前端开发服务器）",
         "    访问地址：http://localhost:8000（API），http://localhost:5173（前端）",
         "",
         "8.6 验证部署",
         "    健康检查：curl http://localhost:8000/api/health",
         "    预期返回：{status: healthy, components: {redis: up, chromadb: up, ...}}",
         "    提交测试任务验证完整链路可用。",),
        ("",),
        ("=" * 60, "第九章  Agent 配置说明", "=" * 60, "",
         "9.1 Agent YAML 配置文件结构",
         "    每个 Agent 由一份 YAML 文件定义，存放于 config/agents/ 目录。",
         "    核心字段说明：",
         "    - name：Agent 唯一标识名称（如 code-reviewer）",
         "    - description：Agent 功能的一句话描述",
         "    - version：配置文件版本号",
         "    - tags：标签列表，用于快速筛选和匹配",
         "    - system_prompt：Agent 的系统提示词，定义角色、任务和分析步骤",
         "    - capabilities：Agent 具备的能力列表",
         "    - tools：Agent 可调用的工具列表（如 read_file、grep_search）",
         "    - skills：Agent 关联的领域技能列表（如 code-review、bug-analysis）",
         "    - output_schema：Agent 输出数据的 JSON Schema 结构定义",
         "",
         "9.2 新增 Agent 示例",
         "    假设需要新增一个安全审计 Agent，只需创建 security-auditor.yaml：",
         "    name: security-auditor",
         "    description: 代码安全审计专家",
         "    system_prompt: 你是一位代码安全审计专家...",
         "    capabilities: [安全漏洞检测, 合规检查, 风险评级]",
         "    tools: [read_file, grep_search, glob_search]",
         "    skills: [security-audit, owasp-top10]",
         "    output_schema: { vulnerabilities: array, risk_level: string, ... }",
         "    保存文件后重启服务即可使用，无需修改任何 Python 代码。",
         "",
         "9.3 Agent 注册中心",
         "    AgentRegistry 在启动时自动扫描 config/agents/ 目录。",
         "    加载所有 YAML 文件，解析为 AgentDefinition 对象并建立内存索引。",
         "    支持运行时热加载（通过 API 触发重新扫描）。",
         "    内置 fallback 定义，YAML 文件缺失时自动使用默认配置。",),
        ("",),
        ("=" * 60, "第十章  Skill 知识库管理", "=" * 60, "",
         "10.1 Skill 概念",
         "    Skill 是一种可复用的领域知识包，封装了特定场景的处理策略和最佳实践。",
         "    与 Agent 的区别：Agent 是执行角色，Skill 是知识资产。",
         "    与 Tool 的区别：Tool 执行操作，Skill 指导如何操作。",
         "",
         "10.2 Skill 文件格式",
         "    每个 Skill 为一个 Markdown 文件，包含 YAML frontmatter 和正文。",
         "    frontmatter 字段：name、description、tags、version、scope（global/project）。",
         "    正文为结构化的知识内容（检测步骤、修复建议、参考案例）。",
         "",
         "10.3 Skill 生命周期",
         "    创建：手动编写或 Agent 自动生成 SKILL.md 文件。",
         "    入库：系统自动解析 frontmatter、文本切块、向量嵌入、存入 ChromaDB。",
         "    检索：根据任务描述语义搜索，返回匹配度最高的 Skill。",
         "    使用：Agent 启动时注入 800 字符摘要，按需加载完整内容。",
         "    更新：Agent 发现知识缺口时自动创建或扩展现有 Skill。",
         "    淘汰：长时间未使用的 Skill 可手动归档或删除。",
         "",
         "10.4 渐进式披露机制",
         "    全量注入 4 个 Skill 约消耗 5,000 Token。",
         "    渐进式披露仅注入约 500 Token 摘要，节省 90%。",
         "    800 字符阈值经过实验验证——太短 Agent 频繁调用 load_skill，",
         "    太长节约效果不明显，800 字符为最优平衡点。",),
        ("",),
        ("=" * 60, "第十一章  安全设计", "=" * 60, "",
         "11.1 安全设计原则",
         "    最小权限：每个 Agent 仅访问完成当前任务所需的最小数据集。",
         "    纵深防御：上下文隔离 + Docker 沙箱 + 人工审批三层防护。",
         "    审计完备：所有关键操作和审批决策有完整的时间戳和操作记录。",
         "    默认拒绝：审批超时或无法判定时，默认拒绝执行，安全优先。",
         "",
         "11.2 上下文隔离机制",
         "    Fork：从父边界派生子边界，过滤敏感字段（API Key、用户凭证等）。",
         "    三态继承：公开信息全量继承，敏感信息不可见，中间过程留子边界。",
         "    Merge：仅将结构化结论合并回父边界，私有上下文随子边界销毁。",
         "",
         "11.3 安全沙箱",
         "    Agent 执行高风险代码时，通过 Docker 容器隔离运行。",
         "    容器配置：网络隔离（--network=none），只读挂载项目目录。",
         "    CPU 与内存限制防止资源耗尽。Docker 不可用时自动降级为本地执行。",
         "",
         "11.4 人机协同审批",
         "    审批触发条件：文件写入、Shell 命令执行、外部 API 调用。",
         "    审批流程：Agent 发起审批请求 → HITLManager 通知用户 → 等待决策。",
         "    超时策略：默认超时时间 5 分钟，超时自动拒绝。",
         "    审计记录：审批人、时间、决策、操作内容完整存档。",),
        ("",),
        ("=" * 60, "第十二章  常见问题与故障排查", "=" * 60, "",
         "12.1 服务无法启动",
         "    检查 Redis 是否运行：redis-cli ping 应返回 PONG。",
         "    检查 ChromaDB 持久化目录是否有写入权限。",
         "    检查环境变量 .env 文件是否正确配置。",
         "    查看日志：docker-compose logs -f 或 uvicorn 控制台输出。",
         "",
         "12.2 LLM 调用失败",
         "    检查 API Key 是否有效且余额充足。",
         "    检查 API 地址是否可达：curl $DEEPSEEK_BASE_URL/models。",
         "    检查网络连接，确认防火墙未拦截出站 HTTPS 请求。",
         "",
         "12.3 Agent 执行超时或死循环",
         "    SubAgent 内置 max_iterations=3 的硬限制，防止 ReAct 循环无限执行。",
         "    如仍超时，检查单个 LLM 调用的超时设置（默认 60 秒）。",
         "    可通过日志查看 Agent 卡在哪一步 Think/Act/Observe。",
         "",
         "12.4 上下文溢出",
         "    检查 ContextCompressor 的压缩阈值设置（默认 6000 tokens）。",
         "    降低 max_model_len 或增加 reserved_output_tokens。",
         "    确认 ChromaDB 中历史摘要正常存储和检索。",
         "",
         "12.5 内存占用过高",
         "    确认 SubAgent 执行完成后正常销毁（检查日志中 cleanup 记录）。",
         "    减少并行 SubAgent 数量。",
         "    定期重启服务释放碎片内存。",),
        ("",),
        ("=" * 60, "第十三章  术语表", "=" * 60, "",
         "Agent：智能体，具备独立推理和行动能力的 AI 单元。",
         "ReAct：Reasoning + Acting，推理与行动交替的 Agent 执行模式。",
         "SubAgent：子 Agent，由主 Agent 动态创建、独立上下文执行、执行完销毁。",
         "Harness：工程骨架，为 LLM 提供记忆、工具、安全等能力的组件集合。",
         "Skill：可复用知识包，封装特定场景的检测步骤、修复策略和最佳实践。",
         "YAML：一种人类可读的数据序列化语言，本软件用于 Agent 配置定义。",
         "HITL：Human-in-the-Loop，人机协同，关键决策保留人工干预。",
         "MCP：Model Context Protocol，大模型工具调用的标准化通信协议。",
         "ChromaDB：开源向量数据库，用于 Skill 语义检索和长期记忆存储。",
         "Redis：开源内存数据库，用于会话缓存和 Skill 热数据加速。",
         "Docker：容器化平台，用于服务部署和安全沙箱隔离。",
         "Token：大语言模型处理文本的最小语义单元，约等于 0.75 个英文单词。",
         "REST API：基于 HTTP 协议的表述性状态转移接口规范。",
         "JSON-RPC：基于 JSON 编码的远程过程调用协议。",
         "Diff：代码差异格式，Unified diff 为标准的补丁表示形式。",),
    ]

    for section in sections:
        for line in section:
            lines.append(line)

    return lines


def main():
    out_dir = os.path.join(ROOT, "软著材料")
    os.makedirs(out_dir, exist_ok=True)

    # ═══ Source Code ═══
    files = collect_source_files()
    all_lines = read_all_lines(files)
    total_lines = len(all_lines)
    total_pages = (total_lines + LINES_PER_PAGE - 1) // LINES_PER_PAGE
    print(f"[源程序] {len(files)} files, {total_lines} lines, {total_pages} pages")

    first_30 = format_pages(all_lines, 0, 30, total_pages)
    with open(os.path.join(out_dir, "源程序_前30页.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(first_30))
    print(f"  -> 源程序_前30页.txt ({len(first_30)} lines)")

    last_start = max(0, total_pages - 30)
    last_30 = format_pages(all_lines, last_start, 30, total_pages)
    with open(os.path.join(out_dir, "源程序_后30页.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(last_30))
    print(f"  -> 源程序_后30页.txt ({len(last_30)} lines)")

    # ═══ Documentation ═══
    doc_lines = build_documentation()
    doc_total = len(doc_lines)
    doc_pages = max(1, (doc_total + LINES_PER_PAGE - 1) // LINES_PER_PAGE)
    print(f"[文档] {doc_total} lines, {doc_pages} pages")

    doc_first = format_pages(doc_lines, 0, min(30, doc_pages), doc_pages)
    with open(os.path.join(out_dir, "文档_前30页.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(doc_first))
    print(f"  -> 文档_前30页.txt ({min(30, doc_pages)} pages)")

    doc_last_start = max(0, doc_pages - 30)
    doc_last = format_pages(doc_lines, doc_last_start, min(30, doc_pages), doc_pages)
    with open(os.path.join(out_dir, "文档_后30页.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(doc_last))
    print(f"  -> 文档_后30页.txt ({min(30, doc_pages)} pages)")

    print(f"\nAll files generated in: {out_dir}")
    print("Done!")


if __name__ == "__main__":
    main()
