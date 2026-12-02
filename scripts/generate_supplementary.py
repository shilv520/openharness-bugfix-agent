"""Generate 其他相关证明材料 docx — 软著申请辅助材料"""
import os
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "软著材料")
FONT_SIZE = Pt(9)
FONT_EN = "Times New Roman"
FONT_CN = "DengXian"


def p(doc, text="", size=FONT_SIZE, bold=False, center=False, indent=0):
    para = doc.add_paragraph()
    para.paragraph_format.space_before = Pt(2)
    para.paragraph_format.space_after = Pt(2)
    para.paragraph_format.line_spacing = 1.5
    if indent:
        para.paragraph_format.first_line_indent = Cm(0.8)
    if center:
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


def main():
    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.5)
        s.bottom_margin = Cm(2.5)
        s.left_margin = Cm(3.0)
        s.right_margin = Cm(2.5)

    # ═══ 封面 ═══
    p(doc, "", Pt(9)); p(doc, "", Pt(9)); p(doc, "", Pt(9))
    p(doc, "计算机软件著作权登记", Pt(18), bold=True, center=True)
    p(doc, "其他相关证明材料", Pt(16), bold=True, center=True)
    p(doc, "", Pt(9)); p(doc, "", Pt(9)); p(doc, "", Pt(9))
    p(doc, "软件名称：OpenHarness BugFix Agent V3.0", Pt(11), center=True)
    p(doc, "申请人  ：个人独立开发", Pt(11), center=True)
    p(doc, "提交日期：2026 年 8 月", Pt(11), center=True)
    doc.add_page_break()

    # ═══ 一、软件原创声明 ═══
    p(doc, "一、软件原创声明", Pt(11), bold=True)
    p(doc, "")
    p(doc, "本人郑重声明：", indent=True)
    p(doc, "1. 本软件（OpenHarness BugFix Agent V3.0）系本人独立设计、开发完成的原创作品，", indent=True)
    p(doc, "   未抄袭、剽窃他人代码或设计。", indent=True)
    p(doc, "2. 本软件的开发未使用任何第三方的非开源或受版权保护的代码、算法及技术方案。", indent=True)
    p(doc, "   所使用的开源组件（FastAPI、LangGraph、ChromaDB、Redis、React 等）", indent=True)
    p(doc, "   均遵守其对应的开源许可证（MIT、Apache 2.0、BSD 等）。", indent=True)
    p(doc, "3. 本软件不涉及职务开发，未使用任何单位的设备、资金或技术资料，", indent=True)
    p(doc, "   开发过程完全在个人时间和个人设备上完成。", indent=True)
    p(doc, "4. 如因版权问题产生纠纷，本人愿承担全部法律责任。", indent=True)
    p(doc, "")
    p(doc, "")
    p(doc, "声明人（签字）：______________", indent=True)
    p(doc, "")
    p(doc, "日期：2026 年    月    日", indent=True)
    doc.add_page_break()

    # ═══ 二、软件基本信息 ═══
    p(doc, "二、软件基本信息", Pt(11), bold=True)
    p(doc, "")

    info = [
        ("软件全称", "OpenHarness BugFix 多智能体协作自动化代码修复平台"),
        ("软件简称", "OpenHarness BugFix Agent"),
        ("版本号", "V3.0"),
        ("软件类型", "人工智能应用软件"),
        ("开发完成日期", "2026 年 6 月"),
        ("首次发表日期", "2026 年 6 月（GitHub 开源）"),
        ("开发方式", "独立开发"),
        ("权利取得方式", "原始取得"),
        ("权利范围", "全部权利"),
        ("编程语言", "Python（后端）、TypeScript（前端）、YAML（配置）"),
        ("源代码行数", "约 30,000 行"),
        ("开发硬件环境", "Intel Core i7 处理器、32GB 内存、RTX 3060 显卡、512GB SSD"),
        ("运行硬件环境", "CPU 双核以上、内存 8GB 以上、硬盘 50GB 以上"),
        ("运行操作系统", "Linux / Windows / macOS"),
        ("支撑软件", "Python 3.10、Redis、ChromaDB、Docker、Node.js"),
    ]

    for label, value in info:
        p(doc, f"{label}：{value}", indent=True)

    doc.add_page_break()

    # ═══ 三、软件功能与技术特点 ═══
    p(doc, "三、软件功能概述", Pt(11), bold=True)
    p(doc, "")

    funcs = [
        "1. 多智能体动态委派与调度：内置四种专业 Agent，根据任务描述自动匹配 Agent 组合，",
        "   关键词匹配实现零成本路由，模糊描述回退大模型分类，平均节省 43.6% 大模型调用。",
        "2. 代码自动审查：覆盖空指针、异常处理、线程安全、边界条件、逻辑错误、",
        "   性能问题六大维度，输出含严重级别和行号的结构化报告。",
        "3. Bug 根因分析：判定真伪阳性，追溯根本原因，评估影响范围，对比修复方案。",
        "4. 自动补丁生成：生成 Unified diff 格式补丁，遵循最小化修改、风格一致、",
        "   防御性编程、向后兼容四项原则。",
        "5. 修复验证：检查编译、逻辑一致性、副作用，验证不通过自动打回重生成。",
        "6. Skills 知识库：四阶段自我进化机制，渐进式披露将 Token 消耗降低约 90%。",
        "7. 上下文智能管理：压缩层防窗口溢出，隔离层防 Agent 间信息污染。",
        "8. 人机协同：双层人工介入，关键操作审批执行，超时默认拒绝。",
        "9. MCP 标准化服务：JSON-RPC 2.0 服务端，封装 13 种标准工具接口。",
        "10. Web 可视化界面：基于 React 的前端，支持任务提交、进度查看、结果对比。",
    ]
    for f in funcs:
        p(doc, f, indent=True)

    p(doc, "")
    p(doc, "四、技术特点", Pt(11), bold=True)
    p(doc, "")
    p(doc, "基于 Agent = Model + Harness 架构理念，将大语言模型推理能力与工程骨架（动态", indent=True)
    p(doc, "路由、上下文隔离、知识进化、人机协同）深度集成。YAML 驱动 Agent 零代码扩展。", indent=True)
    p(doc, "双层路由平均节省 43.6% 大模型调用。渐进式技能披露降低约 90% Token 消耗。", indent=True)

    doc.add_page_break()

    # ═══ 四、开源组件使用声明 ═══
    p(doc, "五、开源组件使用声明", Pt(11), bold=True)
    p(doc, "")
    p(doc, "本软件开发过程中使用了以下开源组件，均遵守其对应的开源许可证：", indent=True)
    p(doc, "")
    licenses = [
        ("FastAPI", "MIT License", "Web 框架，提供 RESTful API 服务"),
        ("LangGraph", "MIT License", "有向图编排框架，管理 Agent 协作流程"),
        ("ChromaDB", "Apache 2.0 License", "向量数据库，Skill 语义检索与长期记忆存储"),
        ("Redis", "BSD License", "内存数据库，会话缓存与热数据加速"),
        ("React", "MIT License", "前端 UI 框架，构建用户操作界面"),
        ("PyYAML", "MIT License", "YAML 解析器，Agent 配置文件加载"),
        ("Pydantic", "MIT License", "数据验证，API 请求/响应模型校验"),
        ("HTTPX", "BSD License", "异步 HTTP 客户端，大模型 API 调用"),
        ("Uvicorn", "BSD License", "ASGI 服务器，FastAPI 应用运行"),
    ]
    for name, lic, desc in licenses:
        p(doc, f"  {name}（{lic}）— {desc}", indent=True)

    p(doc, "")
    p(doc, "以上开源组件的版权归各自原作者所有，本软件未对其进行任何修改。", indent=True)

    doc.add_page_break()

    # ═══ 五、GitHub 开源信息 ═══
    p(doc, "六、项目开源信息", Pt(11), bold=True)
    p(doc, "")
    p(doc, f"项目名称：OpenHarness BugFix Agent", indent=True)
    p(doc, f"开源地址：https://github.com/shilv520/openharness-bugfix-agent", indent=True)
    p(doc, f"开源许可证：MIT License", indent=True)
    p(doc, f"首次提交日期：2026 年 2 月", indent=True)
    p(doc, f"最新版本：V3.0（2026 年 6 月）", indent=True)
    p(doc, "")
    p(doc, "项目采用 Git 版本控制，所有开发历史可通过 GitHub 提交记录追溯。", indent=True)
    p(doc, "源代码目录结构与提交记录可作为开发过程的时间证明。", indent=True)
    doc.add_page_break()

    # ═══ 六、材料清单 ═══
    p(doc, "七、本次提交材料清单", Pt(11), bold=True)
    p(doc, "")
    p(doc, "1. 软件著作权登记申请表（在线填写）", indent=True)
    p(doc, "2. 源程序鉴别材料 — 源代码_60页.pdf（前 60 页，约 3,600 行）", indent=True)
    p(doc, "3. 文档鉴别材料 — 系统设计文档.pdf（约 20 页）", indent=True)
    p(doc, "4. 其他相关证明材料 — 本文件", indent=True)
    p(doc, "5. 申请人身份证明（身份证复印件）", indent=True)
    p(doc, "")

    path = os.path.join(OUT_DIR, "其他相关证明材料.docx")
    doc.save(path)
    print(f"[证明材料] -> 其他相关证明材料.docx ({len(doc.paragraphs)} paragraphs)")
    return path


if __name__ == "__main__":
    main()
