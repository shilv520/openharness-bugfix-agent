#!/usr/bin/env python
"""
Bug Fix MCP Server — 多 Agent 修复系统 + 硬裁判 + 自我进化闭环
=====================================================================

把本项目的核心能力暴露给任意 MCP 客户端（Claude Code / Claude Desktop /
Codex CLI 等），stdio 传输、JSON-RPC 2.0、协议版本 2024-11-05。

四组工具（19 个）:
  [生产管线]   bugfix_pipeline — 动态编排管线（规划→技能注入→上下文压缩→
               审查/分析→修复→讨论/反馈循环），Defect4J 风格评测 83%
               resolved (5/6, 真 javac 裁判) 验证的就是它
  [硬裁判]     run_java_tests — javac 真编译 + java 真跑测试，退出码说话，
               不是 LLM 自判（自判会被"写得像对的"糊弄，硬裁判不会）
  [自我进化]   induce_skills / list_skill_drafts / promote_skill —
               AWM 路线：成功轨迹→归纳 DRAFT→人工审核晋升 USER，
               生成与采信分离，防止自我污染
  [查询/旧版]  latest_eval_report、query_defects4j、analyze_code、
               generate_patch、run_test(LLM 自判)、full_bugfix(固定四步)
               + 8 个 Skill 管理工具

启动: python mcp_server/mcp_server.py --stdio

工程要点:
  - 重依赖全部懒加载：initialize 握手毫秒级响应（Codex 有启动超时，
    不能在 import 阶段加载 FastAPI/chromadb 这类重家伙）
  - stdio 强制 UTF-8：Windows 管道默认 GBK，中文 JSON 会直接崩
  - 通知（无 id 的请求，如 notifications/initialized）一律不回包（MCP 规范）
  - bugfix_pipeline 与 HTTP API 共用 server._run_full_pipeline（单一事实来源）
"""

import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PROTOCOL_VERSION = "2024-11-05"
TOOL_CALL_TIMEOUT = 600.0  # bugfix_pipeline 首次调用含组件初始化（~1min），要给足


# ── 工具定义 ─────────────────────────────────────────────────────

def _build_bugfix_tools():
    """BugFix 工具定义（新管线 + 硬裁判 + 自我进化 + 旧版单步）。"""
    return [
        # ── 新：生产管线 ──
        {
            "name": "bugfix_pipeline",
            "description": (
                "运行生产级多 Agent 修复管线：动态规划 → 技能注入 → 上下文压缩 → "
                "代码审查/根因分析 → 修复 → Agent 间讨论与 fixer↔validator 反馈循环。"
                "Defect4J 风格评测（真 javac 编译 + 隐藏测试）83% resolved (5/6) 验证的就是这条管线。"
                "耗时 1-4 分钟（首次调用另加 ~1 分钟组件初始化）。"
                "返回 fixed_code/patch（全长、机器可读）与各 Agent 报告。"
                "注意：返回的 test_passed 是内部 LLM 自判仅供参考，"
                "要硬判定请把 fixed_code 交给 run_java_tests 配真实测试跑。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "含 bug 的源代码"},
                    "language": {"type": "string", "description": "编程语言，java/python，默认 java"},
                    "description": {"type": "string", "description": "缺陷描述/期望行为（强烈建议提供，直接影响修复质量）"},
                    "enable_skills": {"type": "boolean", "description": "是否启用技能注入（默认 true）"},
                    "enable_compression": {"type": "boolean", "description": "是否启用上下文压缩（默认 true）"},
                },
                "required": ["code"],
            },
        },
        # ── 新：硬裁判 ──
        {
            "name": "run_java_tests",
            "description": (
                "硬裁判：把源码和测试代码写盘，javac 真编译 + java 真运行，退出码 0 = pass。"
                "不是 LLM 自判，糊弄不了——专治'看起来对'的修复。"
                "任意类名均可（自动识别 public class 名并按 Java 规范落盘文件名）。"
                "测试类需含 main 方法；失败请用非零退出码（System.exit(n)）或抛异常表达。"
                "秒级返回，不消耗 LLM。也常用来验证 golden set：buggy 必挂、修复必过（fail-to-pass）。"
                "传 session_id（bugfix_pipeline 返回值）可把判定回写轨迹并更新 skill 效果计数（效果闭环）。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_code": {"type": "string", "description": "被测源码（完整类；若是 unified diff 必须同时传 base_code）"},
                    "test_code": {"type": "string", "description": "测试代码（含 main 的类）"},
                    "base_code": {"type": "string", "description": "可选：source_code 是 unified diff 时，在此给出原始代码，服务端重放还原成完整文件再编译"},
                    "timeout_s": {"type": "number", "description": "编译/运行超时秒数，默认 60"},
                    "session_id": {"type": "string", "description": "可选：bugfix_pipeline 返回的 session_id。提供时判定结果回写该条轨迹（hard_verdict），并对本次注入的 skill 做效果归因（pass→effective_hits，fail→failed_hits）"},
                },
                "required": ["source_code", "test_code"],
            },
        },
        # ── 新：自我进化闭环（AWM 路线）──
        {
            "name": "induce_skills",
            "description": (
                "自我进化（Agent Workflow Memory 路线）：从历史成功修复轨迹归纳可复用 Skill 候选，"
                "按 bug 类型分组，min_support 为每组最少证据轨迹数（孤证不归纳）。"
                "产物进 DRAFT 作用域——不直接生效，须 promote_skill 人工审核晋升后才参与路由（生成采信分离）。"
                "默认模板模式（零 LLM 成本、确定性）；use_llm=true 用 LLM 精炼正文。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "min_support": {"type": "number", "description": "每个 bug 类型分组的最少成功轨迹数，默认 1（生产建议 2-3）"},
                    "use_llm": {"type": "boolean", "description": "是否用 LLM 精炼 skill 正文，默认 false（模板模式）"},
                },
            },
        },
        {
            "name": "list_skill_drafts",
            "description": "列出待审核的自动归纳候选 Skill（DRAFT 作用域），含描述/tags/证据数/文件路径。",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "promote_skill",
            "description": (
                "审核晋升：把 DRAFT 候选 Skill 升到 USER 作用域，此后参与技能发现、路由与注入。"
                "这是自我进化闭环的人工把关点——只有晋升的 skill 会影响后续修复行为。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "草稿 skill 名（见 list_skill_drafts）"},
                },
                "required": ["name"],
            },
        },
        # ── 新：评测报告查询 ──
        {
            "name": "latest_eval_report",
            "description": (
                "读最新评测报告（markdown 全文）。kind=d4j → Defect4J 风格测试执行评测"
                "（真 LLM 修 bug + 真 javac/java 裁判，fail-to-pass %resolved）；"
                "kind=harness → mock 消融 harness（skills×compression 2×2，机制轴触发验证）。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "description": "d4j（默认）或 harness"},
                },
            },
        },
        # ── 旧：Defects4J 数据查询 ──
        {
            "name": "query_defects4j",
            "description": "查询本地 Defects4J 数据集（active-bugs 清单、补丁预览、已下载仓库）",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project": {"type": "string", "description": "项目 Math/Lang/Chart"},
                    "bug_id": {"type": "number", "description": "Bug编号"},
                },
                "required": ["project"],
            },
        },
        # ── 旧：单步协同工具（collaborative agents，走统一 llm_client）──
        {
            "name": "analyze_code",
            "description": "Reviewer+Analyzer 协同分析代码定位根因（单步轻量版；完整编排用 bugfix_pipeline）",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "源代码"},
                    "language": {"type": "string", "description": "编程语言 java/python"},
                },
                "required": ["code"],
            },
        },
        {
            "name": "generate_patch",
            "description": "Fixer 根据分析结论生成修复补丁（单步版；完整编排用 bugfix_pipeline）",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "bug_location": {"type": "string", "description": "Bug位置"},
                    "bug_type": {"type": "string", "description": "Bug类型"},
                    "root_cause": {"type": "string", "description": "根因分析"},
                    "code": {"type": "string", "description": "原始代码"},
                },
                "required": ["bug_location", "code"],
            },
        },
        {
            "name": "run_test",
            "description": (
                "Validator 用 LLM 验证修复（自判，仅供参考——可能被'写得像对的'糊弄）。"
                "要客观判定请用 run_java_tests 真编译真跑测试。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "fixed_code": {"type": "string", "description": "修复后代码"},
                    "original_code": {"type": "string", "description": "原始代码"},
                    "patch": {"type": "string", "description": "补丁"},
                },
                "required": ["fixed_code"],
            },
        },
        {
            "name": "full_bugfix",
            "description": (
                "固定四步协同修复（Review→讨论→Analyze→Fix→Validate，LLM 自判收尾）。"
                "生产级动态编排 + 反馈循环请用 bugfix_pipeline。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "源代码"},
                    "language": {"type": "string", "description": "编程语言"},
                },
                "required": ["code"],
            },
        },
    ]


def _skill_schema_to_mcp_tools():
    """将 Skill 管理工具的 JSON Schema 转换为 MCP inputSchema 格式（懒加载）。"""
    try:
        from agent.skills.tools import get_tool_definitions as get_skill_tool_defs
    except Exception:
        return []
    mcp_tools = []
    for td in get_skill_tool_defs():
        mcp_tools.append({
            "name": td["name"],
            "description": td["description"],
            "inputSchema": {
                "type": "object",
                "properties": {
                    k: {"type": v.get("type", "string"), "description": v.get("description", "")}
                    for k, v in td.get("parameters", {}).get("properties", {}).items()
                },
                "required": td.get("parameters", {}).get("required", []),
            },
        })
    return mcp_tools


class BugFixMcpServer:
    """Bug Fix MCP Server — 多 Agent 修复 + 硬裁判 + 自我进化闭环"""

    def __init__(self):
        self.name = "openharness-bugfix-mcp"
        self._agents = None
        self._comm_bus = None
        self._skill_manager = None
        self._skill_handler = None
        self._tools = None  # 懒构建（skill 工具需要 import agent 包）

    # ── 工具清单 ──────────────────────────────────────────────

    @property
    def tools(self):
        if self._tools is None:
            self._tools = _build_bugfix_tools() + _skill_schema_to_mcp_tools()
        return self._tools

    # ── 旧协同 Agent（懒加载）──────────────────────────────────

    async def _get_agents(self):
        """懒加载 Collaborative Agents（重 import 都推迟到这里）"""
        if self._agents is None:
            from agent.collaborative_agent import (
                CollaborativeReviewerAgent,
                CollaborativeAnalyzerAgent,
                CollaborativeFixerAgent,
                CollaborativeValidatorAgent,
            )
            from agent.communication import get_comm_bus, reset_comm_bus
            # Reset global comm bus to avoid cross-test interference
            reset_comm_bus()
            self._comm_bus = get_comm_bus()
            self._agents = {
                "reviewer": CollaborativeReviewerAgent(),
                "analyzer": CollaborativeAnalyzerAgent(),
                "fixer": CollaborativeFixerAgent(),
                "validator": CollaborativeValidatorAgent(),
            }
        return self._agents

    # ── 请求分发 ──────────────────────────────────────────────

    async def handle_tool_call(self, tool_name: str, arguments: dict) -> dict:
        """处理工具调用 - 真实执行"""
        # ── 新工具：不需要协同 Agent 实例，优先分发 ──
        if tool_name == "bugfix_pipeline":
            return await self._bugfix_pipeline(arguments)
        if tool_name == "run_java_tests":
            return await self._run_java_tests(arguments)
        if tool_name == "induce_skills":
            return await self._induce_skills(arguments)
        if tool_name == "list_skill_drafts":
            return await self._list_skill_drafts()
        if tool_name == "promote_skill":
            return await self._promote_skill(arguments)
        if tool_name == "latest_eval_report":
            return await self._latest_eval_report(arguments)
        if tool_name == "query_defects4j":
            return await self._query_defects4j(arguments)

        # ── Skill 管理工具 ──
        if tool_name in {"list_skills", "load_skill", "search_skills",
                         "download_skill", "create_skill", "update_skill",
                         "recommend_skill_action", "assign_skill"}:
            return await self._handle_skill_tool(tool_name, arguments)

        # ── 旧协同 Agent 工具（这时才初始化 Agent）──
        if tool_name in {"analyze_code", "generate_patch", "run_test", "full_bugfix"}:
            agents = await self._get_agents()
            from datetime import datetime
            session_id = f"mcp_{tool_name}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
            for agent in agents.values():
                agent.set_memory_session("mcp_user", session_id)
            if tool_name == "analyze_code":
                return await self._analyze_code(agents, arguments)
            if tool_name == "generate_patch":
                return await self._generate_patch(agents, arguments)
            if tool_name == "run_test":
                return await self._run_test(agents, arguments)
            return await self._full_bugfix(agents, arguments)

        return {"error": f"Unknown tool: {tool_name}"}

    # ── 新工具实现 ────────────────────────────────────────────

    async def _bugfix_pipeline(self, args: dict) -> dict:
        """生产级多 Agent 修复管线（与 HTTP API / 评测同一实现）。"""
        code = args.get("code", "")
        if not code.strip():
            return {"error": "code 不能为空"}
        import server  # 懒加载：FastAPI + 全部组件（首次 ~1min，之后走缓存）
        session_id = f"mcp_{int(time.time())}"
        r = await server._run_full_pipeline(
            code=code,
            language=args.get("language", "java"),
            session_id=session_id,
            description=args.get("description", ""),
            enable_skills=bool(args.get("enable_skills", True)),
            enable_compression=bool(args.get("enable_compression", True)),
        )
        analysis = r.get("analysis", {}) if isinstance(r, dict) else {}
        return {
            "success": r.get("success"),
            "status": r.get("status"),
            "error": r.get("error"),
            "session_id": session_id,
            "planned_agents": [s.get("agent") for s in (r.get("agent_plan") or [])],
            "root_cause": analysis.get("root_cause", ""),
            "fixed_code": r.get("fixed_code", ""),
            "patch": r.get("patch", ""),
            "test_passed_internal_llm": r.get("test_passed"),
            "steps": r.get("steps"),
            "hint": ("test_passed_internal_llm 是内部 LLM 自判仅供参考；"
                     "硬判定请调 run_java_tests(source_code=fixed_code, test_code=测试代码, "
                     "session_id=本次返回的 session_id)——带 session_id 会自动回写轨迹并更新 skill 效果计数"),
        }

    async def _run_java_tests(self, args: dict) -> dict:
        """硬裁判：javac 真编译 + java 真运行，退出码说话。

        带 session_id 时做效果回写：判定写进轨迹 hard_verdict + skill 效果归因。
        只有真判定（pass/fail/compile_error/timeout）才回写；
        diff_input/env_error/extract_error 这类"没判成"的状态不污染轨迹。
        """
        source_code = args.get("source_code", "")
        test_code = args.get("test_code", "")
        base_code = args.get("base_code", "")
        timeout_s = int(args.get("timeout_s", 60) or 60)
        session_id = (args.get("session_id") or "").strip()
        if not source_code.strip() or not test_code.strip():
            return {"error": "source_code 与 test_code 都不能为空"}
        result = await asyncio.to_thread(
            self._judge_java_sync, source_code, test_code, base_code, timeout_s
        )
        if session_id and result.get("status") in ("pass", "fail", "compile_error", "timeout"):
            result["verdict_writeback"] = await asyncio.to_thread(
                self._writeback_verdict, session_id, result
            )
        return result

    def _writeback_verdict(self, session_id: str, result: dict) -> dict:
        """硬判定回写轨迹 + skill 效果归因（record_outcome）。失败不抛，只如实报告。"""
        try:
            from agent.trajectory_store import TrajectoryStore
            self._get_skill_handler()  # 确保 self._skill_manager 已懒加载
            ok = TrajectoryStore().apply_hard_verdict(
                session_id,
                result.get("status", "fail"),
                result.get("detail") or result.get("stderr") or "",
                skill_manager=self._skill_manager,
            )
            return {"applied": ok, "session_id": session_id}
        except Exception as e:
            return {"applied": False, "error": str(e)[:200]}

    def _judge_java_sync(self, source_code: str, test_code: str, base_code: str, timeout_s: int) -> dict:
        # 剥围栏 + diff 重放 + 方法嫁接（模型输出形状实测三件套：```java 围栏、
        # unified diff、只回修好的方法不回类——直接写盘必挂，都要先还原成完整文件）
        from agent.code_extract import (apply_unified_diff, graft_method,
                                        has_class_decl, looks_like_diff, strip_code_fence)
        source_code = strip_code_fence(source_code)
        test_code = strip_code_fence(test_code)
        if looks_like_diff(source_code):
            if not base_code.strip():
                return {"status": "diff_input",
                        "detail": "source_code 是 unified diff：请同时传 base_code（原始代码）以便重放，或直接传完整源码"}
            source_code = apply_unified_diff(base_code, source_code)
            if not source_code:
                return {"status": "diff_replay_error",
                        "detail": "diff 行号与 base_code 对不上，拒绝重放（宁可不判也不喂错文件）"}
        if not has_class_decl(source_code) and base_code.strip():
            # 方法级片段：按方法名嫁接回原始类（配不平/找不到同名方法则保持原样，走 extract_error）
            source_code = graft_method(base_code, source_code) or source_code
        sm = re.search(r"\b(?:public\s+)?(?:abstract\s+)?class\s+(\w+)", source_code)
        tm = re.search(r"\b(?:public\s+)?(?:abstract\s+)?class\s+(\w+)", test_code)
        if not sm or not tm:
            return {"status": "extract_error",
                    "detail": "源码或测试代码里找不到 class 声明（source_code 若是方法级片段，请传 base_code 供嫁接）"}
        src_name, test_name = sm.group(1), tm.group(1)
        work = Path(tempfile.mkdtemp(prefix="mcp_judge_"))
        try:
            (work / f"{src_name}.java").write_text(source_code, encoding="utf-8")
            (work / f"{test_name}.java").write_text(test_code, encoding="utf-8")
            cp = subprocess.run(
                ["javac", "-encoding", "UTF-8", "-d", str(work),
                 str(work / f"{src_name}.java"), str(work / f"{test_name}.java")],
                capture_output=True, text=True, timeout=timeout_s,
            )
            if cp.returncode != 0:
                return {"status": "compile_error", "detail": (cp.stderr or "")[:800]}
            run = subprocess.run(
                ["java", "-cp", str(work), test_name],
                capture_output=True, text=True, timeout=timeout_s,
            )
            return {
                "status": "pass" if run.returncode == 0 else "fail",
                "exit_code": run.returncode,
                "stdout": (run.stdout or "")[:400],
                "stderr": (run.stderr or "")[:400],
            }
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "detail": f">{timeout_s}s"}
        except FileNotFoundError as e:
            return {"status": "env_error", "detail": f"javac/java 不在 PATH: {e}"}
        finally:
            shutil.rmtree(work, ignore_errors=True)

    async def _induce_skills(self, args: dict) -> dict:
        """从成功轨迹归纳 DRAFT 候选 Skill（与 POST /api/skills/induce 同一实现）。"""
        import server
        try:
            return await server.trigger_induce(
                min_support=int(args.get("min_support", 1) or 1),
                use_llm=bool(args.get("use_llm", False)),
            )
        except Exception as e:
            return {"error": f"induce failed: {getattr(e, 'detail', e)}"}

    async def _list_skill_drafts(self) -> dict:
        import server
        try:
            return await server.list_draft_skills()
        except Exception as e:
            return {"error": f"list drafts failed: {getattr(e, 'detail', e)}"}

    async def _promote_skill(self, args: dict) -> dict:
        name = args.get("name", "")
        if not name:
            return {"error": "name 不能为空"}
        import server
        try:
            return await server.promote_skill_api(name)
        except Exception as e:
            return {"error": f"promote failed: {getattr(e, 'detail', e)}"}

    async def _latest_eval_report(self, args: dict) -> dict:
        kind = (args.get("kind") or "d4j").lower()
        pat = "d4j_eval_*.md" if kind != "harness" else "eval_report_*.md"
        files = sorted((ROOT / "data" / "benchmark").glob(pat))
        if not files:
            return {"error": f"没找到评测报告（{pat}）"}
        f = files[-1]
        text = f.read_text(encoding="utf-8", errors="replace")
        return {"kind": kind, "file": f.name, "size": len(text),
                "content": text[:6000]}

    # ── 旧工具实现（协同 Agent 单步）──────────────────────────

    async def _analyze_code(self, agents: dict, args: dict) -> dict:
        """Reviewer + Analyzer 协同分析"""
        code = args.get("code", "")
        language = args.get("language", "java")

        reviewer = agents["reviewer"]
        analyzer = agents["analyzer"]

        # Step 1: Reviewer 审查
        context = {"code": code, "language": language, "task": "analyze_code"}
        review_result = await reviewer.execute_action("review_code", context)

        bugs = review_result.get("bug_candidates", [])

        # Step 2: Reviewer-Analyzer 讨论
        if bugs:
            discussion = await reviewer.collaborate(
                "Analyzer", "Bug确认",
                {"view": f"发现{len(bugs)}个潜在Bug", "candidates": bugs}
            )
        else:
            discussion = {"agreed": False, "consensus": {}}

        # Step 3: Analyzer 分析
        analysis_context = {
            "code": code,
            "review_result": review_result,
            "discussion": discussion
        }
        analysis_result = await analyzer.execute_action("analyze_bug", analysis_context)

        return {
            "review": {
                "bugs_found": len(bugs),
                "candidates": bugs,
                "code_quality": review_result.get("code_quality", "unknown")
            },
            "discussion": {
                "agreed": discussion.get("agreed", False),
                "consensus": discussion.get("consensus", {})
            },
            "analysis": {
                "bug_location": analysis_result.get("bug_location", "unknown"),
                "bug_type": analysis_result.get("bug_type", "unknown"),
                "root_cause": analysis_result.get("root_cause", "unknown"),
                "fix_suggestion": analysis_result.get("fix_suggestion", "unknown"),
                "confidence": analysis_result.get("confidence", 0.5)
            }
        }

    async def _generate_patch(self, agents: dict, args: dict) -> dict:
        """Fixer 生成补丁"""
        analysis_result = {
            "bug_location": args.get("bug_location", ""),
            "bug_type": args.get("bug_type", ""),
            "root_cause": args.get("root_cause", ""),
            "fix_suggestion": args.get("fix_suggestion", "")
        }
        code = args.get("code", "")

        fixer = agents["fixer"]

        context = {
            "code": code,
            "analysis_result": analysis_result,
            "fix_discussion": {"consensus": {"fix_approach": args.get("fix_suggestion", "")}}
        }

        result = await fixer.execute_action("generate_patch", context)

        return {
            "patch": result.get("patch", ""),
            "fixed_code": result.get("fixed_code", ""),
            "explanation": result.get("fix_explanation", ""),
            "confidence": result.get("confidence", 0.5)
        }

    async def _run_test(self, agents: dict, args: dict) -> dict:
        """Validator 验证修复（LLM 自判）"""
        fixed_code = args.get("fixed_code", "")
        original_code = args.get("original_code", "")
        patch = args.get("patch", "")

        validator = agents["validator"]

        context = {
            "fixed_code": fixed_code,
            "code": original_code,
            "patch": patch
        }

        result = await validator.execute_action("validate_fix", context)

        return {
            "test_passed": result.get("test_passed", False),
            "validation_reason": result.get("validation_reason", ""),
            "side_effects": result.get("side_effects", []),
            "quality_score": result.get("quality_score", 0),
            "confidence": result.get("confidence", 0.5),
            "hint": "这是 LLM 自判；客观判定请用 run_java_tests",
        }

    async def _query_defects4j(self, args: dict) -> dict:
        """查询 Defects4J 数据集"""
        project = args.get("project", "Math")
        bug_id = args.get("bug_id", 1)

        defects4j_dir = ROOT / "data" / "defects4j"
        project_path = defects4j_dir / "framework" / "projects" / project

        result = {
            "project": project,
            "bug_id": bug_id,
            "exists": False,
            "info": {}
        }

        if project_path.exists():
            result["exists"] = True

            active_bugs_file = project_path / "active-bugs.csv"
            if active_bugs_file.exists():
                bugs_content = active_bugs_file.read_text(errors="replace")
                result["info"]["available_bugs"] = bugs_content.strip()[:500]

            metadata_dir = project_path / "modified_classes"
            if metadata_dir.exists():
                result["info"]["has_modified_classes"] = True

            patch_path = project_path / "patches" / f"{bug_id}.src.patch"
            if patch_path.exists():
                patch_content = patch_path.read_text(errors="replace")
                result["info"]["patch_preview"] = patch_content[:500]
                result["has_patch"] = True
            else:
                result["has_patch"] = False

        project_repos = defects4j_dir / "project_repos"
        if project_repos.exists():
            repos = [r.name for r in project_repos.iterdir() if r.is_dir()]
            result["available_repos"] = repos

        return result

    async def _full_bugfix(self, agents: dict, args: dict) -> dict:
        """固定四步协同修复流程（旧版；生产级动态编排用 bugfix_pipeline）"""
        code = args.get("code", "")
        language = args.get("language", "java")

        reviewer = agents["reviewer"]
        analyzer = agents["analyzer"]
        fixer = agents["fixer"]
        validator = agents["validator"]

        steps = []

        # Step 1: Reviewer 审查
        review_result = await reviewer.execute_action("review_code", {"code": code, "language": language})
        steps.append({"step": "review", "result": "success", "bugs_found": len(review_result.get("bug_candidates", []))})

        # Step 2: Reviewer-Analyzer 讨论
        if review_result.get("bug_candidates"):
            discussion_ra = await reviewer.collaborate(
                "Analyzer", "Bug确认",
                {"view": "发现Bug", "candidates": review_result["bug_candidates"]}
            )
            steps.append({"step": "discuss_review_analyzer", "agreed": discussion_ra.get("agreed", False)})
        else:
            steps.append({"step": "no_bugs_found", "result": "skip"})
            return {"success": False, "message": "No bugs found", "steps": steps}

        # Step 3: Analyzer 分析
        analysis_result = await analyzer.execute_action("analyze_bug", {
            "code": code,
            "review_result": review_result
        })
        steps.append({"step": "analyze", "root_cause": analysis_result.get("root_cause", "")[:100]})

        # Step 4: Analyzer-Fixer 讨论
        discussion_af = await analyzer.collaborate(
            "Fixer", "修复策略",
            {"view": f"Bug: {analysis_result.get('bug_type')}", "analysis": analysis_result}
        )
        steps.append({"step": "discuss_analyzer_fixer", "agreed": discussion_af.get("agreed", False)})

        # Step 5: Fixer 生成补丁
        fix_result = await fixer.execute_action("generate_patch", {
            "code": code,
            "analysis_result": analysis_result,
            "fix_discussion": discussion_af
        })
        steps.append({"step": "fix", "patch_generated": bool(fix_result.get("patch"))})

        # Step 6: Validator 最终验证
        validation_result = await validator.execute_action("validate_fix", {
            "fixed_code": fix_result.get("fixed_code", ""),
            "code": code,
            "patch": fix_result.get("patch", "")
        })
        steps.append({"step": "validate", "passed": validation_result.get("test_passed", False)})

        return {
            "success": validation_result.get("test_passed", False),
            "steps": steps,
            "bug_location": analysis_result.get("bug_location", ""),
            "bug_type": analysis_result.get("bug_type", ""),
            "root_cause": analysis_result.get("root_cause", ""),
            "fix_suggestion": analysis_result.get("fix_suggestion", ""),
            "patch": fix_result.get("patch", ""),
            "fixed_code": fix_result.get("fixed_code", ""),
            "test_passed": validation_result.get("test_passed", False),
            "total_steps": len(steps),
            "hint": "test_passed 是 LLM 自判；硬判定请用 run_java_tests",
        }

    # ── Skill 管理 ────────────────────────────────────────────

    def _get_skill_handler(self):
        """懒加载 Skill 管理器。"""
        if self._skill_handler is None:
            from agent.skills.manager import SkillManager
            from agent.skills.tools import SkillToolsHandler
            self._skill_manager = SkillManager()
            self._skill_handler = SkillToolsHandler(self._skill_manager)
        return self._skill_handler

    async def _handle_skill_tool(self, tool_name: str, args: dict) -> dict:
        """处理 Skill 管理工具调用。"""
        handler = self._get_skill_handler()
        result = await handler.handle(tool_name, args)
        if isinstance(result, dict) and result.get("success") is False:
            return {"error": result.get("error", f"{tool_name} failed")}
        return result

    # ── JSON-RPC 层 ───────────────────────────────────────────

    async def handle_request(self, request: dict):
        """处理 MCP JSON-RPC 请求。返回 None 表示不回包（通知类消息）。"""
        method = request.get("method", "")
        req_id = request.get("id")
        params = request.get("params") or {}

        # MCP 规范：通知（没有 id）一律不回应
        if "id" not in request:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": self.name,
                        "version": "3.0.0",
                        "title": "OpenHarness BugFix — Multi-Agent + Hard Judge + Skill Evolution",
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.tools},
            }

        if method == "tools/call":
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}

            try:
                result = await asyncio.wait_for(
                    self.handle_tool_call(tool_name, arguments),
                    timeout=TOOL_CALL_TIMEOUT,
                )
            except asyncio.TimeoutError:
                result = {"error": f"Tool call timed out ({TOOL_CALL_TIMEOUT:.0f}s)"}
            except Exception as e:
                result = {"error": f"Tool execution failed: {type(e).__name__}: {e}"}

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{
                        "type": "text",
                        "text": json.dumps(result, indent=2, ensure_ascii=False),
                    }],
                    "isError": bool(isinstance(result, dict) and result.get("error")),
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown method: {method}"},
        }

    async def run_stdio(self):
        """stdio 模式运行"""
        import logging
        logging.basicConfig(level=logging.WARNING)

        # JSON-RPC over stdio 按规范是 UTF-8；Windows 管道默认 GBK，
        # 中文/特殊字符会 UnicodeEncodeError 直接崩掉服务，必须强制。
        for stream in (sys.stdin, sys.stdout):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

        loop = asyncio.get_event_loop()

        while True:
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break

                line = line.strip()
                if not line:
                    continue

                try:
                    request = json.loads(line)
                except json.JSONDecodeError:
                    print(json.dumps({
                        "jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }), flush=True)
                    continue

                response = await self.handle_request(request)
                if response is not None:
                    print(json.dumps(response, ensure_ascii=False), flush=True)

            except Exception as e:
                error_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32603, "message": f"Internal error: {e}"},
                }
                print(json.dumps(error_resp, ensure_ascii=False), flush=True)


async def main():
    server = BugFixMcpServer()

    if "--stdio" in sys.argv:
        await server.run_stdio()
    else:
        # 自检模式：打印工具清单（不启动 stdio 循环）
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        print("=" * 60)
        print("Bug Fix MCP Server (v3.0 - Pipeline + Hard Judge + Evolution)")
        print("=" * 60)
        print(f"\n可用工具（{len(server.tools)} 个）:")
        for tool in server.tools:
            print(f"  - {tool['name']}: {tool['description'][:60]}")
        print("\n启动: python mcp_server/mcp_server.py --stdio")


if __name__ == "__main__":
    asyncio.run(main())
