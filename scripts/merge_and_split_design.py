"""Generate 系统设计文档 — one full doc, then split 前30页/后30页 at content midpoint."""
import os
from docx import Document
from docx.shared import Pt, Cm
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "软著材料")
FONT_CN = "DengXian"
FONT_EN = "Times New Roman"
FONT_SIZE = Pt(9)

# ── All chapters as flat list of (type, text, size, bold) tuples ──
# Build from generate_pdf_v3.py's sections — same content, flattened

def build_all_content():
    """Return a flat list of (type, text) for the full design document."""
    items = []

    # Cover
    items.append(("blank", "")); items.append(("blank", "")); items.append(("blank", ""))
    items.append(("title", "OpenHarness BugFix Agent V3.0"))
    items.append(("blank", ""))
    items.append(("title", "系统设计文档"))
    items.append(("blank", ""))
    items.append(("body", "多智能体协作自动化代码修复平台"))
    items.append(("blank", "")); items.append(("blank", "")); items.append(("blank", ""))
    items.append(("body", "2026 年 8 月"))
    items.append(("pagebreak", ""))

    # TOC
    items.append(("heading", "目  录"))
    for line in [
        "第一章  软件概述", "    1.1 基本信息", "    1.2 软件定位与适用场景",
        "第二章  系统架构设计", "    2.1 整体分层架构", "    2.2 核心设计理念",
        "    2.3 四大核心模块", "    2.4 15+ 工程组件",
        "第三章  核心功能设计", "    3.1 动态 Agent 路由",
        "    3.2 YAML 驱动 Agent 架构", "    3.3 SubAgent 运行时与 ReAct 循环",
        "    3.4 代码审查、分析、修复、验证流水线", "    3.5 Skills 知识库自我进化",
        "    3.6 上下文智能管理", "    3.7 人机协同安全机制", "    3.8 MCP 标准化工具服务",
        "第四章  数据处理流程", "第五章  接口设计", "第六章  安全设计",
        "第七章  技术指标", "第八章  部署与运维", "第九章  测试与质量保证",
        "第十章  版本历史", "第十一章  配置参考", "第十二章  术语表",
        "附录    源代码规模与目录结构",
    ]:
        items.append(("body", line))
    items.append(("pagebreak", ""))

    # ── Chapters ──
    chapters = [
        ("第一章  软件概述", [
            ("1.1 基本信息", [
                "软件全称：OpenHarness BugFix 多智能体协作自动化代码修复平台",
                "软件简称：OpenHarness BugFix Agent", "软件版本：V3.0",
                "开发语言：Python（后端核心）、TypeScript（前端界面）、YAML（Agent 配置）",
                "软件类型：人工智能应用软件",
            ]),
            ("1.2 软件定位与适用场景", [
                "本软件是一个基于大语言模型的多智能体协作自动化代码修复平台。",
                "核心思路是将代码修复拆解为审查、分析、修复、验证四个环节，",
                "每个环节交由独立的 AI Agent 负责，Agent 之间以流水线方式协作。",
                "采用 Agent = Model + Harness 设计理念。",
                "适用场景：软件开发团队的代码审查自动化、CI/CD 流水线中的自动 Bug 检测与修复、",
                "遗留代码库的安全漏洞排查、企业内部的代码规范检查与自动化整改。",
            ]),
        ]),
        ("第二章  系统架构设计", [
            ("2.1 整体分层架构", [
                "系统采用四层架构设计：",
                "第一层（接入层）：FastAPI Web 服务器 + React Web 前端。",
                "第二层（编排层）：动态路由 + Agent 调度 + 结果汇总。",
                "第三层（Agent 运行时）：SubAgent 独立上下文 + ReAct 循环推理。",
                "第四层（基础设施层）：ChromaDB 向量库、Redis 缓存、Docker 沙箱、虚拟文件系统。",
            ]),
            ("2.2 核心设计理念", [
                "Agent = Model + Harness",
                "Model（模型层）：大语言模型提供推理和生成能力。",
                "Harness（工程骨架）：15+ 组件为模型提供记忆、工具、安全、协作能力。",
            ]),
            ("2.3 四大核心模块", [
                "(1) 动态 Agent 路由：关键词匹配 + LLM 分类双层决策，节省约 43.6% LLM 调用。",
                "(2) 动态委派架构：YAML 驱动 + 注册中心 + SubAgent 独立上下文与 ReAct 循环。",
                "(3) 双层上下文管理：压缩层 + 隔离层（Fork-Execute-Merge）。",
                "(4) Skills 自我进化：增量同步 + 渐进式披露 + 自主扩展 + 跨会话持久化。",
            ]),
            ("2.4 15+ 工程组件", [
                "1. CompositeBackend — 虚拟文件系统。2. ContextIsolation — 上下文隔离。",
                "3. SecuritySandbox — Docker 安全沙箱。4. SkillLoader — Skills 增量同步。",
                "5. SkillSyncMiddleware — Skills 热加载。6. AgentRegistry — Agent 注册中心。",
                "7. SubAgent — 独立上下文运行时。8. CommunicationBus — Agent 通信总线。",
                "9. HierarchicalMemory — 分层记忆。10. TaskTool — 动态委派工具。",
                "11. HITLManager — 双层人机协同。12. TaskPersistence — 任务持久化。",
                "13. ContextCompressor — 上下文压缩。14. SkillsManager — Skills 管理。",
                "15. SkillRouter — Skills 语义匹配。16. TrajectoryStore — 轨迹追踪。",
                "17. MCP Server — JSON-RPC 2.0 标准化接口。",
            ]),
        ]),
        ("第三章  核心功能设计", [
            ("3.1 动态 Agent 路由", [
                "传统方案采用固定串行管道，本软件设计双层路由策略：",
                "第一层（关键词匹配）：解析任务描述中的关键词直接匹配 Agent，零 LLM 调用。",
                "第二层（LLM 分类）：关键词未命中时回退到大模型语义分类。",
                "依赖补全逻辑确保 Agent 序列完整。综合节省约 43.6% LLM 调用。",
            ]),
            ("3.2 YAML 驱动 Agent 架构", [
                "旧架构将 Agent 硬编码为 Python 类，重构后每个 Agent 由 YAML 文件定义：",
                "name、system_prompt、tools、skills、output_schema 五个核心字段。",
                "AgentRegistry 启动时自动扫描加载。新增 Agent 仅需添加 YAML 文件。",
            ]),
            ("3.3 SubAgent 运行时与 ReAct 循环", [
                "主 Agent 通过 TaskTool 创建 SubAgent 实例。ReAct 循环四步：",
                "Think（LLM 分析状态输出 JSON 决策）→ Act（程序执行工具调用）→",
                "Observe（结果回传 LLM）→ Reflect（评估上一步，必要时修正策略）。",
                "最多迭代 3 轮后汇总为结构化 JSON 报告，SubAgent 销毁。",
            ]),
            ("3.4 代码审查、分析、修复、验证流水线", [
                "审查 Agent：六维度静态分析，输出含严重级别和行号的 Bug 列表。",
                "分析 Agent：判定真伪阳性，追溯根因，评估影响，对比修复方案。",
                "修复 Agent：生成 Unified diff 补丁，遵循四项修复原则。",
                "验证 Agent：检查编译、逻辑一致性、副作用，不通过打回重生成。",
            ]),
            ("3.5 Skills 知识库自我进化", [
                "四阶段：增量同步（自动向量化入库）→ 渐进式披露（仅注摘要，Token 降 90%）",
                "→ 自主扩展（Agent 自动创建/更新 Skill）→ 跨会话持久化（ChromaDB+Redis）。",
            ]),
            ("3.6 上下文智能管理", [
                "压缩层：精确 Token 计数 + 摘要压缩 + 长期记忆转存。",
                "隔离层：Fork-Execute-Merge 生命周期，公开继承、敏感不可见、过程随边界销毁。",
            ]),
            ("3.7 人机协同安全机制", [
                "双层 HITL：输入缺失时请求补充，高风险操作前等待审批，超时默认拒绝。",
            ]),
            ("3.8 MCP 标准化工具服务", [
                "内置 JSON-RPC 2.0 服务端，封装 13 种标准工具，外部 AI 客户端可统一调用。",
            ]),
        ]),
        ("第四章  数据处理流程", [
            ("4.1 整体数据流", [
                "用户提交 → 路由规划 → Skill 语义匹配 → SubAgent ReAct 执行 →",
                "Agent 间上下文接力 → 汇总持久化 → 返回响应。",
            ]),
            ("4.2 数据安全", [
                "上下文隔离防泄露。Docker 沙箱隔离执行。高风险操作人工审批。",
                "所有 Think-Act-Observe 步骤完整记录可回溯。",
            ]),
        ]),
        ("第五章  接口设计", [
            ("5.1 接口概览", ["FastAPI RESTful API，JSON 格式返回，JWT Bearer 认证。"]),
            ("5.2 主要接口", [
                "POST /api/bugfix — 提交修复任务",
                "POST /api/skills/search — 语义搜索 Skill",
                "GET /api/skills — 列出所有 Skill",
                "POST /api/skills — 创建 Skill",
                "PUT /api/skills/{name} — 更新 Skill",
                "GET /api/agents — 列出可用 Agent",
                "GET /api/health — 健康检查",
                "GET /api/sessions/{id} — 会话状态",
            ]),
        ]),
        ("第六章  安全设计", [
            ("6.1 安全原则", [
                "最小权限、纵深防御（隔离+沙箱+审批）、审计完备、默认拒绝。",
            ]),
            ("6.2 隔离与沙箱", [
                "三态继承：公开全量继承、敏感不可见、中间过程留子边界。",
                "Docker 容器网络隔离，只读挂载，CPU/内存限额，不可用时自动降级。",
            ]),
        ]),
        ("第七章  技术指标", [
            ("7.1 性能指标", [
                "单次审查 3-5 秒，完整流程 15-30 秒。路由省 43.6% LLM 调用。",
                "渐进式披露省约 90% Token（5000→500）。",
            ]),
            ("7.2 兼容性", [
                "语言：Java/Python。模型：DeepSeek 及 OpenAI 兼容接口。",
                "协议：MCP/REST API。OS：Linux/Windows/macOS。Docker Compose 一键部署。",
            ]),
        ]),
        ("第八章  部署与运维", [
            ("8.1 部署方式", [
                "Docker Compose 一键部署：docker-compose up -d。",
                "手动：Python 3.10+、Redis、Node.js 18+，pip install + uvicorn 启动。",
                "MCP 独立包：pip install openharness-bugfix-mcp。",
            ]),
            ("8.2 配置项", [
                "环境变量：DEEPSEEK_API_KEY、REDIS_URL、CHROMA_PERSIST_DIR、",
                "JWT_SECRET_KEY、ADMIN_PASSWORD、MAX_ITERATIONS（默认3）、MAX_CONTEXT_TOKENS（默认6000）。",
            ]),
            ("8.3 健康检查", ["GET /api/health 返回各组件状态，异常时降级不中断。"]),
        ]),
        ("第九章  测试与质量保证", [
            ("9.1 测试策略", [
                "单元测试（pytest）、集成测试（端到端流水线）、Benchmark（30例+100例模拟）。",
                "真实 LLM 测试（Monkey-Patch 统计 API 调用与 Token 消耗）。",
            ]),
            ("9.2 Benchmark 设计", [
                "五类场景：只看不修/看+分析/修复/全流程/模糊。大规模模拟按 40/10/35/15 比例。",
                "指标：LLM 调用数、Token 消耗、耗时、路由准确率。结果：省 43.6% 调用。",
            ]),
        ]),
        ("第十章  版本历史", [
            ("10.1 版本演进", [
                "V1.0（2026.02）：最初版本。四 Agent 串行管道，LangGraph 编排。",
                "V2.0（2026.03）：YAML 驱动。SubAgent+ReAct。双层上下文。渐进式披露。",
                "V3.0（2026.05-06）：动态路由。HITL。MCP。ChromaDB+Redis。沙箱。",
                "Skills 自主扩展。TaskPersistence。TrajectoryStore。React 前端。Docker 一键部署。",
            ]),
        ]),
        ("第十一章  配置参考", [
            ("11.1 Agent YAML 示例", [
                "每个 Agent 配置文件含：name、description、version、tags、system_prompt、",
                "capabilities、tools、skills、output_schema。新增仅需添加 YAML 入 config/agents/。",
            ]),
            ("11.2 Skill 文件格式", [
                "Markdown 格式，含 YAML frontmatter（name/description/tags/version/scope）+ 正文。",
            ]),
        ]),
        ("第十二章  术语表", [
            ("12.1 核心术语", [
                "Agent：具备独立推理和行动能力的 AI 单元，由 LLM 驱动。",
                "ReAct：Reasoning + Acting，推理与行动交替执行模式。",
                "SubAgent：主 Agent 动态创建、独立执行、执行完销毁的临时 Agent。",
                "Harness：为 LLM 提供记忆、工具、安全、协作能力的工程组件集合。",
                "Skill：可复用领域知识包，封装特定场景的检测步骤和修复策略。",
                "HITL：Human-in-the-Loop，人机协同，关键决策保留人工干预。",
                "MCP：Model Context Protocol，大模型工具调用标准化协议。",
                "ChromaDB：向量数据库，Skill 语义检索与长期记忆存储。",
                "Redis：内存数据库，会话缓存与热数据加速。",
                "渐进式披露：仅注入 Skill 摘要，按需加载完整内容的策略。",
                "上下文隔离：Fork-Merge-Cleanup 确保 Agent 间数据不泄露。",
            ]),
        ]),
        ("附录  源代码规模与目录结构", [
            ("A.1 代码规模", [
                "后端 Python：75 模块，约 26,000 行。前端 TypeScript：18 组件，约 1,400 行。",
                "Agent YAML：12 文件，约 600 行。部署脚本：25 文件，约 1,200 行。总计约 30,000 行。",
            ]),
            ("A.2 项目目录", [
                "agent/（核心模块）、config/agents/（YAML配置）、graph/（LangGraph编排）、",
                "mcp_server/（MCP服务）、frontend/（React前端）、docker/（部署配置）、",
                "server.py（主入口）、requirements.txt（依赖清单）。",
            ]),
        ]),
    ]

    for chap_title, subs in chapters:
        items.append(("heading", chap_title))
        for sub_title, texts in subs:
            items.append(("subheading", sub_title))
            for t in texts:
                items.append(("body", t))
            items.append(("blank", ""))

    return items


def render_items_to_doc(items):
    """Render flat item list to a new docx."""
    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.0); s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.5); s.right_margin = Cm(2.0)

    for typ, text in items:
        if typ == "pagebreak":
            doc.add_page_break()
            continue
        elif typ == "blank":
            text = ""
        elif typ == "title":
            pass  # handled below
        elif typ == "heading":
            pass
        elif typ == "subheading":
            pass
        elif typ == "body":
            pass

        para = doc.add_paragraph()
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.space_after = Pt(2)
        para.paragraph_format.line_spacing = 1.3

        if typ == "title":
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            sz = Pt(16) if "文档" in text else Pt(12)
        elif typ == "heading":
            sz = Pt(14); bold = True
        elif typ == "subheading":
            sz = Pt(10); bold = True
        else:
            sz = FONT_SIZE; bold = False

        if text:
            r = para.add_run(text)
            r.font.size = sz
            r.font.bold = bold
            r.font.name = FONT_CN
            r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
            r._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
            r._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
    return doc


def main():
    items = build_all_content()
    total_items = len(items)
    print(f"Total content items: {total_items}")

    # Full document
    doc_full = render_items_to_doc(items)
    full_path = os.path.join(OUT_DIR, "系统设计文档_完整版.docx")
    doc_full.save(full_path)
    print(f"[完整] 系统设计文档_完整版.docx")

    # Split at ~50% item count for roughly even page distribution
    mid = total_items // 2
    for label, item_slice in [("前30页", items[:mid]), ("后30页", items[mid:])]:
        d = render_items_to_doc(item_slice)
        sp = os.path.join(OUT_DIR, f"系统设计文档_{label}.docx")
        d.save(sp)
        print(f"[{label}] 系统设计文档_{label}.docx ({len(item_slice)} items)")

    print(f"\nDone! Files in {OUT_DIR}")


if __name__ == "__main__":
    main()
