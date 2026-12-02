"""Generate 系统设计文档 — FULL content, 30+ pages"""
import os
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "软著材料")
FONT_CN = "DengXian"
FONT_EN = "Times New Roman"
F9 = Pt(9)   # 小5号


def new_doc():
    d = Document()
    for s in d.sections:
        s.top_margin = Cm(2.0); s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.5); s.right_margin = Cm(2.0)
    return d


def add(doc, text, size=F9, bold=False, center=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.line_spacing = 1.2
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if text:
        r = p.add_run(text)
        r.font.size = size; r.font.bold = bold
        r.font.name = FONT_CN
        r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        r._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
        r._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
    return p


def blank(doc): add(doc, "")
def heading(doc, t): add(doc, t, Pt(13), bold=True)
def sub(doc, t): add(doc, t, Pt(10), bold=True)
def body(doc, t): add(doc, "    " + t, F9) if t else blank(doc)
def page(doc): doc.add_page_break()


def build_full():
    d = new_doc()

    # ═══ COVER ═══
    for _ in range(12): blank(d)
    add(d, "OpenHarness BugFix Agent V3.0", Pt(18), bold=True, center=True)
    blank(d); blank(d)
    add(d, "系统设计文档", Pt(16), bold=True, center=True)
    blank(d)
    add(d, "多智能体协作自动化代码修复平台", Pt(11), center=True)
    for _ in range(10): blank(d)
    add(d, "2026 年 8 月", Pt(10), center=True)
    page(d)

    # ═══ TOC ═══
    heading(d, "目  录")
    blank(d)
    for line in [
        "第一章  软件概述",
        "    1.1 基本信息       1.2 软件定位       1.3 适用场景",
        "第二章  系统架构设计",
        "    2.1 整体分层架构   2.2 设计理念   2.3 核心模块   2.4 工程组件",
        "第三章  核心功能设计",
        "    3.1 动态路由   3.2 Agent架构   3.3 ReAct循环   3.4 流水线",
        "    3.5 Skills进化   3.6 上下文管理   3.7 人机协同   3.8 MCP服务",
        "第四章  数据处理流程",
        "第五章  接口设计",
        "第六章  安全设计",
        "第七章  技术指标",
        "第八章  部署与运维",
        "第九章  测试与质量保证",
        "第十章  版本历史",
        "第十一章  配置参考",
        "第十二章  术语表",
        "附录    源代码规模与目录结构",
    ]:
        body(d, line)
    page(d)

    # ═══════════════════════════════════════════
    # CHAPTER 1
    # ═══════════════════════════════════════════
    heading(d, "第一章  软件概述"); blank(d)

    sub(d, "1.1 基本信息"); blank(d)
    for t in [
        "软件全称：OpenHarness BugFix 多智能体协作自动化代码修复平台",
        "软件简称：OpenHarness BugFix Agent",
        "软件版本：V3.0",
        "开发语言：Python（后端核心逻辑）、TypeScript（前端界面）、YAML（Agent 配置）",
        "软件类型：人工智能应用软件",
        "开发方式：个人独立开发",
        "开发周期：2026 年 2 月至 2026 年 6 月，历时约 4 个月",
        "源代码行数：总计约 30,000 行（Python 约 26,000 行 + TypeScript 约 1,400 行 + YAML 约 600 行 + 脚本约 1,200 行）",
        "开源地址：https://github.com/shilv520/openharness-bugfix-agent",
        "开源许可证：MIT License",
    ]:
        body(d, t)
    blank(d)

    sub(d, "1.2 软件定位"); blank(d)
    for t in [
        "本软件是一个基于大语言模型（LLM）的多智能体协作自动化代码修复平台。",
        "软件核心思路是将代码修复流程拆解为四个独立环节——代码审查、根因分析、补丁生成、修复验证——",
        "每个环节交由一个独立的 AI Agent 负责执行，Agent 之间以流水线方式协作，最终实现从 Bug 发现到修复验证的全流程自动化。",
        "软件采用 Agent = Model + Harness 的设计理念。Model 层使用大语言模型（DeepSeek）",
        "提供代码推理、分析和补丁生成能力。Harness 层由 15 个以上工程组件构成，",
        "为模型提供记忆管理、上下文隔离、工具调用、安全沙箱、人机协同等完整的基础设施能力。",
        "同一个基础模型，加上 Harness 工程骨架之后，从简单的 API 调用脚本升级为",
        "能够自主规划任务、动态委派子 Agent、管理上下文、自我进化知识体系的完整 Agent 系统。",
        "软件采用模块化设计，各组件通过标准接口协作，支持灵活扩展和二次开发。",
        "新增 Agent 类型仅需添加 YAML 配置文件，无需修改任何核心代码。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "1.3 适用场景"); blank(d)
    for t in [
        "本软件面向软件工程与人工智能交叉领域，主要服务于以下场景：",
        "（1）软件开发团队的日常代码审查自动化——替代或辅助人工 Code Review，提升审查效率和覆盖度。",
        "（2）CI/CD 持续集成流水线中的自动 Bug 检测与修复——在代码合入前自动发现并修复常见缺陷。",
        "（3）遗留代码库的安全漏洞批量排查——对存量代码进行全面的安全扫描和风险标记。",
        "（4）编程教学与培训中的代码质量自动评估——为学生提交的代码提供即时、客观的质量反馈。",
        "（5）企业内部代码规范检查与自动化整改——确保代码库遵循统一的编码规范和最佳实践。",
    ]:
        body(d, t)
    page(d)

    # ═══════════════════════════════════════════
    # CHAPTER 2
    # ═══════════════════════════════════════════
    heading(d, "第二章  系统架构设计"); blank(d)

    sub(d, "2.1 整体分层架构"); blank(d)
    for t in [
        "系统采用四层分层架构设计，自顶向下依次为：",
        "第一层——接入层：由 FastAPI Web 服务器和 React Web 前端构成。",
        "FastAPI 对外提供 RESTful API 接口，支持 JWT Token 认证。",
        "React 前端提供可视化的任务提交、进度查看和结果对比界面。",
        "该层负责接收用户请求、认证鉴权、请求参数校验和响应格式化。",
        "",
        "第二层——编排层：包含动态路由模块、Agent 调度引擎和结果汇总器。",
        "动态路由模块根据用户的任务描述，通过关键词匹配或 LLM 语义分类",
        "自动决定需要调用哪些 Agent 类型及数量，避免简单任务浪费算力。",
        "Agent 调度引擎负责按依赖关系顺序或并行创建 SubAgent 实例。",
        "结果汇总器收集所有 SubAgent 的结构化输出，整合为统一报告。",
        "",
        "第三层——Agent 运行时层：每个 SubAgent 拥有独立的上下文空间和 ReAct 循环。",
        "ReAct 循环包含 Think（推理分析）、Act（工具调用执行）、Observe（观察结果）、",
        "Reflect（反思修正）四个阶段，确保 Agent 具备动态推理和自适应能力。",
        "SubAgent 执行完成后返回结构化 JSON 报告并自动销毁，释放上下文资源。",
        "",
        "第四层——基础设施层：提供向量数据库（ChromaDB）、内存缓存（Redis）、",
        "安全沙箱（Docker）、虚拟文件系统（CompositeBackend）等基础服务。",
        "各组件通过标准接口解耦，可独立替换或升级。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "2.2 核心设计理念：Agent = Model + Harness"); blank(d)
    for t in [
        "本软件的设计核心是一个公式：Agent = Model + Harness。",
        "Model 代表大语言模型层——负责推理、分析、生成等认知任务。",
        "软件默认接入 DeepSeek 大模型，同时兼容 OpenAI 接口规范的其他模型。",
        "Harness 代表工程骨架层——由 15 个以上工程组件构成，",
        "为模型提供记忆能力、工具调用能力、安全隔离能力、Agent 间协作能力和人机协同能力。",
        "两者的关系类似于大脑（Model）和身体（Harness）：",
        "大脑负责思考，身体负责执行、感知和自我保护。",
        "脱离了 Harness 的 Model 只能进行单次问答，无法记住上下文、无法调用外部工具、",
        "无法与其他 Agent 协作、无法确保操作安全。",
        "加上 Harness 之后，Model 升级为完整的 Agent——",
        "能够自主规划任务、动态创建子 Agent、管理长期记忆、自我进化知识体系。",
        "这也是软件命名为 OpenHarness 的原因——开源一套让 LLM 变成 Agent 的工程骨架。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "2.3 四大核心模块"); blank(d)
    for t in [
        "模块一：动态 Agent 路由系统。采用关键词匹配与 LLM 语义分类相结合的双层决策机制。",
        "关键词匹配实现零成本快速路由（约 60-70% 场景命中），模糊描述回退 LLM 分类。",
        "内置依赖补全逻辑确保 Agent 序列完整（修复必须验证，分析必须审查先行）。",
        "经 Benchmark 测试验证，该机制平均节省约 43.6% 的 LLM API 调用量。",
        "",
        "模块二：YAML 驱动动态委派架构。Agent 的定义从 Python 代码中完全解耦，",
        "改用 YAML 配置文件声明（包含 system_prompt、tools、skills、output_schema 等字段）。",
        "AgentRegistry 注册中心启动时自动扫描 config/agents/ 目录加载所有定义。",
        "运行时通过 TaskTool 动态创建 SubAgent 实例，SubAgent 独立上下文执行后销毁。",
        "新增 Agent 类型仅需添加一份 YAML 文件，无需修改任何代码。",
        "",
        "模块三：双层上下文管理。压缩层使用精确 Token 计数器监控上下文窗口使用量，",
        "超限时自动触发 LLM 摘要压缩，将历史消息转存至 ChromaDB 长期记忆库。",
        "隔离层采用 Fork-Execute-Merge 三段式生命周期管理：Fork 从父边界派生子边界并过滤敏感字段，",
        "Execute 在隔离边界内独立运行，Merge 仅回传结构化结论并销毁子边界。",
        "三态继承规则：公开信息全量继承、敏感信息（API Key 等）不可见、中间推理过程随边界销毁。",
        "",
        "模块四：Skills 知识库自我进化系统。四阶段机制实现知识的持续积累和高效利用：",
        "增量同步（自动切块向量化入库）、渐进式披露（仅注摘要，Token 从 ~5000 降至 ~500）、",
        "自主扩展（Agent 发现未知问题时自动创建或更新 Skill）、跨会话持久化（ChromaDB+Redis）。",
    ]:
        body(d, t)
    page(d)

    sub(d, "2.4 15 个以上工程组件详细列表"); blank(d)
    for t in [
        "基础设施层组件：",
        "  1. CompositeBackend——虚拟文件系统，统一管理文件读写、记忆存取、Skill 存储的路径路由。",
        "  2. ContextIsolation——上下文隔离管理器，Fork-Merge-Cleanup 生命周期 + 三态继承规则。",
        "  3. SecuritySandbox——Docker 安全沙箱，网络隔离（--network=none）、只读挂载、资源限额。",
        "  4. SkillLoader——Skills 加载器，自动解析 YAML frontmatter、文本切块、向量嵌入、入库。",
        "  5. SkillSyncMiddleware——Skills 同步中间件，启动时扫描 bundled 目录并同步至 ChromaDB。",
        "",
        "Agent 运行时组件：",
        "  6. AgentRegistry——Agent 注册中心，YAML 驱动自动加载 + 内存索引 + 热加载支持。",
        "  7. SubAgent——子 Agent 运行时，独立上下文 + ReAct 循环（Think-Act-Observe-Reflect）+ 结构化输出。",
        "  8. CommunicationBus——Agent 间通信总线，支持消息传递和上下文共享。",
        "  9. HierarchicalMemory——分层记忆系统，短期对话记忆 + 长期事实记忆（ChromaDB 持久化）。",
        "",
        "编排层组件：",
        "  10. TaskTool——动态委派工具，主 Agent 通过该工具创建和管理子 Agent，支持串行/并行执行。",
        "  11. HITLManager——人机协同管理器，双层中断机制（信息补充请求 + 操作审批确认）。",
        "  12. TaskPersistence——任务持久化引擎，支持 Redis 和文件双后端，实现崩溃恢复与断点续传。",
        "  13. ContextCompressor——上下文压缩器，精确 Token 计数 + 滑动窗口 + LLM 摘要卸载至长期记忆。",
        "  14. SkillsManager——Skills 全生命周期管理器，创建、更新、删除、搜索、版本管理。",
        "  15. SkillRouter——Skills 语义路由器，基于 ChromaDB 向量检索匹配任务最相关的 Skill。",
        "  16. TrajectoryStore——全链路轨迹存储器，记录每一步 Think-Act-Observe 的详细日志。",
        "  17. MCP Server——JSON-RPC 2.0 服务端，兼容 Model Context Protocol 标准，封装 13 种工具。",
    ]:
        body(d, t)
    page(d)

    # ═══════════════════════════════════════════
    # CHAPTER 3
    # ═══════════════════════════════════════════
    heading(d, "第三章  核心功能设计"); blank(d)

    sub(d, "3.1 动态 Agent 路由"); blank(d)
    for t in [
        "传统多 Agent Bug 修复方案普遍采用固定串行管道——不论任务简单还是复杂，",
        "Reviewer、Analyzer、Fixer、Validator 四个 Agent 全部运行一遍，每个 Agent 执行 3 轮 ReAct 循环，",
        "每次请求固定产生约 12 次 LLM 调用。一个简单的空指针检查与一个复杂的并发死锁分析走完全相同的流程，",
        "简单任务浪费了大量算力。",
        "本软件设计了两层路由策略来解决这个问题：",
        "第一层——关键词启发式匹配。软件维护一个可配置的关键词字典（_AVAILABLE_AGENTS），",
        "每个 Agent 类型关联一组触发关键词（如 Reviewer 关联审查、review、check、检测等）。",
        "系统对用户的任务描述进行字符串包含匹配，匹配成功则零成本、零延迟地确定 Agent 组合。",
        "该层可覆盖约 60-70% 的常见任务场景。",
        "第二层——LLM 语义分类。当任务描述中没有匹配到任何关键词时（如模糊描述帮我看看这段代码），",
        "系统自动回退到 LLM 进行一次语义分类调用，由大模型判断用户意图并输出应调用的 Agent 列表。",
        "这一次分类调用的成本远低于不走路由直接执行全流程的成本。",
        "此外，系统还实现了智能依赖补全——修复操作必须后接验证步骤，",
        "分析和修复操作必须先经过代码审查获取 Bug 列表。确保 Agent 序列在逻辑上完整。",
        "经 Benchmark 测试，30 条均衡测试用例下动态路由平均节省 43.6% 的 LLM 调用量。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.2 YAML 驱动 Agent 架构"); blank(d)
    for t in [
        "在旧版本架构中，四种 Agent（Reviewer、Analyzer、Fixer、Validator）分别硬编码为独立的 Python 类。",
        "每个类的 system_prompt、可用工具列表、输出格式等属性直接写在代码中。",
        "当需要新增第五种 Agent 类型时，开发者必须修改 Agent 注册逻辑、调度逻辑、序列化逻辑和测试代码，",
        "涉及至少四个文件的改动，容易遗漏且不利于协作维护。",
        "重构后的架构将 Agent 的定义完全从代码中解耦，改用 YAML 配置文件声明。",
        "每个 Agent 的 YAML 文件包含七个核心字段：",
        "  name：Agent 的唯一标识名称（如 code-reviewer、bug-analyzer），用于注册和路由。",
        "  description：Agent 功能的一句话描述，用于系统日志和前端展示。",
        "  version：配置文件的版本号，支持配置演进和向后兼容。",
        "  tags：标签列表（如 review、bugs、security），用于关键词路由匹配和分类筛选。",
        "  system_prompt：Agent 的系统提示词，详细定义其角色定位、分析步骤和输出要求。",
        "  capabilities：Agent 具备的能力列表，用于主 Agent 评估是否适合委派特定任务。",
        "  tools：Agent 可调用的工具列表（如 read_file、grep_search、glob_search）。",
        "  skills：Agent 关联的领域技能列表（如 code-review、bug-analysis、fix-patterns）。",
        "  output_schema：Agent 输出数据的结构化 JSON Schema 定义，确保下游 Agent 可解析。",
        "AgentRegistry 注册中心在系统启动时自动扫描 config/agents/ 目录，",
        "加载所有 YAML 文件，解析为 AgentDefinition 对象并建立内存索引。",
        "运行时通过 registry.get(agent_name) 即可获取任意 Agent 的完整定义。",
        "新增 Agent 类型仅需在 config/agents/ 下添加一个 YAML 文件，重启服务即可使用，",
        "无需修改任何 Python 代码。同时系统内置了 fallback 硬编码回退定义，",
        "当 YAML 目录缺失或文件损坏时自动启用，确保系统在最差情况下仍可运行。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.3 SubAgent 运行时与 ReAct 循环"); blank(d)
    for t in [
        "SubAgent 是系统中实际执行任务的运行单元。每个 SubAgent 由主 Agent 通过 TaskTool 动态创建，",
        "拥有独立的对话上下文、工具集和记忆空间，不与其他 SubAgent 共享状态。",
        "SubAgent 的核心执行引擎是 ReAct（Reasoning + Acting）循环，包含以下四个阶段：",
        "  Think（推理阶段）：LLM 分析当前任务状态和已有信息，输出 JSON 格式的决策——",
        "    包含分析摘要（analysis）、下一步动作类型（action）、动作参数（action_input）。",
        "    动作类型包括：调用指定工具（tool_name）、观察结果（observe）、完成任务（finalize）。",
        "  Act（行动阶段）：程序解析 LLM 输出的 JSON 决策，根据 action 字段找到对应的 Python 函数，",
        "    传入 action_input 中的参数执行。LLM 本身不执行任何代码——它只输出 JSON 告诉程序该调哪个函数。",
        "  Observe（观察阶段）：工具执行的结果（返回值或错误信息）以 role=tool 的消息格式追加到对话历史，",
        "    供 LLM 在下一轮 Think 阶段参考。",
        "  Reflect（反思阶段）：在 Observe 之后，LLM 评估上一步执行结果是否达到了预期目标。",
        "    如果工具返回错误或结果不符合预期，LLM 可以调整策略方向，避免盲目重试。",
        "SubAgent 最多执行 3 轮 ReAct 迭代（max_iterations=3），防止 LLM 陷入无限循环。",
        "3 轮后无论是否完成，系统强制进入汇总阶段（_synthesize），",
        "LLM 将所有 ReAct 步骤汇总为符合 output_schema 的结构化 JSON 报告。",
        "报告返回给主 Agent 后，SubAgent 实例被销毁，释放上下文窗口和内存资源。",
        "所有 ReAct 步骤的详细轨迹（Think/Act/Observe）异步写入 TrajectoryStore，用于事后审计和分析。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.4 代码审查、分析、修复、验证四阶段流水线"); blank(d)
    for t in [
        "审查阶段（code-reviewer Agent）：对用户提交的源代码进行多维度静态分析，",
        "覆盖六大检查维度——空指针风险（未检查的 Optional 对象、可能为 null 的返回值）、",
        "异常处理缺陷（捕获过于宽泛的异常类型、异常被吞没而未重新抛出或记录、资源未在 finally 中释放）、",
        "线程安全问题（多线程访问的共享可变状态未同步、锁的粒度和顺序不正确）、",
        "边界条件错误（数组索引越界、整数运算溢出、除零错误、空集合操作）、",
        "逻辑错误（条件判断使用了错误的运算符或变量、循环终止条件无法满足）、",
        "性能问题（循环内不必要的对象创建、使用 O(n^2) 算法处理大数据集）。",
        "审查结果输出为结构化 JSON，每个 Bug 包含严重级别（CRITICAL/HIGH/MEDIUM/LOW）、",
        "具体代码位置（文件名和行号）、问题描述和可操作的修复建议。",
        "",
        "分析阶段（bug-analyzer Agent）：对审查阶段发现的每个问题进行深入分析。",
        "第一步判定真伪阳性——确认每个发现是否为真正的 Bug（排除因分析不完整导致的误报）。",
        "第二步按类型分类——空指针、线程安全、逻辑错误、异常处理、边界条件五类。",
        "第三步追溯根因——从表面症状（如某行出现了 NullPointerException）",
        "层层追溯到设计层面的根本原因（如未在接口层明确约定返回值是否可为 null）。",
        "第四步评估影响——该 Bug 对上下游代码路径、数据一致性、系统整体稳定性的潜在影响范围。",
        "第五步推荐方案——提出 1 至 3 个修复方案，从安全性、改动量、副作用风险三个维度进行对比。",
        "",
        "修复阶段（code-fixer Agent）：基于分析结果自动生成 Unified diff 格式的精确代码补丁。",
        "生成过程严格遵守四项修复原则——最小化修改（只改动必要的代码行，不做无关重构）、",
        "风格一致性（保持原有代码的命名规范、缩进风格和注释格式）、",
        "防御性编程（在关键位置添加 null 检查、边界校验和异常处理）、",
        "向后兼容（不改变公开 API 的方法签名和返回值类型，除非 Bug 本身就是 API 设计问题）。",
        "每条补丁附带变更说明，解释每个修改的原因和预期效果，便于人工审核。",
        "",
        "验证阶段（test-validator Agent）：对修复后的代码进行多维度验证。",
        "检查内容包括编译正确性（代码能否通过编译器检查）、",
        "逻辑一致性（修复是否保持了原有的业务逻辑）、",
        "副作用检测（是否引入了新的 Bug 或安全漏洞）、",
        "回归风险评估（修改是否可能影响其他模块的正常运行）。",
        "如果验证未通过，补丁自动打回修复 Agent 重新生成，循环迭代直至修复质量达标。",
        "所有验证结果和迭代记录均保存至 TrajectoryStore，支持事后回溯审计。",
    ]:
        body(d, t)
    page(d)

    sub(d, "3.5 Skills 知识库自我进化系统"); blank(d)
    for t in [
        "Skills 是本软件中一种独特的可复用知识单元。与 Agent（执行角色）和 Tool（操作函数）不同，",
        "Skill 封装的是完成某类任务的知识和方法——包含检测步骤、修复策略、常见误区和参考案例。",
        "例如 null-safety-review Skill 专门针对 Java 空指针问题，",
        "详细列出了空指针的 8 种常见遗漏模式、4 种修复策略及各自的适用场景。",
        "",
        "Skills 系统设计了四个阶段的自我进化机制：",
        "阶段一（增量同步）：新增或更新的 SKILL.md 文件由 SkillLoader 自动处理——",
        "解析 YAML frontmatter 提取元数据（名称、描述、标签、版本、作用域）、",
        "正文按段落切块后通过嵌入模型生成向量、向量和元数据一同存入 ChromaDB collection、",
        "同时 Redis 缓存 frontmatter 信息以加速列表查询。增量同步意味着新增 Skill 不需要重建整个向量库。",
        "阶段二（渐进式披露）：这是 Token 节省的核心机制。传统的做法是将所有 Skill 全文注入 System Prompt，",
        "假设有 4 个 Skill 文件，每个约 1,250 token，全量注入总计约 5,000 token 常驻上下文。",
        "渐进式披露改为两层加载——启动时 SkillRouter 根据任务描述做语义匹配（ChromaDB 向量检索），",
        "只将匹配到的 Skill 的 800 字符摘要注入 Prompt（约 400-500 token），",
        "末尾标记完整内容可通过 load_skill 工具获取。Agent 在 ReAct 循环中发现摘要不够用时，",
        "主动调用 load_skill(skill_name) 从 ChromaDB 检索完整 Skill 正文。",
        "该机制将 Token 消耗从约 5,000 降至约 500，节省约 90%。",
        "800 字符这个阈值是经过实验确定的——太短则 Agent 频繁调用 load_skill 增加额外调用，",
        "太长则节约效果不明显，800 字符是信息量与调用次数之间的最优平衡点。",
        "阶段三（Agent 自主扩展）：Agent 在排查过程中遇到现有 Skill 覆盖不了的新问题模式时，",
        "系统不会直接失败或给出低质量答案。Agent 在 ReAct 循环中调用 recommend_skill_action 工具，",
        "系统分析问题描述后返回建议——创建全新 Skill 或更新扩展现有 Skill。",
        "Agent 随后调用 create_skill 或 update_skill 工具自动生成格式化的 SKILL.md 文件。",
        "新文件经 SkillLoader 自动向量化后立即入库，即刻可供所有 Agent 检索使用。",
        "阶段四（跨会话持久化）：ChromaDB 将向量和元数据持久化到磁盘，服务重启不丢失。",
        "Redis 对高频 Skill 做热缓存，list、search、load 操作优先查 Redis，命中则直接返回避免磁盘 I/O。",
        "Agent A 在 Session 1 中创建一个新 Skill，Session 2 的 Agent B 通过语义搜索可以立刻检索并使用。",
        "知识不再依赖人工手动维护，系统知识随着使用次数的增加而持续丰富，实现真正的自我进化。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.6 上下文智能管理"); blank(d)
    for t in [
        "多 Agent 系统同时面临两个上下文相关的问题：窗口溢出和信息污染。",
        "窗口溢出——多轮对话加上工具返回结果和 Skill 注入，总 Token 数持续膨胀，",
        "超过模型上下文上限时 LLM API 直接拒绝请求或截断早期信息。",
        "信息污染——多个 SubAgent 并行或串行运行时，Agent A 处理的敏感代码或数据",
        "不应被 Agent B 看到，但在传统的共享上下文架构中，所有 Agent 共用同一个对话历史。",
        "",
        "压缩层（ContextCompressor）解决窗口溢出：",
        "使用精确的 Token 计数器（基于 tiktoken 分词器的 GPT BPE 算法）而非字符数估算。",
        "当对话历史 Token 数接近预设阈值（默认 6,000 token）时，",
        "自动触发 LLM 对最早的对话段落进行摘要压缩——将几 KB 的对话历史压缩为 200 字以内的关键信息摘要。",
        "摘要保留在当前上下文窗口，原始消息转存至 ChromaDB 长期记忆库。",
        "如果 LLM 在后续推理中发现摘要不够用，可以通过工具从 ChromaDB 检索回完整的原始记录。",
        "核心设计原则是摘要在前、完整在侧、用时再取——不是删除信息，而是降级存储。",
        "",
        "隔离层（ContextIsolation）解决信息污染：",
        "采用三段式生命周期——Fork（从父上下文边界派生子边界，复制公开上下文并过滤敏感字段）、",
        "Execute（子 Agent 在隔离边界内独立运行，其所有对话和工具调用仅在子边界内可见）、",
        "Merge（子 Agent 执行完成后，仅将符合 output_schema 的结构化结论合并回父边界，",
        "私有上下文、中间推理过程、敏感数据随子边界的销毁而彻底清除）。",
        "三态继承规则——公开信息（代码片段、Bug 描述、技术栈）全量继承到子边界，",
        "敏感信息（API Key、用户凭证、内部路径）Fork 阶段打码或过滤后不可见，",
        "中间过程（ReAct 每一步的详细推理）留在子边界不合并。",
        "这一机制确保每个 SubAgent 仅能获取完成其任务所需的最小数据集，",
        "且敏感数据不会在 Agent 之间意外泄露。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.7 人机协同安全机制"); blank(d)
    for t in [
        "软件实现了双层 HITL（Human-in-the-Loop）人机协同机制，确保关键决策不脱离人工监督：",
        "第一层（信息补充请求）：当 Agent 在执行过程中发现缺少必要的输入信息时——",
        "例如代码文件路径不完整、测试用例缺失、需要用户确认某个假设——",
        "Agent 主动中断执行流程，通过 HITLManager 向用户发起补充请求。",
        "用户补充信息后，Agent 从中断点恢复执行，而非重新开始。",
        "第二层（操作审批确认）：在对文件系统执行写入操作、执行 Shell 命令、",
        "调用外部 API 发送数据等高风险动作之前，Agent 暂停执行并生成审批请求——",
        "包含操作类型、目标路径、预期结果和风险评估。",
        "请求通过 HITLManager 通知用户，等待用户做出批准或拒绝的决策。",
        "安全策略采用默认拒绝原则——如果审批请求在超时时间（默认 5 分钟）内未收到用户响应，",
        "系统自动拒绝执行，安全优先于效率。",
        "所有审批操作均记录完整的时间戳、审批人、决策内容和操作结果，",
        "形成可审计的决策日志，满足企业合规审计要求。",
        "如果系统运行在无人值守的自动化环境中，可以通过配置将审批策略切换为自动批准模式，",
        "但系统会记录警告日志并在每次自动批准时生成审计记录。",
    ]:
        body(d, t)
    blank(d)

    sub(d, "3.8 MCP 标准化工具服务"); blank(d)
    for t in [
        "软件内置了符合 Model Context Protocol（MCP）标准的 JSON-RPC 2.0 服务端（mcp_server.py）。",
        "MCP 是由 Anthropic 提出的大模型工具调用标准化协议，定义了一套统一的接口规范，",
        "使得任何兼容 MCP 的 AI 客户端（如 Claude Desktop、Cursor、自定义 Agent 等）",
        "都能够以标准方式发现和调用本软件提供的工具能力。",
        "服务端注册了 13 种工具——包括代码分析（analyze_code）、补丁生成（generate_patch）、",
        "测试执行（run_test）、数据集查询（query_defects4j）、完整修复流程（full_bugfix）、",
        "以及 8 种 Skill 管理工具（list_skills、load_skill、search_skills、",
        "download_skill、create_skill、update_skill、recommend_skill_action、assign_skill）。",
        "每个工具都有完整的输入参数 Schema（JSON Schema 格式）和输出描述。",
        "MCP Server 和内部 SubAgent 调用共享同一份工具实现代码——",
        "确保了外部客户端通过 MCP 调用和内部 Agent 通过 ReAct 循环调用的能力完全一致。",
        "这种设计消除了外部接口和内部实现之间的能力不对等问题。",
    ]:
        body(d, t)
    page(d)

    # ═══════════════════════════════════════════
    # CHAPTERS 4-12 (condensed but still substantive)
    # ═══════════════════════════════════════════
    heading(d, "第四章  数据处理流程"); blank(d)
    sub(d, "4.1 整体数据流"); blank(d)
    for t in [
        "系统中一条完整的用户请求经过以下数据流转路径：",
        "（1）用户通过 Web 前端或 API 提交代码和任务描述。",
        "（2）路由层（keyword matching + LLM fallback）将任务描述转换为 Agent 执行计划。",
        "（3）SkillRouter 对每个 Agent 做语义检索，返回匹配的 Skill 摘要列表。",
        "（4）SubAgent 依次（或并行）启动，每个 SubAgent Fork 独立上下文边界。",
        "（5）SubAgent 内部执行 ReAct 循环（Think→Act→Observe→Reflect），最多 3 轮。",
        "（6）每个 SubAgent 完成后 Merge 结构化结论回父边界，私有上下文随子边界销毁。",
        "（7）前一个 SubAgent 的报告自动注入下一个 SubAgent 的 context 中，实现上下文接力。",
        "（8）ContextCompressor 全程监控 Token 消耗，超限时触发摘要压缩转存。",
        "（9）所有 SubAgent 执行完毕，汇总结果生成 BugTaskResponse 返回给用户。",
        "（10）TaskPersistence 保存最终状态，TrajectoryStore 保存全链路轨迹，Memory 记录关键事实。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "4.2 数据安全设计"); blank(d)
    for t in [
        "上下文隔离确保 Agent 间数据不泄露——每个 SubAgent 仅获取最小必要数据集。",
        "Docker 安全沙箱对高风险代码执行提供操作系统级隔离——网络不可用、文件系统只读、资源限额。",
        "HITL 审批机制确保关键写操作经过人工确认。",
        "TrajectoryStore 记录全链路操作日志，支持审计回溯。",
        "JWT Token 认证保护 API 接口，防止未授权访问。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第五章  接口设计"); blank(d)
    sub(d, "5.1 接口概览"); blank(d)
    for t in [
        "软件通过 FastAPI 框架对外提供 RESTful API 服务，所有接口采用 JSON 格式进行数据交换。",
        "认证方式为 JWT Bearer Token——用户先通过登录接口获取 Token，后续请求在 HTTP 头中携带。",
        "API 基础路径为 http://host:port/api，Swagger 在线文档地址为 http://host:port/docs。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "5.2 主要接口列表"); blank(d)
    for t in [
        "代码修复类：POST /api/bugfix（提交修复任务）、POST /api/bugfix/analyze（仅分析）、",
        "POST /api/bugfix/fix（仅生成补丁）、POST /api/bugfix/validate（仅验证修复）。",
        "Skill 管理类：GET /api/skills（列出 Skill）、GET /api/skills/{name}（获取详情）、",
        "POST /api/skills（创建）、PUT /api/skills/{name}（更新）、DELETE /api/skills/{name}（删除）、",
        "POST /api/skills/search（语义搜索）。",
        "会话管理类：POST /api/sessions（创建会话）、GET /api/sessions/{id}（获取状态）、",
        "GET /api/sessions/{id}/history（获取历史）、DELETE /api/sessions/{id}（删除会话）。",
        "系统类：GET /api/health（健康检查）、GET /api/agents（列出 Agent 类型）、GET /api/stats（运行统计）。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第六章  安全设计"); blank(d)
    sub(d, "6.1 安全设计原则"); blank(d)
    for t in [
        "最小权限原则：每个 Agent 仅能访问完成当前任务所需的最小数据集。",
        "纵深防御原则：上下文隔离（应用层）+ Docker 沙箱（系统层）+ 人工审批（业务层）三重防护。",
        "审计完备原则：所有关键操作（审批、文件写入、命令执行）均记录完整的时间戳、操作人和决策结果。",
        "默认拒绝原则：审批超时或系统无法判定操作风险时，默认拒绝执行，安全优先于效率。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "6.2 具体安全措施"); blank(d)
    for t in [
        "API 认证：JWT Token 认证机制，Token 过期后需重新登录获取。",
        "上下文隔离：Fork 时自动过滤 context 字典中的 api_key、user_info、internal_path 等敏感键。",
        "Docker 沙箱：容器以 --network=none 启动，完全隔离外部网络。文件系统以只读模式 bind-mount。",
        "设置 CPU 和内存使用上限防止资源耗尽攻击。Docker 不可用时自动降级为本地执行。",
        "HITL 审批：文件写入、Shell 命令执行、外部 HTTP 请求在审批通过前不会实际发出。",
        "轨迹审计：TrajectoryStore 记录每个 Agent 的每一步 Think/Act/Observe 详情，保留完整的决策链路。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第七章  技术指标"); blank(d)
    sub(d, "7.1 性能指标"); blank(d)
    for t in [
        "单次简单代码审查（1 个 Agent）平均耗时：3-5 秒（含 LLM API 网络延迟）。",
        "完整四 Agent 修复流程平均耗时：15-30 秒（取决于 LLM API 响应速度和 Agent 迭代次数）。",
        "动态路由 LLM 调用节省率：约 43.6%（基于 30 条均衡测试集和 100 条大规模模拟验证）。",
        "渐进式披露 Token 节省率：约 90%（4 个 Skill 全量注入约 5,000 token，摘要注入约 500 token）。",
        "SubAgent 最大并发数：取决于硬件配置，建议 4-8 个并行运行。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "7.2 兼容性指标"); blank(d)
    for t in [
        "支持编程语言：Java、Python（可通过新增 YAML 和 Skill 扩展至其他语言）。",
        "支持大语言模型：DeepSeek（默认），兼容所有 OpenAI API 格式的模型服务。",
        "支持通信协议：MCP（Model Context Protocol，JSON-RPC 2.0）、REST API（HTTP/JSON）。",
        "支持存储后端：ChromaDB（向量存储）、Redis（缓存和会话）、本地文件系统（持久化备份）。",
        "支持操作系统：Linux（Ubuntu 20.04+）、Windows 10+、macOS 12+。",
        "部署方式：Docker Compose 一键部署，或手动安装依赖后启动。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第八章  部署与运维"); blank(d)
    sub(d, "8.1 部署方式"); blank(d)
    for t in [
        "方式一（推荐）：Docker Compose 一键部署。docker-compose up -d 即可启动全部服务组件，",
        "包括 FastAPI 应用、Redis 缓存、ChromaDB 向量库。无需手动配置中间件。",
        "方式二：手动部署。先安装 Python 3.10+、Redis、Node.js 18+，",
        "然后 pip install -r requirements.txt，配置 .env 文件，",
        "最后 uvicorn server:app --host 0.0.0.0 --port 8000 启动。",
        "方式三：MCP 独立包部署。pip install openharness-bugfix-mcp 后，",
        "通过 openharness-bugfix-mcp --stdio 启动 MCP 服务端，供外部 AI 客户端调用。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "8.2 配置管理"); blank(d)
    for t in [
        "所有可配置项集中在一个 .env 文件中，包括 DEEPSEEK_API_KEY（API 密钥）、",
        "DEEPSEEK_BASE_URL（API 地址）、REDIS_URL（Redis 连接）、",
        "CHROMA_PERSIST_DIR（ChromaDB 数据目录）、JWT_SECRET_KEY（JWT 签名密钥）、",
        "ADMIN_PASSWORD（管理员密码）、MAX_ITERATIONS（ReAct 最大迭代次数）、",
        "MAX_CONTEXT_TOKENS（上下文 Token 阈值）。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "8.3 健康检查与日志"); blank(d)
    for t in [
        "GET /api/health 返回所有组件的运行状态（Redis、ChromaDB、Agent Registry、Skill Manager）。",
        "日志系统使用 Python logging 模块，按模块分级（agent.delegation、graph、server 等），",
        "支持通过环境变量配置日志级别（DEBUG/INFO/WARNING/ERROR）。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第九章  测试与质量保证"); blank(d)
    sub(d, "9.1 测试策略"); blank(d)
    for t in [
        "单元测试：使用 pytest 框架对核心模块（Agent 定义加载、工具注册、上下文隔离、Token 计数等）",
        "编写独立的单元测试用例，确保每个模块的正确性和边界条件处理。",
        "集成测试：通过完整的四 Agent 流水线端到端测试，使用固定输入验证输出的一致性和正确性。",
        "Benchmark 测试：两套测试方案——模拟测试（benchmark_dynamic_planning.py，30 条均衡测试集 +",
        "100 条按真实场景比例分布的大规模模拟）和真实 LLM 测试（benchmark_real_llm.py，",
        "通过 Monkey-Patch 拦截 SubAgent._call_llm 统计真实 API 调用次数和 Token 消耗）。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "9.2 Benchmark 指标"); blank(d)
    for t in [
        "测试覆盖五类场景——仅审查、审查+分析、修复（审查+修复+验证）、全流程（4 Agent）、模糊描述。",
        "大规模模拟按真实场景分布：40% 仅需审查、10% 需分析、35% 需修复、15% 需全流程。",
        "核心指标：LLM 调用次数、Token 消耗量、端到端耗时、路由准确率。",
        "测试条件：random.seed(42) 保证可复现，单次 LLM 调用估算 3,000 token。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第十章  版本历史"); blank(d)
    for t in [
        "V1.0（2026 年 2 月）：初始版本。实现基本的四 Agent 串行管道，",
        "Reviewer → Analyzer → Fixer → Validator 固定顺序执行。",
        "采用 LangGraph 框架编排 Agent 协作流程。支持 Java 代码的空指针 Bug 检测。",
        "Agent 类型硬编码为 Python 类，新增 Agent 需修改多处代码。",
        "",
        "V2.0（2026 年 3 月）：架构重构版本。Agent 定义从硬编码改为 YAML 配置文件驱动。",
        "实现 AgentRegistry 注册中心和 SubAgent 运行时（独立上下文 + ReAct 循环）。",
        "引入双层上下文管理：ContextCompressor（压缩层）+ ContextIsolation（隔离层）。",
        "实现 Skills 增量同步（自动向量化入库）和渐进式披露（Token 节省约 90%）。",
        "",
        "V3.0（2026 年 5-6 月）：当前版本。实现动态 Agent 路由（关键词 + LLM 双层决策）。",
        "添加完整 HITL 人机协同机制（双层中断 + 超时默认拒绝）。",
        "添加 MCP JSON-RPC 2.0 标准化工具服务（13 种工具）。",
        "添加 ChromaDB + Redis 双层存储（持久化 + 热缓存）。",
        "添加 Docker 安全沙箱（网络隔离 + 资源限制）。",
        "添加 Skills 自主扩展能力（Agent 自动创建/更新 Skill）。",
        "添加 TaskPersistence 任务持久化（崩溃恢复 + 断点续传）。",
        "添加 TrajectoryStore 全链路轨迹追踪（审计和调试）。",
        "添加 React Web 前端可视化界面。",
        "支持 Docker Compose 一键部署。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第十一章  配置参考"); blank(d)
    sub(d, "11.1 Agent YAML 配置示例"); blank(d)
    for t in [
        "以下是 code-reviewer Agent 的 YAML 配置文件示例（config/agents/code-reviewer.yaml）：",
        "  name: code-reviewer",
        "  description: 代码审查专家——识别潜在Bug、安全漏洞、代码质量问题",
        "  version: \"2.0.0\"",
        "  tags: [review, bugs, security, quality]",
        "  system_prompt: |",
        "    你是一位资深代码审查专家。审查维度包括空指针风险、异常处理、线程安全、",
        "    边界条件、逻辑错误、性能问题。输出每个发现的严重级别、行号、描述和修复建议。",
        "  capabilities: [静态代码分析, Bug模式识别, 安全漏洞检测, 代码质量评估]",
        "  tools: [read_file, grep_search, glob_search]",
        "  skills: [code-review]",
        "  output_schema:",
        "    bug_candidates: {type: array, description: 发现的潜在Bug列表}",
        "    severity: {type: string, description: 整体严重级别}",
        "    summary: {type: string, description: 审查摘要}",
        "新增 Agent 仅需创建类似 YAML 文件并放入 config/agents/ 目录即可。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "11.2 Skill 文件格式"); blank(d)
    for t in [
        "每个 Skill 是一个 Markdown 文件，以 YAML frontmatter 开头，后跟正文内容：",
        "  ---",
        "  name: null-safety-review",
        "  description: 空指针安全检查指南",
        "  tags: [java, null, safety, review]",
        "  version: \"1.0\"",
        "  scope: global",
        "  ---",
        "  # 检测步骤",
        "  1. 检查所有引用类型变量的初始化状态",
        "  2. 验证所有方法返回值是否可能为 null",
        "  3. 确认 Optional 类型的正确使用方式",
        "  # 修复建议",
        "  - 添加 null 检查守卫",
        "  - 使用 Objects.requireNonNull() 进行前置校验",
        "  - 考虑使用 Optional 替代 null 返回值",
        "Skill 文件存放在 agent/skills/bundled/ 目录下，系统启动时自动同步至 ChromaDB。",
    ]:
        body(d, t)
    page(d)

    heading(d, "第十二章  术语表"); blank(d)
    for t in [
        "Agent（智能体）：具备独立推理和行动能力的 AI 单元，由 LLM 驱动，通过 ReAct 循环执行任务。",
        "ReAct（推理与行动循环）：Reasoning + Acting，Agent 在 Think-Act-Observe-Reflect 四阶段间交替的执行模式。",
        "SubAgent（子 Agent）：由主 Agent 通过 TaskTool 动态创建的临时 Agent，独立上下文执行，完成后销毁。",
        "Harness（工程骨架）：为 LLM 提供记忆、工具、安全、协作等能力的 15+ 工程组件的集合。",
        "Model（模型层）：大语言模型，负责推理、分析和生成等认知任务。",
        "Skill（技能）：可复用的领域知识包，Markdown 格式封装检测步骤、修复策略和参考案例。",
        "HITL（人机协同）：Human-in-the-Loop，关键操作保留人工审批的机制。",
        "MCP（模型上下文协议）：Model Context Protocol，大模型工具调用的标准化通信协议（JSON-RPC 2.0）。",
        "YAML：一种人类可读的数据序列化语言，本软件用于 Agent 配置定义。",
        "ChromaDB：开源向量数据库，用于 Skill 的语义检索和历史摘要的长期存储。",
        "Redis：开源内存数据库，用于会话状态缓存和 Skill 热数据加速。",
        "Docker：容器化平台，用于服务部署的一致性保障和代码执行的安全沙箱隔离。",
        "Token：大语言模型处理文本的最小语义单元，约等于 0.75 个英文单词或 0.5 个中文字。",
        "Embedding（向量嵌入）：将文本转换为高维向量表示，用于语义相似度计算和检索。",
        "REST API：基于 HTTP 协议的表述性状态转移（Representational State Transfer）接口设计风格。",
        "JSON-RPC：以 JSON 为编码格式的远程过程调用（Remote Procedure Call）协议。",
        "Unified diff：一种标准的代码差异表示格式，可被 git apply 和 patch 命令直接使用。",
        "Frontmatter：Markdown 文件开头的 YAML 格式元数据块，用于存储结构化信息。",
        "渐进式披露：仅注入内容摘要而非全文，按需加载完整内容的策略，用于优化 Token 消耗。",
        "上下文隔离：通过 Fork-Merge-Cleanup 三段式生命周期确保 Agent 间数据不互相泄露的安全机制。",
    ]:
        body(d, t)
    page(d)

    heading(d, "附录  源代码规模与目录结构"); blank(d)
    sub(d, "A.1 源代码规模"); blank(d)
    for t in [
        "后端核心逻辑：Python 语言，75 个模块文件，约 26,000 行代码。",
        "前端交互界面：TypeScript 语言，18 个组件文件，约 1,400 行代码。",
        "Agent 角色定义：YAML 语言，12 个配置文件，约 600 行。",
        "部署脚本与配置：Docker / Shell / Python 脚本，25 个文件，约 1,200 行。",
        "总计约 30,000 行源代码，文件总数约 130 个。",
    ]:
        body(d, t)
    blank(d)
    sub(d, "A.2 项目目录结构"); blank(d)
    for t in [
        "openharness-bugfix-agent/",
        "├── agent/                    # Agent 核心模块目录",
        "│   ├── backends/            # 虚拟文件系统（Composite/Local/Memory/Skills 四种后端）",
        "│   ├── delegation/          # 动态委派子系统（Agent定义/注册中心/SubAgent/TaskTool）",
        "│   ├── sandbox/            # 安全沙箱（Docker 容器隔离执行）",
        "│   └── skills/             # Skills 系统（加载器/管理器/路由器/持久化/渐进式披露）",
        "├── config/agents/          # Agent YAML 配置文件目录（4 种 Agent）",
        "├── graph/                  # LangGraph 有向图编排模块",
        "├── mcp_server/             # MCP JSON-RPC 2.0 服务端",
        "├── frontend/               # React Web 前端（Vite 构建）",
        "│   └── src/               # 前端源代码（组件/页面/路由）",
        "├── docker/                 # Docker 部署相关配置",
        "│   └── api/               # FastAPI 服务 Docker 镜像",
        "├── scripts/                # 工具脚本（Benchmark/Demo/生成）",
        "├── server.py               # FastAPI 主服务入口（12 个 REST 端点）",
        "├── requirements.txt        # Python 依赖清单",
        "├── pyproject.toml          # 项目元数据与 MCP 包定义",
        "├── docker-compose.yml      # Docker Compose 一键部署配置",
        "└── README.md               # 项目说明文档",
    ]:
        body(d, t)

    # ═══ ADD ALL PROJECT .md FILES AS APPENDICES ═══
    md_files = []
    for root, dirs, filenames in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", ".claude", "node_modules", "dist", "软著材料")]
        for f in sorted(filenames):
            if f.endswith(".md") and "面试" not in f and "简历" not in f and "HR" not in f and "INTERVIEW" not in f:
                md_files.append(os.path.join(root, f))

    appendix_label = "B"
    for md_path in md_files:
        rel = os.path.relpath(md_path, ROOT)
        # Skip tiny files
        try:
            size = os.path.getsize(md_path)
            if size < 500:
                continue
        except:
            continue

        page(d)
        heading(d, f"附录 {appendix_label}  {rel}"); blank(d)
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.rstrip("\n").rstrip("\r")
                    # Convert markdown headings to Word headings
                    if s.startswith("### "):
                        sub(d, s[4:])
                    elif s.startswith("## "):
                        add(d, s[3:], Pt(12), bold=True)
                    elif s.startswith("# "):
                        heading(d, s[2:])
                    elif s.startswith("```"):
                        pass  # skip code block markers
                    elif s.startswith("- ") or s.startswith("* "):
                        body(d, "  • " + s[2:])
                    elif s.startswith("|"):
                        body(d, s)  # table rows as-is
                    else:
                        body(d, s)
        except:
            pass
        # Increment label: B, C, D, ... Z, AA, AB...
        if len(appendix_label) == 1:
            if appendix_label == "Z":
                appendix_label = "AA"
            else:
                appendix_label = chr(ord(appendix_label) + 1)
        else:
            appendix_label = chr(ord(appendix_label[0]) + 1) + appendix_label[1]

    return d


def add_cover_toc(doc):
    """Add cover page + table of contents with proper page breaks."""
    for _ in range(8): blank(doc)
    add(doc, "OpenHarness BugFix Agent V3.0", Pt(18), bold=True, center=True)
    for _ in range(5): blank(doc)
    add(doc, "系统设计文档", Pt(16), bold=True, center=True)
    blank(doc)
    add(doc, "多智能体协作自动化代码修复平台", Pt(11), center=True)
    for _ in range(8): blank(doc)
    add(doc, "2026 年 8 月", Pt(10), center=True)
    doc.add_page_break()
    # TOC
    add(doc, "目  录", Pt(13), bold=True)
    blank(doc); blank(doc)
    for line in [
        "第一章  软件概述",
        "第二章  系统架构设计",
        "第三章  核心功能设计",
        "第四章  数据处理流程",
        "第五章  接口设计",
        "第六章  安全设计",
        "第七章  技术指标",
        "第八章  部署与运维",
        "第九章  测试与质量保证",
        "第十章  版本历史",
        "第十一章  配置参考",
        "第十二章  术语表",
        "附录",
    ]:
        add(doc, "    " + line, Pt(9))
    doc.add_page_break()


def main():
    d = build_full()

    # Count total paragraphs
    total_paras = len(d.paragraphs)
    print(f"Total paragraphs: {total_paras}")

    # Save full version
    full_path = os.path.join(OUT_DIR, "系统设计文档_完整版.docx")
    d.save(full_path)
    print(f"[完整版] 系统设计文档_完整版.docx ({total_paras} paragraphs)")

    # ~45 paragraphs per page at 9pt, so 30 pages ≈ 1350 paragraphs
    PER_PAGE = 45
    PAGES = 30
    chunk = PER_PAGE * PAGES  # ~1350 paragraphs per 30-page block

    # 前30页: first ~1350 paragraphs, with cover + TOC
    d1 = new_doc()
    add_cover_toc(d1)
    for i, para in enumerate(d.paragraphs):
        if i >= chunk:
            break
        copy_para(d1, para)
    sp1 = os.path.join(OUT_DIR, "系统设计文档_前30页_v3.docx")
    d1.save(sp1)
    print(f"[前30页] {sp1}")

    # 后30页: last ~1350 paragraphs, with cover + TOC
    start = max(0, total_paras - chunk)
    d2 = new_doc()
    add_cover_toc(d2)
    for i, para in enumerate(d.paragraphs):
        if i < start:
            continue
        copy_para(d2, para)
    sp2 = os.path.join(OUT_DIR, "系统设计文档_后30页_v4.docx")
    d2.save(sp2)
    print(f"[后30页] {sp2}")

    print("\nDone! Open in Word → Save As PDF.")


def copy_para(dest_doc, src_para):
    """Copy a paragraph from source doc to dest doc, preserving formatting."""
    p = dest_doc.add_paragraph()
    p.paragraph_format.space_before = src_para.paragraph_format.space_before
    p.paragraph_format.space_after = src_para.paragraph_format.space_after
    p.paragraph_format.line_spacing = src_para.paragraph_format.line_spacing
    p.alignment = src_para.alignment
    for run in src_para.runs:
        r = p.add_run(run.text)
        if run.font.size:
            r.font.size = run.font.size
        if run.font.bold is not None:
            r.font.bold = run.font.bold
        if run.font.name:
            r.font.name = run.font.name
            r._element.rPr.rFonts.set(qn("w:eastAsia"), run.font.name)
            r._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
            r._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)


if __name__ == "__main__":
    main()


if __name__ == "__main__":
    main()
