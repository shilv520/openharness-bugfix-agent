"""Generate 软著 PDF V3 — use python-docx for layout, then LibreOffice CLI for PDF conversion"""
import os, subprocess, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "软著材料")
SOFTWARE_NAME = "OpenHarness BugFix Agent"
VERSION = "V3.0"

from docx import Document
from docx.shared import Pt, Cm
from docx.oxml.ns import qn

FONT_SIZE = Pt(9)
FONT_EN = "Times New Roman"
FONT_CN = "DengXian"  # 等线 — 软著规范要求


def set_page(doc, top=1.5, bottom=1.5, left=1.5, right=1.5):
    for s in doc.sections:
        s.top_margin = Cm(top)
        s.bottom_margin = Cm(bottom)
        s.left_margin = Cm(left)
        s.right_margin = Cm(right)


def add_run(para, text, font_size=FONT_SIZE):
    run = para.add_run(text)
    run.font.size = font_size
    run.font.name = FONT_CN
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    run._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
    return run


def add_header(doc, page_no, total_pages):
    text = f"{SOFTWARE_NAME}  {VERSION}                                    第 {page_no} 页 / 共 {total_pages} 页"
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    add_run(p, text, Pt(7))
    p2 = doc.add_paragraph()
    p2.paragraph_format.space_before = Pt(0)
    p2.paragraph_format.space_after = Pt(3)
    p2.paragraph_format.line_spacing = 1.0
    add_run(p2, "─" * 95, Pt(6))


def add_code_line(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    display = text[:140] if len(text) > 140 else (text if text else " ")
    add_run(p, display)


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


def read_all_source_lines(files):
    lines = []
    for fpath in files:
        rel = os.path.relpath(fpath, ROOT).replace("\\", "/")
        lines.append(f"# ====== {rel} ======")
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    s = line.rstrip("\n").rstrip("\r").replace("\t", "    ")
                    lines.append(s)
        except Exception:
            pass
    return lines


def find_function_boundary(lines, start):
    for i in range(start, min(start + 30, len(lines))):
        s = lines[i].strip() if i < len(lines) else ""
        if s.startswith("def ") or s.startswith("class ") or s.startswith("# ======"):
            return i
    return start


def generate_source_docx():
    files = collect_source_files()
    all_lines = read_all_source_lines(files)

    LINES_PER_PAGE = 60
    TOTAL_PAGES = 60
    needed = LINES_PER_PAGE * TOTAL_PAGES

    if needed > len(all_lines):
        TOTAL_PAGES = (len(all_lines) + LINES_PER_PAGE - 1) // LINES_PER_PAGE
        needed = LINES_PER_PAGE * TOTAL_PAGES

    # Last page at function boundary
    boundary = find_function_boundary(all_lines, needed - 20)
    if boundary > 0:
        needed = boundary
        TOTAL_PAGES = (needed + LINES_PER_PAGE - 1) // LINES_PER_PAGE

    doc = Document()
    # Use narrow margins for source code
    for s in doc.sections:
        s.top_margin = Cm(1.2)
        s.bottom_margin = Cm(1.2)
        s.left_margin = Cm(1.2)
        s.right_margin = Cm(1.2)

    for page in range(TOTAL_PAGES):
        if page > 0:
            doc.add_page_break()

        start = page * LINES_PER_PAGE
        end = min(start + LINES_PER_PAGE, needed)

        add_header(doc, page + 1, TOTAL_PAGES)
        for i in range(start, end):
            add_code_line(doc, all_lines[i] if i < len(all_lines) else " ")

    path = os.path.join(OUT_DIR, "源代码_60页_v2.docx")
    doc.save(path)
    print(f"[源代码] {TOTAL_PAGES} 页 -> 源代码_60页_v2.docx")
    return path


def create_design_doc():
    """Create and return a fresh design document."""
    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.0)
        s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.5)
        s.right_margin = Cm(2.0)
    return doc


def generate_design_docx():
    doc = create_design_doc()

    def p(text="", size=FONT_SIZE, bold=False, center=False, space_after=Pt(2)):
        para = doc.add_paragraph()
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.space_after = space_after
        para.paragraph_format.line_spacing = 1.3
        if center:
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if text:
            r = para.add_run(text)
            r.font.size = size
            r.font.bold = bold
            r.font.name = FONT_CN
            r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
            r._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
            r._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
        return para

    def heading(text, size=Pt(14)):
        p(text, size=size, bold=True, space_after=Pt(8))

    def subheading(text, size=Pt(10)):
        p(text, size=size, bold=True, space_after=Pt(4))

    def body(text):
        p(text, size=FONT_SIZE, space_after=Pt(2))

    # ── Cover ──
    p("", Pt(10), space_after=Pt(60))
    p("OpenHarness BugFix Agent V3.0", Pt(18), bold=True, center=True)
    p("", Pt(10), space_after=Pt(20))
    p("系统设计文档", Pt(16), bold=True, center=True)
    p("", Pt(10), space_after=Pt(10))
    p("多智能体协作自动化代码修复平台", Pt(12), center=True)
    p("", Pt(10), space_after=Pt(40))
    p("2026 年 8 月", Pt(10), center=True)
    doc.add_page_break()

    # ── TOC ──
    heading("目  录")
    for line in [
        "第一章  软件概述",
        "    1.1 基本信息",
        "    1.2 软件定位与适用场景",
        "第二章  系统架构设计",
        "    2.1 整体分层架构",
        "    2.2 核心设计理念：Agent = Model + Harness",
        "    2.3 四大核心模块",
        "    2.4 15+ 工程组件",
        "第三章  核心功能设计",
        "    3.1 动态 Agent 路由",
        "    3.2 YAML 驱动 Agent 架构",
        "    3.3 SubAgent 运行时与 ReAct 循环",
        "    3.4 代码审查、分析、修复、验证流水线",
        "    3.5 Skills 知识库自我进化",
        "    3.6 上下文智能管理",
        "    3.7 人机协同安全机制",
        "    3.8 MCP 标准化工具服务",
        "第四章  数据处理流程",
        "第五章  接口设计",
        "第六章  安全设计",
        "第七章  技术指标",
        "附录    源代码规模与目录结构",
    ]:
        body(line)
    doc.add_page_break()

    # ── Content ──
    sections = [
        ("第一章  软件概述", [
            ("1.1 基本信息", [
                "软件全称：OpenHarness BugFix 多智能体协作自动化代码修复平台",
                "软件简称：OpenHarness BugFix Agent",
                "软件版本：V3.0",
                "开发语言：Python（后端核心）、TypeScript（前端界面）、YAML（Agent 配置）",
                "软件类型：人工智能应用软件",
            ]),
            ("1.2 软件定位与适用场景", [
                "本软件是一个基于大语言模型的多智能体协作自动化代码修复平台。",
                "核心思路是将代码修复拆解为审查、分析、修复、验证四个环节，",
                "每个环节交由独立的 AI Agent 负责，Agent 之间以流水线方式协作。",
                "采用 Agent = Model + Harness 设计理念，",
                "将大语言模型的推理能力与工程骨架系统深度整合。",
                "",
                "适用场景：软件开发团队的代码审查自动化、",
                "CI/CD 流水线中的自动 Bug 检测与修复、",
                "遗留代码库的安全漏洞排查、",
                "企业内部的代码规范检查与自动化整改。",
            ]),
        ]),
        ("第二章  系统架构设计", [
            ("2.1 整体分层架构", [
                "系统采用四层架构设计：",
                "第一层（接入层）：FastAPI Web 服务器 + React Web 前端，",
                "提供 REST API 与人机交互界面。",
                "第二层（编排层）：动态路由 + Agent 调度 + 结果汇总，",
                "负责任务分解与流程控制。",
                "第三层（Agent 运行时）：SubAgent 独立上下文 + ReAct 循环推理 + 工具调用执行。",
                "第四层（基础设施层）：ChromaDB 向量库、Redis 缓存、",
                "Docker 沙箱、虚拟文件系统。",
            ]),
            ("2.2 核心设计理念", [
                "Agent = Model + Harness",
                "Model（模型层）：大语言模型提供推理、分析和生成能力。",
                "Harness（工程骨架）：15+ 组件为模型提供记忆、工具、安全、协作能力。",
                "同一个基础模型加上 Harness 之后，",
                "从简单的 API 调用脚本升级为完整的 Agent 系统。",
            ]),
            ("2.3 四大核心模块", [
                "(1) 动态 Agent 路由：关键词匹配 + LLM 分类双层决策，",
                "    平均节省约 43.6% 大模型调用。",
                "(2) 动态委派架构：YAML 驱动 + 注册中心 + SubAgent 独立上下文与 ReAct 循环。",
                "(3) 双层上下文管理：压缩层（Token 计数+滑动窗口+摘要卸载）",
                "    + 隔离层（Fork-Execute-Merge 三段式生命周期）。",
                "(4) Skills 自我进化：增量同步 + 渐进式披露 + 自主扩展 + 跨会话持久化。",
            ]),
            ("2.4 15+ 工程组件", [
                "[基础设施层]",
                "1. CompositeBackend — 虚拟文件系统，统一管理文件/记忆/Skill 读写。",
                "2. ContextIsolation — 上下文隔离，Fork-Merge-Cleanup 生命周期。",
                "3. SecuritySandbox — Docker 安全沙箱，网络隔离与资源限制。",
                "4. SkillLoader — Skills 增量同步，自动向量化入库。",
                "5. SkillSyncMiddleware — Skills 热加载与跨会话同步。",
                "[Agent 运行时]",
                "6. AgentRegistry — Agent 注册中心，YAML 驱动自动加载。",
                "7. SubAgent — 独立上下文运行时，ReAct 循环 + 结构化输出。",
                "8. CommunicationBus — Agent 间通信总线。",
                "9. HierarchicalMemory — 分层记忆，短期与长期记忆管理。",
                "[编排层]",
                "10. TaskTool — 动态委派工具，主 Agent 创建子 Agent。",
                "11. HITLManager — 双层人机协同（请求补充 + 操作审批）。",
                "12. TaskPersistence — 任务持久化，支持崩溃恢复。",
                "13. ContextCompressor — 上下文压缩（精确 Token 计数 + 摘要卸载）。",
                "14. SkillsManager — Skills 全生命周期管理。",
                "15. SkillRouter — Skills 语义匹配与动态分配。",
                "16. TrajectoryStore — 全链路轨迹追踪与审计。",
                "17. MCP Server — JSON-RPC 2.0 标准化工具服务接口。",
            ]),
        ]),
        ("第三章  核心功能设计", [
            ("3.1 动态 Agent 路由", [
                "传统方案采用固定串行管道，不论任务简单或复杂均全流程运行，",
                "造成大量 LLM 调用浪费。本软件设计双层路由策略：",
                "第一层（关键词匹配）：解析任务描述中的关键词，",
                "直接匹配到对应 Agent 组合，零 LLM 调用、零延迟。",
                "第二层（LLM 分类）：关键词未命中时回退到大模型进行语义分类。",
                "依赖补全逻辑自动确保 Agent 序列完整。",
                "综合 Benchmark 测试节省约 43.6% 的 LLM 调用量。",
            ]),
            ("3.2 YAML 驱动 Agent 架构", [
                "旧架构将 Agent 硬编码为 Python 类，新增 Agent 需修改多文件。",
                "重构后每个 Agent 由独立 YAML 配置文件定义，包含五个核心字段：",
                "name（标识名）、system_prompt（系统提示词）、",
                "tools（可用工具列表）、skills（关联领域技能）、",
                "output_schema（结构化输出规范）。",
                "AgentRegistry 启动时自动扫描 config/agents/ 目录加载所有定义。",
                "新增 Agent 类型仅需添加一份 YAML 文件，无需修改任何 Python 代码。",
            ]),
            ("3.3 SubAgent 运行时与 ReAct 循环", [
                "主 Agent 通过 TaskTool 动态创建 SubAgent 实例。",
                "SubAgent 在独立上下文边界内执行 ReAct（Reasoning + Acting）循环：",
                "Think 阶段：LLM 分析当前状态，输出 JSON 格式决策。",
                "Act 阶段：程序解析 JSON 并执行对应的工具调用。",
                "Observe 阶段：执行结果回传 LLM 进入下一轮推理。",
                "Reflect 阶段：评估上一步结果，必要时修正策略方向。",
                "每 Agent 最多迭代 3 轮后汇总为结构化 JSON 报告，SubAgent 实例销毁。",
            ]),
            ("3.4 代码审查、分析、修复、验证流水线", [
                "审查 Agent：进行六维度静态分析（空指针、异常处理、线程安全、",
                "边界条件、逻辑错误、性能问题），输出含严重级别和行号的 Bug 列表。",
                "分析 Agent：判定 Bug 真伪阳性，追溯根因，评估影响范围，对比修复方案。",
                "修复 Agent：生成 Unified diff 格式精确补丁，",
                "遵循最小化修改、风格一致、防御性编程、向后兼容四项原则。",
                "验证 Agent：检查编译、逻辑一致性、副作用和回归风险，",
                "验证不通过自动打回重生成补丁，循环迭代直至修复质量达标。",
            ]),
            ("3.5 Skills 知识库自我进化", [
                "四阶段机制实现知识持续积累与高效利用：",
                "阶段一（增量同步）：新增 Skill 自动文本切块、向量嵌入、存入 ChromaDB。",
                "阶段二（渐进式披露）：语义匹配后仅注入 800 字符摘要，",
                "完整内容由 Agent 按需通过工具加载。Token 消耗从约 5000 降至约 500。",
                "阶段三（自主扩展）：Agent 发现未知问题时自动创建或更新 Skill。",
                "阶段四（跨会话持久化）：ChromaDB 持久化 + Redis 热缓存，",
                "新 Skill 创建后可被所有 Agent 实时使用。",
            ]),
            ("3.6 上下文智能管理", [
                "同时解决上下文窗口溢出和 Agent 间信息污染两个问题。",
                "压缩层：使用精确 Token 计数器，超限时自动触发大模型摘要压缩，",
                "历史消息转存至 ChromaDB 长期记忆，需要时可检索回调。",
                "隔离层：采用 Fork-Execute-Merge 三段式生命周期，",
                "子 Agent 在独立边界内运行，仅回传结构化结论，私有上下文随边界销毁。",
                "三态继承规则：公开信息全量继承，敏感信息不可见，中间过程留子边界。",
            ]),
            ("3.7 人机协同安全机制", [
                "双层 HITL（Human-in-the-Loop）机制：",
                "第一层：Agent 缺少输入信息时主动中断，向用户发起补充请求。",
                "第二层：执行文件写入、命令执行等高风险操作前等待人工审批。",
                "超时默认拒绝，安全优先。所有审批决策有完整审计记录。",
            ]),
            ("3.8 MCP 标准化工具服务", [
                "内置符合 Model Context Protocol 标准的 JSON-RPC 2.0 服务端。",
                "将代码分析、补丁生成、测试执行、Skill 管理等核心能力",
                "封装为 13 种标准化工具接口。",
                "外部 AI 客户端可通过统一协议发现并调用。",
            ]),
        ]),
        ("第四章  数据处理流程", [
            ("4.1 整体数据流", [
                "用户提交代码和任务描述 → 路由规划 → Skill 语义匹配 →",
                "SubAgent ReAct 循环执行 → Agent 间上下文接力 → 汇总持久化 → 返回响应。",
            ]),
            ("4.2 数据安全", [
                "上下文隔离确保 Agent 间数据不泄露。",
                "Docker 沙箱隔离执行高风险代码，执行完成自动销毁容器。",
                "高风险操作前需人工审批，超时默认拒绝。",
                "所有 Think-Act-Observe 步骤完整记录，可回溯审计。",
            ]),
        ]),
        ("第五章  接口设计", [
            ("5.1 接口概览", [
                "软件通过 FastAPI 提供 RESTful API，所有接口返回 JSON 格式数据。",
                "认证方式：JWT Token（Bearer 认证）。",
            ]),
            ("5.2 主要接口列表", [
                "POST /api/bugfix          — 提交代码修复任务",
                "POST /api/skills/search    — 语义搜索 Skill",
                "GET  /api/skills           — 列出所有 Skill",
                "POST /api/skills           — 创建新 Skill",
                "PUT  /api/skills/{name}    — 更新已有 Skill",
                "GET  /api/agents           — 列出可用 Agent 类型",
                "GET  /api/health           — 系统健康检查",
                "GET  /api/sessions/{id}    — 获取会话状态与历史",
            ]),
        ]),
        ("第六章  安全设计", [
            ("6.1 安全原则", [
                "最小权限：每个 Agent 仅获取完成任务所需的最小数据集。",
                "纵深防御：上下文隔离 + Docker 沙箱 + 人工审批三层防护。",
                "审计完备：所有关键操作有完整时间戳和决策记录。",
                "默认拒绝：审批超时或无法判定时默认拒绝执行。",
            ]),
            ("6.2 隔离与沙箱", [
                "三态继承规则确保敏感信息（API Key、用户凭证）对子 Agent 不可见。",
                "Docker 容器以网络隔离模式运行，只读挂载项目目录，CPU/内存设有限额。",
                "Docker 不可用时自动降级为本地执行。",
            ]),
        ]),
        ("第七章  技术指标", [
            ("7.1 性能指标", [
                "单次简单代码审查平均耗时：3-5 秒",
                "完整四 Agent 修复流程平均耗时：15-30 秒",
                "动态路由 LLM 调用节省率：约 43.6%",
                "渐进式披露 Token 节省率：约 90%（5,000 → 500 tokens）",
            ]),
            ("7.2 兼容性", [
                "支持编程语言：Java、Python",
                "支持大模型：DeepSeek 及 OpenAI 兼容接口",
                "支持协议：MCP（JSON-RPC 2.0）、REST API",
                "操作系统：Linux / Windows / macOS",
                "支持 Docker Compose 一键部署",
            ]),
        ]),
        ("附录  源代码规模与目录结构", [
            ("A.1 代码规模", [
                "后端核心逻辑：Python，75 个模块文件，约 26,000 行",
                "前端交互界面：TypeScript，18 个组件文件，约 1,400 行",
                "Agent 角色配置：YAML，12 个文件，约 600 行",
                "部署脚本与配置：Docker / Shell，25 个文件，约 1,200 行",
                "总计约 30,000 行源代码。",
            ]),
            ("A.2 项目目录结构", [
                "openharness-bugfix-agent/",
                "├── agent/                 # Agent 核心模块",
                "│   ├── backends/          # 虚拟文件系统",
                "│   ├── delegation/        # 动态委派（定义/注册/SubAgent）",
                "│   ├── sandbox/           # 安全沙箱（Docker 隔离）",
                "│   └── skills/            # Skills 系统（加载/管理/路由）",
                "├── config/agents/         # Agent YAML 配置（4 种）",
                "├── graph/                 # LangGraph 编排图",
                "├── mcp_server/            # MCP JSON-RPC 服务端",
                "├── frontend/              # React Web 前端",
                "├── docker/                # Docker 部署配置",
                "├── server.py              # FastAPI 主服务入口",
                "└── requirements.txt       # Python 依赖清单",
            ]),
        ]),
    ]

    # ── Extended sections for 30+ pages ──
    sections += [
        ("第八章  部署与运维", [
            ("8.1 部署方式", [
                "方式一（Docker Compose 一键部署）：",
                "  docker-compose up -d",
                "  自动启动 FastAPI 服务 + Redis + ChromaDB，无需手动配置中间件。",
                "方式二（手动部署）：",
                "  1. 安装 Python 3.10+、Redis、Node.js 18+",
                "  2. pip install -r requirements.txt",
                "  3. 配置 .env 文件（API Key、数据库连接等）",
                "  4. uvicorn server:app --host 0.0.0.0 --port 8000",
                "  5. cd frontend && npm install && npm run dev（前端可选）",
                "方式三（MCP 独立包）：",
                "  pip install openharness-bugfix-mcp",
                "  openharness-bugfix-mcp --stdio",
            ]),
            ("8.2 环境变量配置", [
                "所有可配置项集中在一个 .env 文件中：",
                "  DEEPSEEK_API_KEY     — 大模型 API 密钥（必填）",
                "  DEEPSEEK_BASE_URL    — API 基础地址",
                "  DEEPSEEK_MODEL       — 模型名称（默认 deepseek-chat）",
                "  REDIS_URL            — Redis 连接字符串",
                "  CHROMA_PERSIST_DIR   — ChromaDB 数据持久化目录",
                "  JWT_SECRET_KEY       — JWT 签名密钥",
                "  ADMIN_PASSWORD       — 管理员初始密码",
                "  MAX_ITERATIONS       — ReAct 循环最大迭代次数（默认 3）",
                "  MAX_CONTEXT_TOKENS   — 上下文 Token 上限（默认 6000）",
            ]),
            ("8.3 健康检查与监控", [
                "系统提供 /api/health 端点用于健康检查：",
                "  返回各组件状态（Redis、ChromaDB、Agent Registry、Skill Manager）。",
                "  组件异常时返回 degraded 状态，不影响其他正常组件的服务。",
                "日志系统使用 Python logging，按模块分级输出。",
                "可通过环境变量配置日志级别（DEBUG/INFO/WARNING/ERROR）。",
            ]),
        ]),
        ("第九章  测试与质量保证", [
            ("9.1 测试策略", [
                "单元测试：对 Agent 定义加载、工具注册、上下文隔离等核心模块编写 pytest 用例。",
                "集成测试：完整四 Agent 流水线端到端测试，使用固定输入验证输出一致性。",
                "Benchmark 测试：30 条均衡测试集 + 100 条大规模模拟，对比动态路由与固定管道的调用次数。",
                "真实 LLM 测试：5 条代表性 case 通过 Monkey-Patch 拦截 SubAgent._call_llm，",
                "统计真实 API 调用次数与 Token 消耗。",
            ]),
            ("9.2 Benchmark 设计", [
                "测试集覆盖五类场景：只看不修（7 条）、看+分析（4 条）、修复 Bug（7 条）、",
                "全流程（5 条）、模糊描述（5 条）。另有 100 条大规模模拟按真实场景比例分布：",
                "40% 只需审查、10% 需要分析、35% 需要修复、15% 需要全流程。",
                "指标：LLM 调用次数、Token 消耗量、端到端耗时、Agent 路由准确率。",
                "结果：动态路由平均节省 43.6% LLM 调用，1000 次请求可节省可观的 API 费用。",
            ]),
        ]),
        ("第十章  版本历史", [
            ("10.1 版本演进", [
                "V1.0（2026.02）：初始版本。实现基本四 Agent 串行管道，支持 Java 代码空指针检测。",
                "  采用 LangGraph 编排 Agent 协作流程。",
                "V2.0（2026.03）：重构为 YAML 驱动 Agent 架构。实现 SubAgent 运行时和 ReAct 循环。",
                "  引入双层上下文管理（ContextCompressor + ContextIsolation）。",
                "  添加 Skills 增量同步和渐进式披露机制。",
                "V3.0（2026.05-06）：实现动态 Agent 路由（关键词 + LLM 双层决策）。",
                "  添加完整 HITL 人机协同机制。添加 MCP JSON-RPC 2.0 标准化服务。",
                "  添加 ChromaDB + Redis 双层存储。添加 Docker 安全沙箱。",
                "  添加 Skills 自主扩展能力。添加 TaskPersistence 任务持久化。",
                "  添加 TrajectoryStore 全链路轨迹追踪。添加 React Web 前端。",
                "  支持 Docker Compose 一键部署。",
            ]),
        ]),
        ("第十一章  配置参考", [
            ("11.1 Agent YAML 配置示例", [
                "每个 Agent 的 YAML 配置文件包含以下核心字段：",
                "  name: code-reviewer           # Agent 唯一标识",
                "  description: 代码审查专家...  # 功能描述",
                "  version: \"2.0.0\"              # 配置文件版本",
                "  tags: [review, bugs]          # 标签，用于路由匹配",
                "  system_prompt: |             # 系统提示词（多行）",
                "    你是一位资深代码审查专家...",
                "  capabilities:                # 能力列表",
                "    - 静态代码分析",
                "    - Bug 模式识别",
                "  tools:                       # 可用工具列表",
                "    - read_file",
                "    - grep_search",
                "  skills:                      # 关联领域技能",
                "    - code-review",
                "  output_schema:               # 结构化输出规范",
                "    bug_candidates:",
                "      type: array",
                "    severity:",
                "      type: string",
                "",
                "新增 Agent 仅需创建上述 YAML 文件并放入 config/agents/ 目录。",
            ]),
            ("11.2 Skill 文件格式", [
                "每个 Skill 为 Markdown 文件，包含 YAML frontmatter 和正文：",
                "  ---",
                "  name: null-safety-review",
                "  description: 空指针安全检查指南",
                "  tags: [java, null, safety]",
                "  version: \"1.0\"",
                "  scope: global",
                "  ---",
                "  # 检测步骤",
                "  1. 检查所有引用类型变量的初始化",
                "  2. 验证方法返回值是否为 null",
                "  ...",
            ]),
        ]),
        ("第十二章  术语表", [
            ("12.1 核心术语", [
                "Agent（智能体）：具备独立推理和行动能力的 AI 单元，由 LLM 驱动。",
                "ReAct（推理与行动）：Reasoning + Acting，Agent 在推理和行动之间交替的执行模式。",
                "SubAgent（子 Agent）：由主 Agent 动态创建、独立上下文执行、执行完即销毁的临时 Agent。",
                "Harness（工程骨架）：为 LLM 提供记忆、工具、安全、协作等能力的工程组件集合。",
                "Skill（技能）：可复用的领域知识包，封装特定场景的检测步骤和修复策略。",
                "HITL（人机协同）：Human-in-the-Loop，关键决策保留人工干预的机制。",
                "MCP（模型上下文协议）：Model Context Protocol，大模型工具调用的标准化通信协议。",
                "ChromaDB：开源向量数据库，用于 Skill 语义检索和长期记忆存储。",
                "Redis：开源内存数据库，用于会话缓存和热数据加速。",
                "Docker：容器化平台，用于服务部署和安全沙箱隔离。",
                "Token：大语言模型处理文本的最小语义单元。",
                "ReAct 循环：Agent 执行的 Think-Act-Observe-Reflect 四阶段迭代过程。",
                "渐进式披露：仅注入 Skill 摘要而非全文，按需加载完整内容的策略。",
                "上下文隔离：通过 Fork-Merge-Cleanup 生命周期确保 Agent 间数据不泄露。",
            ]),
        ]),
    ]

    for chap_title, subs in sections:
        heading(chap_title)
        for sub_title, texts in subs:
            subheading(sub_title)
            for t in texts:
                body(t)
            body("")

    path = os.path.join(OUT_DIR, "系统设计文档_v2.docx")
    doc.save(path)
    print(f"[设计文档] -> 系统设计文档_v2.docx")

    # Split at midpoint of total paragraph count, not section count
    # Count paragraphs per section to find the ~50% split point
    all_sections = []
    for chap_title, subs in sections:
        sec_paras = [("heading", chap_title)]
        for sub_title, texts in subs:
            sec_paras.append(("subheading", sub_title))
            for t in texts:
                sec_paras.append(("body", t))
            sec_paras.append(("blank", ""))
        all_sections.append(sec_paras)

    total_paras = sum(len(s) for s in all_sections)
    half = 0
    front_sections = []
    back_sections = []
    count = 0
    for i, sec in enumerate(all_sections):
        if count < total_paras // 2:
            front_sections.append(sections[i])
            count += len(sec)
        else:
            back_sections.append(sections[i])

    for label, secs in [("前30页", front_sections), ("后30页", back_sections)]:
        d = create_design_doc()
        render_sections_to_doc(d, secs)
        sp = os.path.join(OUT_DIR, f"系统设计文档_{label}_v2.docx")
        d.save(sp)
        para_count = sum(len(s) for s in all_sections if sections[all_sections.index(all_sections[0])] in secs or True)
        print(f"[设计文档-{label}] -> 系统设计文档_{label}_v2.docx")

    return path


def render_sections_to_doc(doc, sections):
    """Render section list into a docx document."""
    def make_p(text="", size=FONT_SIZE, bold=False, center=False, space_after=Pt(2)):
        para = doc.add_paragraph()
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.space_after = space_after
        para.paragraph_format.line_spacing = 1.3
        if center:
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if text:
            r = para.add_run(text)
            r.font.size = size
            r.font.bold = bold
            r.font.name = FONT_CN
            r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
            r._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
            r._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
        return para

    for chap_title, subs in sections:
        make_p(chap_title, Pt(14), bold=True, space_after=Pt(8))
        for sub_title, texts in subs:
            make_p(sub_title, Pt(10), bold=True, space_after=Pt(4))
            for t in texts:
                make_p(t, FONT_SIZE, space_after=Pt(2))
            make_p("", FONT_SIZE, space_after=Pt(2))


def convert_to_pdf(docx_path):
    """Try Word COM, fall back to manual instruction."""
    pdf_path = docx_path.replace(".docx", ".pdf")

    # Method 1: Word COM
    try:
        import pythoncom, win32com.client
        pythoncom.CoInitialize()
        try:
            word = win32com.client.Dispatch("Word.Application")
            word.Visible = False
            doc = word.Documents.Open(os.path.abspath(docx_path))
            doc.SaveAs(os.path.abspath(pdf_path), FileFormat=17)
            doc.Close()
            word.Quit()
            return True
        finally:
            pythoncom.CoUninitialize()
    except Exception as e:
        print(f"  Word COM failed: {e}")

    # Method 2: Try docx2pdf
    try:
        from docx2pdf import convert
        convert(docx_path)
        return True
    except Exception as e:
        print(f"  docx2pdf failed: {e}")

    return False


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Generating 软著材料...\n")

    src = generate_source_docx()
    doc = generate_design_docx()

    print("\nConverting to PDF...")
    for path in [src, doc]:
        name = os.path.basename(path)
        print(f"  {name} ...")
        if convert_to_pdf(path):
            print(f"    -> OK")
        else:
            print(f"    -> Please manually open {name} in Word and Save As PDF")
        time.sleep(2)

    print(f"\nFiles in: {OUT_DIR}")
    print("Done!")


if __name__ == "__main__":
    main()
