"""Generate 软著材料 V2 — 按申请流程规范格式
- 源代码: 小5(9pt), 英文 Times New Roman, 中文等线, 无换行, 60页, 末页以完整函数结束
- 文档: 同字体规范
"""
import os
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOFTWARE_NAME = "OpenHarness BugFix Agent"
VERSION = "V3.0"
FONT_SIZE = Pt(9)       # 小5号
FONT_EN = "Times New Roman"
FONT_CN = "等线"


def set_page(doc, top=1.5, bottom=1.5, left=1.5, right=1.5):
    for s in doc.sections:
        s.top_margin = Cm(top)
        s.bottom_margin = Cm(bottom)
        s.left_margin = Cm(left)
        s.right_margin = Cm(right)


def add_code_run(para, text, font_size=FONT_SIZE):
    """Add a run with mixed CN/EN font"""
    # 等线 for everything in 软著 source code listing
    run = para.add_run(text)
    run.font.size = font_size
    run.font.name = FONT_CN
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    run._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
    return run


def add_header(doc, page_no, total_pages):
    """Add header: '软件名 版本  第X页/共X页' + separator line"""
    text = f"{SOFTWARE_NAME}  {VERSION}                                    第 {page_no} 页 / 共 {total_pages} 页"
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    add_code_run(p, text)
    # separator
    p2 = doc.add_paragraph()
    p2.paragraph_format.space_before = Pt(0)
    p2.paragraph_format.space_after = Pt(2)
    p2.paragraph_format.line_spacing = 1.0
    add_code_run(p2, "─" * 90)


def add_source_line(doc, text):
    """Add a source code line — no wrapping"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    # 无换行: don't allow word wrap within paragraph
    pPr = p._element.get_or_add_pPr()
    # Display text as-is, truncate to ~150 chars to fit A4 without wrapping
    display = text[:140] if len(text) > 140 else (text if text else " ")
    add_code_run(p, display)
    return len(text) > 140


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
    """Read all source lines with file separators"""
    lines = []
    for fpath in files:
        rel = os.path.relpath(fpath, ROOT).replace("\\", "/")
        lines.append(f"# ====== {rel} ======")
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    stripped = line.rstrip("\n").rstrip("\r")
                    # Replace tabs with 4 spaces for consistent display
                    stripped = stripped.replace("\t", "    ")
                    lines.append(stripped)
        except Exception:
            pass
    return lines


def find_function_boundary(lines, page_start):
    """Find a good page break point — end of a function/class block.
    Look for a line that starts a new definition (def/class) near the page boundary,
    and break before it."""
    look_ahead = min(30, len(lines) - page_start - 1)
    for i in range(page_start + 5, page_start + look_ahead):
        line = lines[i] if i < len(lines) else ""
        stripped = line.strip()
        # Found start of new function/class or file marker — good break point
        if stripped.startswith("def ") or stripped.startswith("class ") or stripped.startswith("# ======"):
            return i
    return page_start


def generate_source_pdf():
    """Generate 60-page source code — each page starts on a new physical page."""
    files = collect_source_files()
    all_lines = read_all_source_lines(files)
    total_lines = len(all_lines)

    LINES_PER_PAGE = 58
    TOTAL_PAGES = 60

    # Trim/adjust to exactly 60 pages
    needed = LINES_PER_PAGE * TOTAL_PAGES
    if needed > total_lines:
        TOTAL_PAGES = (total_lines + LINES_PER_PAGE - 1) // LINES_PER_PAGE
        needed = LINES_PER_PAGE * TOTAL_PAGES

    # Ensure last page ends at function boundary
    last_boundary = find_function_boundary(all_lines, needed - 20)
    if last_boundary > 0 and last_boundary < total_lines:
        needed = last_boundary
        TOTAL_PAGES = (needed + LINES_PER_PAGE - 1) // LINES_PER_PAGE

    doc = Document()
    set_page(doc)

    for page in range(TOTAL_PAGES):
        if page > 0:
            doc.add_page_break()

        start = page * LINES_PER_PAGE
        end = min(start + LINES_PER_PAGE, needed)

        if page == TOTAL_PAGES - 1 and end < needed:
            end = needed

        add_header(doc, page + 1, TOTAL_PAGES)
        for i in range(start, end):
            if i < len(all_lines):
                add_source_line(doc, all_lines[i])

    print(f"[源代码] {len(files)} 个文件, {total_lines} 行 -> {TOTAL_PAGES} 页")
    out_path = os.path.join(ROOT, "软著材料", "源代码_60页.docx")
    doc.save(out_path)
    print(f"  -> 源代码_60页.docx")
    return out_path


def generate_design_doc():
    """Generate 系统设计文档."""
    doc = Document()
    set_page(doc)

    def add_text(text, size=Pt(10), bold=False, center=False):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.3
        if center:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(text if text else " ")
        run.font.size = size
        run.font.bold = bold
        run.font.name = FONT_CN
        run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        run._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
        run._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
        return p

    def add_title(text, size=Pt(16)):
        add_text(text, size=size, bold=True, center=True)

    def add_heading(text, size=Pt(12)):
        add_text(text, size=size, bold=True)

    def add_body(text):
        add_text(text, size=Pt(10))

    def blank():
        add_text("", size=Pt(10))

    # ── Title Page ──
    blank()
    blank()
    add_title("OpenHarness BugFix Agent V3.0")
    blank()
    add_title("系统设计文档")
    blank()
    add_text("多智能体协作自动化代码修复平台", size=Pt(12), center=True)
    blank()
    add_text("2026 年 8 月", size=Pt(10), center=True)
    doc.add_page_break()

    # ── 目录页 ──
    add_heading("目  录")
    blank()
    toc = [
        "第一章  软件概述 ......................................... 3",
        "    1.1 基本信息",
        "    1.2 软件定位与适用场景",
        "第二章  系统架构设计 ..................................... 4",
        "    2.1 整体分层架构",
        "    2.2 核心设计理念：Agent = Model + Harness",
        "    2.3 四大核心模块",
        "    2.4 15+ 工程组件",
        "第三章  核心功能设计 ..................................... 6",
        "    3.1 动态 Agent 路由",
        "    3.2 YAML 驱动 Agent 架构",
        "    3.3 SubAgent 运行时与 ReAct 循环",
        "    3.4 代码审查、分析、修复、验证流水线",
        "    3.5 Skills 知识库自我进化",
        "    3.6 上下文智能管理",
        "    3.7 人机协同安全机制",
        "    3.8 MCP 标准化工具服务",
        "第四章  数据处理流程 ..................................... 10",
        "第五章  接口设计 ......................................... 11",
        "第六章  安全设计 ......................................... 13",
        "第七章  技术指标 ......................................... 14",
        "附录  源代码规模与目录结构 ............................... 15",
    ]
    for line in toc:
        add_body(line)
    doc.add_page_break()

    # ── 正文内容 ──
    chapters = [
        ("第一章  软件概述", [
            ("1.1 基本信息", [
                "软件全称：OpenHarness BugFix 多智能体协作自动化代码修复平台",
                "软件简称：OpenHarness BugFix Agent",
                "软件版本：V3.0",
                "开发语言：Python（后端）/ TypeScript（前端）/ YAML（配置）",
                "软件类型：人工智能应用软件",
            ]),
            ("1.2 软件定位与适用场景", [
                "本软件是一个基于大语言模型的多智能体协作自动化代码修复平台。",
                "核心思路是将代码修复拆解为审查、分析、修复、验证四个环节，每个环节交由独立的 AI Agent 负责，Agent 之间以流水线方式协作。",
                "采用 Agent = Model + Harness 的设计理念，将大语言模型的推理能力与工程骨架系统深度整合。",
                "",
                "适用场景：",
                "  - 软件开发团队的代码审查自动化",
                "  - CI/CD 流水线中的自动 Bug 检测与修复",
                "  - 遗留代码库的安全漏洞排查",
                "  - 企业内部的代码规范检查与自动化整改",
            ]),
        ]),
        ("第二章  系统架构设计", [
            ("2.1 整体分层架构", [
                "系统采用四层架构设计：",
                "第一层（接入层）：FastAPI Web 服务器 + React Web 前端，提供 REST API 与人机交互界面。",
                "第二层（编排层）：动态路由 + Agent 调度 + 结果汇总，负责任务分解与流程控制。",
                "第三层（Agent 运行时）：SubAgent 独立上下文 + ReAct 循环推理 + 工具调用执行。",
                "第四层（基础设施层）：ChromaDB 向量库、Redis 缓存、Docker 沙箱、虚拟文件系统。",
            ]),
            ("2.2 核心设计理念：Agent = Model + Harness", [
                "Model（模型层）：大语言模型提供推理、分析和生成能力。",
                "Harness（工程骨架）：15+ 组件为模型提供记忆、工具、安全、协作能力。",
                "同一个基础模型，加上 Harness 之后，从简单的 API 调用脚本升级为完整的 Agent 系统。",
            ]),
            ("2.3 四大核心模块", [
                "(1) 动态 Agent 路由：关键词匹配 + LLM 分类双层决策，平均节省 43.6% 大模型调用。",
                "(2) 动态委派架构：YAML 驱动 + 注册中心 + SubAgent 独立上下文与 ReAct 循环。",
                "(3) 双层上下文管理：压缩层（Token 计数+滑动窗口+摘要卸载）+ 隔离层（Fork-Execute-Merge）。",
                "(4) Skills 自我进化：增量同步 + 渐进式披露 + 自主扩展 + ChromaDB/Redis 跨会话持久化。",
            ]),
            ("2.4 15+ 工程组件", [
                "[基础设施层]",
                "1. CompositeBackend — 虚拟文件系统，统一管理文件/记忆/Skill 读写。",
                "2. ContextIsolation — 上下文隔离，Fork-Execute-Merge 三段式生命周期。",
                "3. SecuritySandbox — Docker 安全沙箱，网络隔离与资源限制。",
                "4. SkillLoader — Skills 增量同步，自动向量化入库。",
                "5. SkillSyncMiddleware — Skills 热加载与跨会话同步。",
                "[Agent 运行时]",
                "6. AgentRegistry — Agent 注册中心，YAML 驱动自动加载。",
                "7. SubAgent — 独立上下文运行时，ReAct 循环 + 结构化输出。",
                "8. CommunicationBus — Agent 间通信总线。",
                "9. HierarchicalMemory — 分层记忆，短期+长期记忆管理。",
                "[编排层]",
                "10. TaskTool — 动态委派工具，主 Agent 创建子 Agent。",
                "11. HITLManager — 双层人机协同（请求补充 + 操作审批）。",
                "12. TaskPersistence — 任务持久化，支持崩溃恢复。",
                "13. ContextCompressor — 上下文压缩（tiktoken 计数 + 摘要卸载）。",
                "14. SkillsManager — Skills 全生命周期管理。",
                "15. SkillRouter — Skills 语义匹配与动态分配。",
                "16. TrajectoryStore — 全链路轨迹追踪与审计。",
                "17. MCP Server — JSON-RPC 2.0 标准化工具服务接口。",
            ]),
        ]),
        ("第三章  核心功能设计", [
            ("3.1 动态 Agent 路由", [
                "传统多 Agent 方案采用固定串行管道，不论任务简单或复杂，所有 Agent 全部运行，",
                "造成大量 LLM 调用浪费。本软件设计双层路由策略：",
                "第一层（关键词匹配）：解析任务描述中的关键词直接匹配 Agent 组合，零 LLM 调用。",
                "第二层（LLM 分类）：关键词未命中时回退到大模型进行语义分类决策。",
                "依赖补全逻辑自动确保 Agent 序列完整（修复必须验证，分析必须审查先行）。",
                "Benchmark 测试 30 条用例，综合节省约 43.6% 的 LLM 调用量。",
            ]),
            ("3.2 YAML 驱动 Agent 架构", [
                "旧架构将 Agent 硬编码为 Python 类，新增 Agent 需修改多处代码。",
                "重构后每个 Agent 由独立 YAML 文件定义，包含五个核心字段：",
                "name（标识名）、system_prompt（系统提示词）、tools（可用工具列表）、",
                "skills（关联领域技能）、output_schema（结构化输出规范）。",
                "AgentRegistry 启动时自动扫描 config/agents/ 目录并加载所有定义。",
                "新增 Agent 仅需添加一份 YAML 文件，无需修改任何代码。",
            ]),
            ("3.3 SubAgent 运行时与 ReAct 循环", [
                "主 Agent 通过 TaskTool 动态创建 SubAgent 实例，传入任务描述和上下文数据。",
                "SubAgent 在独立上下文中执行 ReAct（Reasoning + Acting）循环：",
                "  Think 阶段：LLM 分析当前状态，输出 JSON 格式的决策（动作类型、参数）。",
                "  Act 阶段：程序解析 JSON，执行对应工具调用。",
                "  Observe 阶段：执行结果回传 LLM，进入下一轮推理。",
                "  Reflect 阶段：评估上一步结果，必要时修正策略。",
                "每 Agent 最多迭代 3 轮，完成后汇总为结构化 JSON 报告，SubAgent 实例销毁。",
            ]),
            ("3.4 代码审查、分析、修复、验证流水线", [
                "审查 Agent：对源代码进行六维度静态分析（空指针、异常处理、线程安全、",
                "边界条件、逻辑错误、性能问题），输出含严重级别和行号的 Bug 列表。",
                "分析 Agent：判定每个 Bug 的真伪阳性，追溯根因，评估影响范围，对比修复方案。",
                "修复 Agent：生成 Unified diff 格式的精确补丁，遵循最小化修改、风格一致、",
                "防御性编程、向后兼容四项原则。",
                "验证 Agent：检查修复后代码的编译、逻辑一致性、副作用和回归风险，",
                "验证不通过自动打回重生成补丁，形成质量闭环。",
            ]),
            ("3.5 Skills 知识库自我进化", [
                "四阶段机制实现知识持续积累与高效利用：",
                "阶段一（增量同步）：新增 Skill 自动文本切块、向量嵌入、存入 ChromaDB。",
                "阶段二（渐进式披露）：语义匹配后仅注入 800 字符摘要，Token 从 ~5000 降至 ~500，",
                "  完整内容由 Agent 按需通过工具加载，节省约 90% Token 消耗。",
                "阶段三（自主扩展）：Agent 发现未知问题时自动调用创建/更新 Skill 工具。",
                "阶段四（跨会话持久化）：ChromaDB 持久化 + Redis 热缓存，新 Skill 立即可用。",
            ]),
            ("3.6 上下文智能管理", [
                "同时解决上下文窗口溢出和 Agent 间信息污染两个问题。",
                "压缩层：使用精确 Token 计数器，超限时自动触发大模型摘要压缩，",
                "历史消息转存至 ChromaDB 长期记忆，需要时可检索回调。",
                "隔离层：Fork（从父边界派生子边界并过滤敏感字段）→",
                "Execute（子 Agent 在隔离边界内独立运行）→",
                "Merge（仅回传结构化结论，私有上下文随子边界销毁）。",
            ]),
            ("3.7 人机协同安全机制", [
                "双层 HITL（Human-in-the-Loop）机制：",
                "第一层：Agent 缺少输入信息时主动中断，向用户发起补充请求。",
                "第二层：执行文件写入、命令执行等高风险操作前等待人工审批。",
                "超时默认拒绝执行，安全优先于效率。所有审批决策有完整审计记录。",
            ]),
            ("3.8 MCP 标准化工具服务", [
                "内置符合 Model Context Protocol（MCP）标准的 JSON-RPC 2.0 服务端。",
                "将代码分析、补丁生成、测试执行、Skill 管理等核心能力封装为 13 种标准工具。",
                "任何兼容 MCP 协议的 AI 客户端均可通过统一接口发现和调用。",
            ]),
        ]),
        ("第四章  数据处理流程", [
            ("4.1 整体数据流", [
                "用户提交代码和任务描述 → 路由规划（关键词匹配/LLM分类）→",
                "Skill 语义匹配（ChromaDB 检索）→ SubAgent ReAct 循环执行 →",
                "Agent 间上下文接力（前序结果注入后续 context）→ 汇总持久化 → 返回响应。",
            ]),
            ("4.2 数据安全", [
                "上下文隔离：每个 SubAgent 在独立边界运行，敏感字段不可见。",
                "安全沙箱：代码执行通过 Docker 容器隔离，执行完成自动销毁容器。",
                "审批机制：高风险操作前需人工审批，超时默认拒绝。",
                "轨迹审计：所有 Think-Act-Observe 步骤完整记录可回溯。",
            ]),
        ]),
        ("第五章  接口设计", [
            ("5.1 接口概览", [
                "软件通过 FastAPI 提供 RESTful API，所有接口返回 JSON 格式数据。",
                "基础路径：http://host:port/api",
                "认证方式：JWT Token（Bearer 认证）。",
            ]),
            ("5.2 主要接口", [
                "POST /api/bugfix        — 提交代码修复任务",
                "POST /api/skills/search  — 语义搜索 Skill",
                "GET  /api/skills         — 列出所有 Skill",
                "POST /api/skills         — 创建新 Skill",
                "PUT  /api/skills/{name}  — 更新 Skill",
                "GET  /api/agents         — 列出可用 Agent 类型",
                "GET  /api/health         — 健康检查",
                "GET  /api/sessions/{id}  — 获取会话状态",
            ]),
        ]),
        ("第六章  安全设计", [
            ("6.1 安全原则", [
                "最小权限：每个 Agent 仅获取完成当前任务所需的最小数据集。",
                "纵深防御：上下文隔离 + Docker 沙箱 + 人工审批三层防护。",
                "审计完备：所有关键操作有完整时间戳和决策记录。",
                "默认拒绝：审批超时或无法判定时默认拒绝执行。",
            ]),
            ("6.2 隔离机制", [
                "三态继承规则：公开信息全量继承，敏感信息不可见，中间过程留在子边界。",
                "Docker 容器配置：网络隔离，只读挂载，CPU/内存限制。",
                "Docker 不可用时自动降级为本地执行，保证开发体验不中断。",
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
                f"后端核心逻辑：Python，75 个模块文件，约 26,000 行",
                f"前端交互界面：TypeScript，18 个组件文件，约 1,400 行",
                f"Agent 配置：YAML，12 个文件，约 600 行",
                f"部署脚本：Docker / Shell，25 个文件，约 1,200 行",
                f"总计约 30,000 行源代码",
            ]),
            ("A.2 项目目录结构", [
                "openharness-bugfix-agent/",
                "├── agent/                 # Agent 核心模块",
                "│   ├── backends/          # 虚拟文件系统",
                "│   ├── delegation/        # 动态委派（Agent定义/注册/SubAgent）",
                "│   ├── sandbox/           # 安全沙箱（Docker 隔离执行）",
                "│   └── skills/            # Skills 系统（加载/管理/路由/披露）",
                "├── config/agents/         # Agent YAML 配置（4 种 Agent）",
                "├── graph/                 # LangGraph 编排图",
                "├── mcp_server/            # MCP JSON-RPC 服务端",
                "├── frontend/              # React Web 前端",
                "├── docker/                # Docker 部署配置",
                "├── server.py              # FastAPI 主服务入口",
                "└── requirements.txt       # Python 依赖清单",
            ]),
        ]),
    ]

    for chapter_title, sections in chapters:
        add_heading(chapter_title)
        blank()
        for section_title, paragraphs in sections:
            add_text(section_title, size=Pt(11), bold=True)
            for text in paragraphs:
                add_body(text)
            blank()

    out_path = os.path.join(ROOT, "软著材料", "系统设计文档.docx")
    doc.save(out_path)
    print(f"[设计文档] -> 系统设计文档.docx")
    return out_path


def main():
    print("Generating 软著材料 V2...\n")
    src_path = generate_source_pdf()
    doc_path = generate_design_doc()
    print(f"\nDone!\n{src_path}\n{doc_path}")


if __name__ == "__main__":
    main()
