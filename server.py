#!/usr/bin/env python
"""
OpenHarness BugFix Agent — 完整生产服务器
===========================================

整合全部 15+ 组件的持续运行服务：
  Infrastructure: CompositeBackend, ContextIsolation, ContextCompressor, HITLManager, TaskPersistence
  Runtime:       AgentRegistry, SubAgent, CommunicationBus, HierarchicalMemory, TrajectoryStore
  Orchestration: HITL Layer 1+2, Dynamic Delegation, Crash Recovery, Context Compression

启动: python server.py
      uvicorn server:app --host 0.0.0.0 --port 8000 --reload

API 文档: http://localhost:8000/docs
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# ── 路径 & 环境 ────────────────────────────────────────────────
_project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(_project_root))

from dotenv import load_dotenv
load_dotenv(_project_root / ".env", override=True)

# ── 日志 ───────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("server")

# ── MIME 修复 (Windows 上 .js/.mjs 需要正确的 Content-Type) ─────
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")

# ── FastAPI 初始化 ─────────────────────────────────────────────
from fastapi import FastAPI, HTTPException, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

import jwt
import redis as redis_lib

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
JWT_SECRET = os.getenv("JWT_SECRET", "bugfix-agent-dev-secret--change-in-production!!")
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = int(os.getenv("JWT_EXPIRATION_HOURS", "24"))

security_scheme = HTTPBearer(auto_error=False)

# ── Redis / 内存后备 ────────────────────────────────────────────
try:
    _redis = redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT, db=0, decode_responses=True, socket_connect_timeout=3)
    _redis.ping()
    logger.info(f"[Server] Redis connected: {REDIS_HOST}:{REDIS_PORT}")
except Exception:
    _redis = None
    _cache: Dict[str, Any] = {}
    logger.warning("[Server] Redis unavailable, using in-memory fallback")


def _kv_set(key: str, field: str, value: str):
    if _redis:
        _redis.hset(key, field, value)
    else:
        _cache.setdefault(key, {})[field] = value


def _kv_get(key: str, field: str) -> Optional[str]:
    if _redis:
        return _redis.hget(key, field)
    return _cache.get(key, {}).get(field)


def _kv_getall(key: str) -> dict:
    if _redis:
        return _redis.hgetall(key)
    return dict(_cache.get(key, {}))


def _kv_keys(pattern: str) -> list:
    if _redis:
        return _redis.keys(pattern)
    return [k for k in _cache if pattern.replace("*", "") in k]


def _hash_pwd(pwd: str) -> str:
    return hashlib.sha256(pwd.encode()).hexdigest()


# ── Lazy Component Imports ──────────────────────────────────────

_components: Dict[str, Any] = {}
_component_lock = asyncio.Lock()

# 上下文压缩窗口（token）。生产默认 6000；评估 harness 会临时调小，
# 好让压缩机制在小合成任务上也能触发（否则 code[:3000]≈750 token 永远够不到 6000×0.8）。
_COMPRESSION_WINDOW = 6000

# 压缩后最少保留的消息条数。生产默认 4；评估 harness 会临时调小到 2，
# 否则短合成任务（4 个 agent 才 6 条消息）里 compress() 永远因消息数不足直接返回。
# 注意窗口必须 > reserved_output_tokens(2000)，available 才是正数、阈值才有意义。
_COMPRESSION_MIN_KEEP = 4


async def _init_components() -> Dict[str, Any]:
    """延迟初始化所有 15+ 组件（仅首次调用时执行）"""
    global _components
    if _components:
        return _components

    async with _component_lock:
        if _components:
            return _components

        logger.info("[Server] Initializing all components...")

        # ── 基础设施层 (5 components) ──
        from agent.backends.composite import CompositeBackend
        from agent.backends.local import LocalFSBackend
        from agent.backends.memory import MemoryBackend
        from agent.backends.skills_store import SkillsStoreBackend

        workspace = _project_root / "data" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)

        vfs = CompositeBackend(
            default=LocalFSBackend(root=workspace),
            routes={
                "/memories/": MemoryBackend(),
                "/persisted-skills/": SkillsStoreBackend(),
            },
        )
        logger.info("  ✓ CompositeBackend")

        from agent.context_isolation import ContextIsolation
        iso = ContextIsolation()
        logger.info("  ✓ ContextIsolation")

        from agent.context_compressor import ContextCompressor
        compressor = ContextCompressor(
            max_context_tokens=6000,
            reserved_output_tokens=2000,
            compression_threshold=0.8,
            min_messages_keep=4,
        )
        logger.info("  ✓ ContextCompressor")

        from agent.human_in_the_loop import HITLManager, HITLConfig
        hitl = HITLManager(HITLConfig(
            interrupt_before=["code-fixer"],
            interrupt_on_tools=["write_file", "apply_patch", "git_commit"],
            auto_approve_safe_ops=True,
            safe_tools=["read_file", "grep_search", "glob_search"],
            require_approval_for_severity=["HIGH", "CRITICAL"],
            approval_timeout=300,
            log_approvals=True,
        ))
        logger.info("  ✓ HITLManager")

        from agent.task_persistence import TaskPersistence
        tp = TaskPersistence(backend="file", storage_dir=str(_project_root / "data" / "task_persistence"))
        logger.info("  ✓ TaskPersistence")

        # ── Agent 运行时层 (5 components) ──
        from agent.delegation.agent_registry import get_agent_registry
        registry = get_agent_registry()
        logger.info(f"  ✓ AgentRegistry ({len(registry.list_briefs())} agents)")

        from agent.communication import get_comm_bus
        comm_bus = get_comm_bus()
        for agent_def in registry.list_all():
            comm_bus.register_agent(agent_def.name, lambda x: x)
        logger.info("  ✓ CommunicationBus")

        from agent.redis_memory import HierarchicalMemory
        memory = HierarchicalMemory()
        logger.info("  ✓ HierarchicalMemory")

        from agent.trajectory_store import TrajectoryStore
        traj_store = TrajectoryStore(use_redis=False, use_chroma=False)
        logger.info("  ✓ TrajectoryStore")

        # SubAgent 按需创建，这里只存 registry
        logger.info("  ✓ SubAgent (on-demand)")

        # ── Skill 管理系统 ──
        from agent.skills.manager import SkillManager
        from agent.skills.skill_router import SkillRouter
        skill_manager = SkillManager()
        skill_manager.sync_all()          # Stage 1: 同步本地 Skill
        skill_manager.restore_from_store()  # Stage 4: 恢复持久化 Skill
        skill_router = SkillRouter(llm_config={
            "api_key": os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY"),
            "base_url": os.environ.get("OPENAI_BASE_URL", "https://api.deepseek.com/v1"),
            "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        })
        # 对所有 user scope 的 Skill 做一次预分配
        all_fms = skill_manager.list_frontmatters()
        _skill_assignments = {}  # {agent_name: [skill_name, ...]}
        for fm in all_fms:
            if fm.scope.value in ("user", "downloaded"):
                matched = await skill_router.route(fm)
                # route() 返回 MatchResult（.agents 才是 agent 名列表），不能直接迭代
                for agent in matched.agents:
                    _skill_assignments.setdefault(agent, []).append(fm.name)
        if _skill_assignments:
            logger.info(f"  ✓ SkillRouter: {_skill_assignments}")
        else:
            logger.info("  ✓ SkillRouter (no user skills to assign)")

        _components = {
            "vfs": vfs,
            "iso": iso,
            "compressor": compressor,
            "hitl": hitl,
            "tp": tp,
            "registry": registry,
            "comm_bus": comm_bus,
            "memory": memory,
            "traj_store": traj_store,
            "workspace": workspace,
            "skill_manager": skill_manager,
            "skill_router": skill_router,
            "skill_assignments": _skill_assignments,
        }
        logger.info("[Server] All components initialized")
        return _components


# ═══════════════════════════════════════════════════════════════
# Lifespan
# ═══════════════════════════════════════════════════════════════

_start_time = time.time()


@asynccontextmanager
async def lifespan(app_ref):
    """应用生命周期管理 — 启动时初始化所有组件，关闭时清理"""
    logger.info("=" * 50)
    logger.info("OpenHarness BugFix Agent v3.0 Starting...")
    logger.info("=" * 50)
    await _init_components()
    logger.info(f"Server ready (Redis={'connected' if _redis else 'memory'})")
    yield
    logger.info("Server shutting down...")


# ── FastAPI App ─────────────────────────────────────────────────
app = FastAPI(
    title="OpenHarness BugFix Agent",
    version="3.0.0",
    description="Multi-Agent Bug Fix System with HITL, Persistence, Context Management",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── 静态文件 ────────────────────────────────────────────────────
_frontend_dist = _project_root / "frontend" / "dist"
if (_frontend_dist / "assets").exists():
    from fastapi.staticfiles import StaticFiles
    app.mount("/assets", StaticFiles(directory=str(_frontend_dist / "assets")), name="assets")


# ═══════════════════════════════════════════════════════════════
# Pydantic Models
# ═══════════════════════════════════════════════════════════════

class BugSubmitRequest(BaseModel):
    code: str
    language: str = "java"
    description: Optional[str] = None
    file_path: Optional[str] = None
    severity: Optional[str] = "MEDIUM"


class BugTaskResponse(BaseModel):
    task_id: str
    session_id: str
    status: str
    progress: float = 0.0
    plan_title: Optional[str] = None
    current_step: Optional[int] = None
    total_steps: Optional[int] = None
    completed_steps: List[str] = Field(default_factory=list)
    failed_steps: List[str] = Field(default_factory=list)
    review_result: Optional[dict] = None
    analysis_result: Optional[dict] = None
    fix_result: Optional[dict] = None
    validation_result: Optional[dict] = None
    patch: Optional[str] = None
    fixed_code: Optional[str] = None
    error: Optional[str] = None
    created_at: Optional[str] = None
    completed_at: Optional[str] = None
    approval_required: bool = False
    approval_id: Optional[str] = None
    data_request_id: Optional[str] = None
    data_question: Optional[str] = None


class HITLApproveRequest(BaseModel):
    approval_id: str
    decision: str = "approved"  # approved / rejected / modified
    comment: str = ""
    modifications: Optional[dict] = None


class HITLDataRequest(BaseModel):
    request_id: str
    answer: str
    metadata: Optional[dict] = None


class ResumeRequest(BaseModel):
    session_id: str


class UserRegister(BaseModel):
    username: str
    password: str
    email: Optional[str] = None


class UserLogin(BaseModel):
    username: str
    password: str


# ═══════════════════════════════════════════════════════════════
# Auth Helpers
# ═══════════════════════════════════════════════════════════════

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security_scheme)) -> str:
    """验证用户身份。开发模式下跳过验证，过期/无效 token 降级为 anonymous。"""
    if credentials is None:
        return "anonymous"
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        username = payload.get("sub")
        if username:
            return username
    except jwt.ExpiredSignatureError:
        logger.info("Token expired, treating as anonymous")
        return "anonymous"  # 过期自动降级，不阻塞
    except jwt.InvalidTokenError:
        logger.info("Invalid token, treating as anonymous")
        return "anonymous"  # 无效 token 也降级
    return "anonymous"


# ═══════════════════════════════════════════════════════════════
# Dynamic Agent Planning (Scenario C)
# ═══════════════════════════════════════════════════════════════

# 可用 Agent 类型定义 — 新增 Agent 只需在这加一条
_AVAILABLE_AGENTS = {
    "code-reviewer": {
        "title": "审查代码中的Bug风险",
        "task": "审查以下{language}代码，识别所有潜在Bug、安全漏洞和代码质量问题。输出每个Bug的严重级别、位置和修复建议。",
        "depends_on_agents": [],       # 无前置依赖
        "triggers": ["审查", "review", "检查", "check", "检测", "detect", "漏洞", "vulnerability"],
    },
    "bug-analyzer": {
        "title": "分析Bug根因和影响范围",
        "task": "深入分析代码审查发现的Bug，判定真假阳性，追溯根本原因，评估影响范围，推荐最优修复方案。",
        "depends_on_agents": ["code-reviewer"],  # 依赖审查结果
        "triggers": ["分析", "analyze", "根因", "root cause", "影响", "impact", "复杂", "complex"],
    },
    "code-fixer": {
        "title": "生成修复补丁",
        "task": ("根据分析结果生成精确、安全、最小化的代码修复补丁。保持代码风格一致，不引入新问题。"
                 "必须保持原有类名、方法签名和全部修饰符（static/final 等）不变——禁止改名"
                 "（如 Bug 不能改成 Calculator）、禁止丢 static（修复会被真编译硬判，签名变了必挂）。"
                 "fixed_code 字段给完整的类文件（含 class 声明、可直接编译），不要只给单个方法、"
                 "不要包 JSON schema 对象、不要只给 diff。"),
        "depends_on_agents": ["bug-analyzer", "code-reviewer"],  # 至少需要审查结果
        "triggers": ["修复", "fix", "补丁", "patch", "改", "修", "correct"],
    },
    "test-validator": {
        "title": "验证修复正确性",
        "task": "验证修复补丁的正确性：检查编译、逻辑一致性、无副作用、无回归风险。输出验证结果和置信度。",
        "depends_on_agents": ["code-fixer"],
        "triggers": ["验证", "validate", "测试", "test", "确认", "verify"],
    },
}


async def _plan_agents(
    description: str,
    code: str,
    language: str,
    registry: Any,
) -> List[Dict[str, Any]]:
    """根据任务描述动态选择需要哪些 Agent。

    策略：
      1. 先用关键词启发式匹配（零成本、零延迟）
      2. 如果描述模糊或匹配不到，回退到默认 3-agent 修复流水线
      3. LLM 动态规划可选（未来扩展点）

    Returns:
        [{"agent": str, "title": str, "task": str}, ...]
    """
    desc_lower = (description or "").lower()

    # 计算每个 Agent 是否被触发
    triggered: set = set()
    for agent_name, cfg in _AVAILABLE_AGENTS.items():
        for keyword in cfg["triggers"]:
            if keyword.lower() in desc_lower:
                triggered.add(agent_name)
                break

    # "全面"/"完整"/"全部" → 触发全部 4 个
    for kw in ["全面", "完整", "全部", "所有", "all", "full", "complete"]:
        if kw.lower() in desc_lower:
            triggered.update(_AVAILABLE_AGENTS.keys())
            break

    # 如果没有任何关键词匹配，默认走"修复"流程
    if not triggered:
        llm_plan = await _llm_classify_task(description, code, language)
        if llm_plan:
            logger.info(f"[PlanAgents] LLM classified: {[s['agent'] for s in llm_plan]}")
            return llm_plan
        triggered = {"code-reviewer", "code-fixer", "test-validator"}
        logger.info(f"[PlanAgents] Fallback to default fix pipeline")

    # ── 智能补全：确保依赖链完整 ──
    # 修复 → 必须验证（修了不验等于白修）
    if "code-fixer" in triggered:
        triggered.add("test-validator")
    # 修复/分析/验证 → 必须先审查（没审查就没有输入）
    if ("code-fixer" in triggered or "bug-analyzer" in triggered or "test-validator" in triggered):
        triggered.add("code-reviewer")
    # 验证 → 必须有修复（没修验什么）
    if "test-validator" in triggered:
        triggered.add("code-fixer")

    # 按依赖拓扑排序构建计划
    agent_order = ["code-reviewer", "bug-analyzer", "code-fixer", "test-validator"]
    plan = []
    for agent_name in agent_order:
        if agent_name not in triggered:
            continue
        cfg = _AVAILABLE_AGENTS[agent_name]
        plan.append({
            "agent": agent_name,
            "title": cfg["title"],
            "task": cfg["task"].format(language=language),
            "depends_on_agents": cfg["depends_on_agents"],
        })

    logger.info(f"[PlanAgents] Selected {len(plan)} agents: {[s['agent'] for s in plan]}")
    return plan


async def _llm_classify_task(
    description: str,
    code: str,
    language: str,
) -> Optional[List[Dict[str, Any]]]:
    """用 LLM 做一次轻量分类，决定需要哪些 Agent。"""
    try:
        from agent.llm_client import is_llm_configured, llm_complete

        if not is_llm_configured():
            return None

        prompt = f"""你是任务分类器。根据用户的描述，判断需要哪些 Agent 参与。

可用 Agent:
- code-reviewer: 代码审查，找Bug和安全漏洞
- bug-analyzer: Bug根因分析（适用复杂Bug，简单Bug可跳过）
- code-fixer: 生成修复补丁
- test-validator: 验证修复

语言: {language}
用户描述: {description or "无描述"}
代码片段: {code[:500]}

输出 JSON 数组，列出需要的 Agent（按执行顺序）。简单任务用 2-3 个即可。
示例: [{{"agent": "code-reviewer", "task": "审查空指针Bug"}}, {{"agent": "code-fixer", "task": "修复空指针"}}, {{"agent": "test-validator", "task": "验证修复"}}]

只输出 JSON 数组。"""

        content = await llm_complete(
            [{"role": "user", "content": prompt}],
            max_tokens=200, temperature=0.3,
        )
        if content:
            # 提取 JSON 数组
            import re as _re
            match = _re.search(r"\[[\s\S]*\]", content)
            if match:
                raw_plan = json.loads(match.group())
                # 补全 task/title + 丢弃未知 agent。
                # 注意：prompt 示例自带 task 字段，模型几乎总会输出 task——
                # 旧代码把 title 补全绑在 "task" not in step 上，导致 title
                # 永远缺失、下游 step["title"] KeyError。潜伏 bug：评测/关键词
                # 路径从不走这里，第一次真实 LLM 规划（无关键词命中的描述）就炸。
                plan = []
                for step in raw_plan:
                    if not isinstance(step, dict):
                        continue
                    agent = step.get("agent", "")
                    cfg = _AVAILABLE_AGENTS.get(agent)
                    if cfg is None:
                        logger.warning(f"[PlanAgents] LLM plan drop unknown agent: {agent!r}")
                        continue
                    if not step.get("task"):
                        step["task"] = cfg["task"].format(language=language)
                    if not step.get("title"):
                        step["title"] = cfg["title"]
                    step.setdefault("depends_on_agents", [])
                    plan.append(step)
                return plan or None
        return None
    except Exception as e:
        logger.warning(f"[PlanAgents] LLM classification failed: {e}")
        return None


async def _call_llm_text(prompt: str, max_tokens: int = 2000) -> str:
    """调用 LLM 返回纯文本（供 Discussion/Feedback 协议使用）。

    统一走 agent.llm_client.llm_complete（自动适配 Anthropic/OpenAI 协议），
    保留原有「无 key → 模拟结果 / 出错 → 错误串」的优雅降级，让离线也能跑通管线。
    """
    from agent.llm_client import is_llm_configured, llm_complete

    if not is_llm_configured():
        return "模拟结果"
    try:
        return await llm_complete(
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens, temperature=0.3,
        )
    except Exception as e:
        return f"调用失败: {str(e)}"


async def _run_discussion(session_id: str, results: Dict, pipeline_ctx: Dict, comm_bus) -> Optional[Dict]:
    """Reviewer ↔ Analyzer 讨论共识（Bug 真假判定），把共识注入下游上下文。"""
    from agent.communication import DiscussionProtocol
    try:
        reviewer_view = (results["code-reviewer"].report or "")[:500]
        disc = DiscussionProtocol(comm_bus, _call_llm_text)
        disc_result = await disc.discuss(
            agent1="code-reviewer",
            agent2="bug-analyzer",
            topic="Bug 真假判定",
            initial_data={"agent1_view": reviewer_view},
        )
        pipeline_ctx["discussion_consensus"] = disc_result.get("consensus", {})
        logger.info(
            f"[Pipeline:{session_id}] Discussion agreed={disc_result.get('agreed')} "
            f"rounds={disc_result.get('rounds')}"
        )
        return disc_result
    except Exception as e:
        logger.warning(f"[Pipeline:{session_id}] Discussion failed: {e}")
        return None


def _parse_fix_payload(raw: str) -> Dict[str, str]:
    """从 fixer 原始报告解析机器可读的修复字段。

    真实 LLM 的 fixer 报告通常是 JSON：{"patch": "...", "fixed_code": "..."}。
    历史 bug：直接拿原文 [:500]/[:800] 截断当补丁——JSON 被拦腰截断、
    字面 \\n 转义没还原，外部硬裁判（javac 编译 + 跑测试）必然 compile_error。
    返回 {"patch": str, "fixed_code": str}；解析不出时两字段回退为原文（全长）。
    """
    import re as _re

    if not raw:
        return {"patch": "", "fixed_code": ""}
    text = raw.strip()
    fence = _re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence and '"patch"' in fence.group(1):
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return {
                "patch": _as_code_str(data.get("patch")),
                "fixed_code": _as_code_str(data.get("fixed_code")),
            }
    except Exception:
        pass
    return {"patch": raw, "fixed_code": raw}


def _as_code_str(v) -> str:
    """把修复字段规整成纯文本代码。

    真实事故（2026-11-07 web 复现）：qwen 把代码包进 schema 样式对象
    {"type":"string","description":"public class ..."}，旧代码 str(dict)
    直接把 Python repr 当 fixed_code 返回。dict 按常见代码键递归取文本，
    list 取第一个有代码的元素。
    """
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for k in ("description", "code", "content", "text", "value",
                  "fixed_code", "patch", "diff"):
            if k in v:
                got = _as_code_str(v[k])
                if got:
                    return got
        return ""
    if isinstance(v, (list, tuple)):
        for item in v:
            got = _as_code_str(item)
            if got:
                return got
        return ""
    return str(v)


# bug 类型关键词表（确定性、零成本）。描述优先于审查报告——用户意图
# 比 reviewer 的泛泛提及更可信。归纳器按 bug_type 分组，全都落进
# "multi-agent-fix" 一个大杂烩组等于没有分组。
_BUG_TYPE_PATTERNS = [
    ("null-pointer", ["空指针", "nullpointer", "npe", "null pointer", "判空", "null 值", "null值"]),
    ("divide-by-zero", ["除零", "除以零", "divide by zero", "division by zero", "除数为0", "除数为 0", "arithmeticexception"]),
    ("index-out-of-bounds", ["越界", "outofbounds", "out of bounds", "下标", "indexoutofbounds"]),
    ("integer-overflow", ["溢出", "overflow"]),
    ("integer-division", ["整除", "整数除法", "integer division", "intdiv", "浮点除法", "精度丢失"]),
    ("string-comparison", ["字符串比较", "strcmp", "strequals", ".equals"]),
    ("off-by-one", ["off-by-one", "offbyone", "差一"]),
    ("resource-leak", ["泄漏", "leak", "未关闭"]),
    ("syntax-error", ["语法", "syntax", "编译错误"]),
]


def _classify_bug_type(description: str, review_report: str) -> str:
    """从描述/审查报告里确定性归类 bug 类型（归纳分组用）。"""
    for text in (description or "", review_report or ""):
        low = text.lower()
        for bug_type, kws in _BUG_TYPE_PATTERNS:
            for kw in kws:
                if kw.lower() in low:
                    return bug_type
    return "multi-agent-fix"


async def _run_feedback_loop(session_id: str, results: Dict, pipeline_ctx: Dict, comm_bus):
    """Fixer ↔ Validator 反馈循环（验证 + 打回重改），返回 validator 的 SubAgentResult。"""
    from agent.communication import FeedbackProtocol
    from agent.delegation.sub_agent import SubAgentResult
    # 全长解析 fixer 报告（旧写法 [:500] 会把 JSON 补丁截断，validator 验的是残缺文本）
    initial_patch = _parse_fix_payload(results["code-fixer"].report or "")
    start = time.time()
    fb = FeedbackProtocol(comm_bus, _call_llm_text)
    fb_result = await fb.feedback_loop(
        fixer="code-fixer",
        validator="test-validator",
        initial_patch=initial_patch,
    )
    results["feedback_loop"] = fb_result
    passed = bool(fb_result.get("success"))
    end = time.time()
    result = SubAgentResult(
        agent_type="test-validator",
        task_id=session_id,
        success=passed,
        report=json.dumps(fb_result.get("final_patch", {}), ensure_ascii=False)[:800],
        structured_output={"feedback_loop": fb_result},
        steps=[],
        start_time=start,
        end_time=end,
    )
    pipeline_ctx["feedback_loop"] = fb_result
    logger.info(
        f"[Pipeline:{session_id}] Feedback loop success={passed} "
        f"iterations={fb_result.get('iterations')}"
    )
    return result


def _discussion_payload(results: Dict, fallback: str) -> Dict:
    """把真实 Discussion 结果转成前端共识字段（不再硬编码 agreed=True）。"""
    disc = results.get("discussion")
    if not isinstance(disc, dict):
        return {"agreed": True, "consensus": fallback[:300]}
    consensus = disc.get("consensus", fallback)
    if not isinstance(consensus, str):
        consensus = json.dumps(consensus, ensure_ascii=False)
    return {
        "agreed": bool(disc.get("agreed", True)),
        "consensus": consensus[:300],
        "rounds": disc.get("rounds", 0),
    }


# ═══════════════════════════════════════════════════════════════
# Core: Bug Fix Pipeline (orchestrates all components)
# ═══════════════════════════════════════════════════════════════

async def _run_full_pipeline(
    code: str,
    language: str,
    session_id: str,
    description: str = "",
    file_path: str = "",
    enable_skills: bool = True,
    enable_compression: bool = True,
) -> BugTaskResponse:
    """运行完整的 15+ 组件集成修复管线。

    enable_skills / enable_compression：机制开关，默认全开（线上行为不变）。
    评估 harness（scripts/run_eval_harness.py）用它们跑 2×2 对照实验，
    量化每个机制的边际贡献。
    """
    comp = await _init_components()
    vfs = comp["vfs"]
    iso = comp["iso"]
    hitl = comp["hitl"]
    tp = comp["tp"]
    registry = comp["registry"]
    comm_bus = comp["comm_bus"]
    memory = comp["memory"]
    workspace = comp["workspace"]
    skill_manager = comp.get("skill_manager")
    skill_router = comp.get("skill_router")
    skill_assignments = comp.get("skill_assignments", {})

    # 评估对照：关闭 skill 机制 → 不加载/不分配/不注入 skill 管理工具
    if not enable_skills:
        skill_manager = None
        skill_router = None
        skill_assignments = {}

    # 每个会话创建独立实例，防止并发干扰
    from agent.context_compressor import ContextCompressor
    from agent.trajectory_store import TrajectoryStore
    compressor = ContextCompressor(
        # 评估对照：关闭压缩 → 窗口拉到不可能触发阈值（消息仍被记录，只是永不压缩）
        max_context_tokens=_COMPRESSION_WINDOW if enable_compression else 10**9,
        reserved_output_tokens=2000,
        compression_threshold=0.8,
        min_messages_keep=_COMPRESSION_MIN_KEEP,
    )
    traj_store = TrajectoryStore(use_redis=False, use_chroma=False)

    from agent.delegation.sub_agent import SubAgent
    from agent.task_persistence import TaskItem

    # ── Step 1: 保存代码到 CompositeBackend ──
    code_path = file_path or f"bugfix_input_{session_id}.{language or 'txt'}"
    await vfs.write(code_path, code)
    logger.info(f"[Pipeline:{session_id}] Code saved: {code_path}")

    # ── Step 2: 创建 ContextIsolation 根边界 ──
    root = iso.create_root_boundary(user_id=session_id)
    iso.add_fact(root, "code_path", code_path)
    iso.add_fact(root, "language", language)
    iso.add_fact(root, "description", description)
    logger.info(f"[Pipeline:{session_id}] Root boundary: {root.boundary_id}")

    # ── Step 3: 动态规划 — 根据任务描述选择 Agent ──
    agent_plan = await _plan_agents(description, code, language, registry)
    todos = []
    for i, step in enumerate(agent_plan):
        deps = [j for j in range(i) if agent_plan[j]["agent"] in step.get("depends_on_agents", [])]
        todos.append(TaskItem(
            # 防御：任何规划路径漏了 title 都不能把整条管线炸掉
            title=step.get("title") or step.get("task") or step["agent"],
            agent=step["agent"],
            depends_on=deps if deps else ([] if i == 0 else [i - 1]),
        ))
    plan = await tp.write_todos(
        session_id=session_id,
        todos=todos,
        title=f"修复 {description or code_path}",
    )
    logger.info(f"[Pipeline:{session_id}] Plan: {plan.plan_id} ({plan.total_steps} steps, "
                f"agents: {[s['agent'] for s in agent_plan]})")

    # ── Step 4: 上下文压缩器开始记录 ──
    compressor.add_message("system", f"BugFix session: {session_id}, language={language}")
    compressor.add_message("user", f"Code to fix:\n```{language}\n{code[:3000]}\n```")

    # ── 流水线上下文 ──
    pipeline_ctx = {"code": code, "language": language, "file_path": code_path}

    completed_steps = []
    failed_steps = []
    results: Dict[str, Any] = {}
    injected_skills: set = set()  # 本次管线真实注入过的 skill（效果归因用）

    # ── Step 5: 动态 Agent 流水线 ──

    for i, step in enumerate(agent_plan):
        agent_name = step["agent"]
        task = step["task"]
        logger.info(f"[Pipeline:{session_id}] Step {i+1}/{len(agent_plan)}: {agent_name}")
        await tp.update_todo(plan.plan_id, i, status="in_progress")

        # ── 协作协议 1：Reviewer ↔ Analyzer 讨论共识（Bug 真假判定） ──
        if agent_name == "bug-analyzer" and "code-reviewer" in results:
            disc_result = await _run_discussion(session_id, results, pipeline_ctx, comm_bus)
            if disc_result is not None:
                results["discussion"] = disc_result

        # HITL 检查: 是否需要在此步骤前中断
        if agent_name in hitl.get_interrupt_before_nodes():
            logger.info(f"[Pipeline:{session_id}] HITL interrupt before: {agent_name}")
            # 记录打断（异步模式下通过 HITL API 恢复）

        # ── 协作协议 2：Fixer ↔ Validator 反馈循环（验证 + 打回重改，替换独立验证） ──
        use_feedback = (agent_name == "test-validator" and "code-fixer" in results)

        if use_feedback:
            result = await _run_feedback_loop(session_id, results, pipeline_ctx, comm_bus)
            results[agent_name] = result
        else:
            # ── 动态加载匹配的 Skill ──
            extra_skills = {}
            if skill_manager and skill_router and agent_name in skill_assignments:
                for skill_name in skill_assignments.get(agent_name, []):
                    content = skill_manager.load_full_skill(skill_name)
                    if content:
                        extra_skills[skill_name] = content
                        injected_skills.add(skill_name)
                        logger.info(
                            f"[Pipeline:{session_id}] {agent_name} ← 动态加载 Skill: {skill_name}"
                        )

            # ── 构建 Agent 可调用的 Skill 管理工具（skill 机制关闭时不注入）──
            if skill_manager is not None:
                from agent.skills.tools import SkillToolsHandler, build_skill_tools_for_agent
                skill_handler = SkillToolsHandler(skill_manager)
                skill_tools = build_skill_tools_for_agent(skill_handler)
            else:
                skill_tools = {}

            # 创建 SubAgent（带上下文隔离 + 动态 Skill + Skill 管理工具）
            sub = SubAgent(
                definition=registry.get(agent_name),
                task_prompt=task,
                context={**pipeline_ctx, "step_index": i, "total_steps": len(agent_plan)},
                isolation=iso,
                parent_boundary=root,
                compressor=compressor,
                max_iterations=2,
                tools=skill_tools,
                extra_skills=extra_skills,
            )

            # 执行
            result = await sub.run()
            results[agent_name] = result

        # ── 实时 Skill 分配更新：Agent 新建/更新了 Skill → 下游立即可用 ──
        if result.success and skill_manager and skill_router:
            for step in result.steps:
                action = step.get("action", "")
                action_detail = step.get("action_detail", "")
                # 从 ReAct 步骤中检测 create_skill / update_skill 调用
                if action in ("create_skill", "update_skill"):
                    # 从 action_detail 或 step result 中提取 skill_name
                    step_result = step.get("result", {})
                    if isinstance(step_result, dict) and step_result.get("success"):
                        skill_data = step_result.get("skill", {})
                        skill_name = skill_data.get("name", "")
                    else:
                        # 回退：从 action_detail 中解析
                        import re as _re
                        m = _re.search(r"['\"]?name['\"]?\s*[:=]\s*['\"]([^'\"]+)", str(action_detail))
                        skill_name = m.group(1) if m else ""
                    if skill_name:
                        fm = skill_manager.get_frontmatter(skill_name)
                        if fm:
                            matched = await skill_router.route(fm)
                            new_assignments = []
                            for a in matched.agents:
                                if skill_name not in skill_assignments.get(a, []):
                                    skill_assignments.setdefault(a, []).append(skill_name)
                                    new_assignments.append(a)
                            if new_assignments:
                                logger.info(
                                    f"[Pipeline:{session_id}] 实时分配: "
                                    f"'{skill_name}' → {new_assignments}"
                                )

        # 轨迹记录
        traj_store.record_think(session_id, agent_name, {
            "step": i + 1,
            "task": task,
            "success": result.success,
        })
        traj_store.record_act(session_id, agent_name, "execute", {
            # 轨迹是归纳的学习数据，不是展示字段——[:500] 会把 fixer 的
            # JSON 报告拦腰截断（截断链反模式的"轨迹展示"环）。完整修复
            # 产物另存 final_result.fixed_code/patch。
            "report": (result.report or "")[:2000],
            "step_count": result.step_count,
            "duration": result.duration,
        })

        # 更新计划
        if result.success:
            await tp.update_todo(plan.plan_id, i, status="completed",
                               result={"report": (result.report or "")[:300], "agent": agent_name})
            completed_steps.append(agent_name)
        else:
            await tp.update_todo(plan.plan_id, i, status="failed",
                               result={"error": (result.error or "unknown"), "agent": agent_name})
            failed_steps.append(agent_name)

        # 传递上下文到下一步
        pipeline_ctx[f"{agent_name}_report"] = (result.report or "")[:500]
        compressor.add_message("assistant", f"[{agent_name}] {(result.report or '')[:500]}")

    # ── Step 6: 保存最终状态 ──
    await tp.save_agent_state(session_id, {
        "code": code[:1000],
        "language": language,
        "plan_id": plan.plan_id,
        "completed_steps": completed_steps,
        "failed_steps": failed_steps,
        # results 里混有协议产物（discussion/feedback_loop 为纯 dict），需防御
        "results": {k: ({"success": v.success, "report": (v.report or "")[:300]}
                        if hasattr(v, "success")
                        else {"kind": "protocol",
                              "success": bool(v.get("agreed", v.get("success")))})
                    for k, v in results.items()},
    })

    # （轨迹落盘移到 final_fix 计算之后——完整修复产物 + skills_used 一起落，见下方）

    # ── Step 7: 记忆存储 ──
    await memory.remember_fact(session_id, "code_path", code_path)
    await memory.remember_fact(session_id, "language", language)
    await memory.remember_fact(session_id, "success", str(len(failed_steps) == 0))

    # ── 返回结果（支持动态 Agent 列表 + 旧前端兼容）──
    def _ok(r) -> bool: return r.success if hasattr(r, 'success') else False
    def _txt(r) -> str: return (r.report or "")[:800] if hasattr(r, 'report') else ""

    final_plan = await tp.get_plan(plan.plan_id)

    # 抽取各 Agent 结果（如果执行了的话）
    review_r = results.get("code-reviewer")
    analysis_r = results.get("bug-analyzer")
    fixer_r = results.get("code-fixer")
    validator_r = results.get("test-validator")

    review_report = _txt(review_r)
    analysis_report = _txt(analysis_r)
    fix_report = _txt(fixer_r)
    validation_report = _txt(validator_r)

    # 动态 steps 列表（只包含实际执行了的 Agent）
    dynamic_steps = []
    for step in agent_plan:
        agent = step["agent"]
        r = results.get(agent)
        dynamic_steps.append({
            "step": agent,
            "title": step["title"],
            "success": _ok(r),
            "report": _txt(r)[:300],
        })

    # ── 最终修复产物（机器可读、全长、不截断）──
    # 优先取 feedback loop 的 final_patch（validator 确认过的版本），
    # 其次解析 fixer 原始报告。旧 bug：这两个字段曾等于 fix_report（[:800]
    # 截断的 JSON 原文），Defect4J 风格测试执行裁判拿到残缺代码必然 compile_error。
    final_fix = {"patch": "", "fixed_code": ""}
    fb_res = results.get("feedback_loop")
    if isinstance(fb_res, dict):
        fp = fb_res.get("final_patch")
        if isinstance(fp, dict):
            final_fix = {"patch": str(fp.get("patch") or ""),
                         "fixed_code": str(fp.get("fixed_code") or "")}
        elif isinstance(fp, str):
            final_fix = _parse_fix_payload(fp)
    if not (final_fix["patch"] or final_fix["fixed_code"]):
        final_fix = _parse_fix_payload(getattr(fixer_r, "report", "") or "")

    # ── diff → 完整代码重放 ──
    # 真实模型经常只回 unified diff（fixed_code 为空或本身就是 diff 文本），
    # 下游（web「修复后代码」/ MCP run_java_tests 硬裁判 / 评测）拿到 diff
    # 直接写盘必然 compile_error。这里拿原始 code 重放，保证 fixed_code
    # 是完整可编译源码。重放失败（行号对不上）保持原样，不喂错文件。
    from agent.code_extract import (apply_unified_diff, graft_method,
                                    has_class_decl, looks_like_diff, strip_code_fence)
    fc = final_fix.get("fixed_code") or ""
    if "```" in fc:
        fc = strip_code_fence(fc)
    if looks_like_diff(fc):
        replayed = apply_unified_diff(code, fc)
        if replayed:
            fc = replayed
    if not fc:
        pt = final_fix.get("patch") or ""
        if looks_like_diff(pt):
            replayed = apply_unified_diff(code, pt)
            if replayed:
                fc = replayed
        elif "```" in pt:
            fc = strip_code_fence(pt)
    # ── 方法级片段 → 嫁接回完整类 ──
    # live 实测的又一种输出形状：模型只回修好的方法（无 class 声明），
    # 按方法名嫁接回原始类。嫁接失败保持原样（宁可回片段也不拼半截文件）。
    if fc and not has_class_decl(fc) and has_class_decl(code):
        fc = graft_method(code, fc) or fc
    if fc:
        final_fix["fixed_code"] = fc

    # ── 轨迹落盘（放在 final_fix 之后：完整修复产物一起落盘）──
    # 轨迹是 SkillInducer 的学习数据：fixed_code/patch 给 few-shot 示例，
    # skills_used 给硬裁判效果归因（apply_hard_verdict → record_outcome），
    # bug_type 给归纳分组（不再全落 multi-agent-fix 大杂烩）。
    traj_store.save_task_trajectory(
        session_id,
        success=len(failed_steps) == 0,
        final_result={
            "bug_type": _classify_bug_type(description, review_report or fix_report),
            "bug_location": code_path,
            # SubAgentResult 没有 .get —— 旧写法 hasattr(x,'get') 恒 False 导致两字段恒空
            "root_cause": ((getattr(analysis_r, "report", "") or "")
                           or (getattr(review_r, "report", "") or ""))[:400],
            "fix_suggestion": (getattr(fixer_r, "report", "") or "")[:200],
            "fixed_code": (final_fix.get("fixed_code") or "")[:6000],
            "patch": (final_fix.get("patch") or "")[:3000],
            "skills_used": sorted(injected_skills),
        }
    )

    return {
        # 新字段
        "task_id": session_id,
        "session_id": session_id,
        "status": "completed" if len(failed_steps) == 0 else "partial",
        "progress": final_plan.progress if final_plan else 1.0,
        "plan_title": plan.title,
        "completed_steps": completed_steps,
        "failed_steps": failed_steps,
        "agent_plan": [{"agent": s["agent"], "title": s["title"]} for s in agent_plan],
        "agent_results": {k: {"success": _ok(v), "report": _txt(v)[:500]} for k, v in results.items()},
        # 旧前端兼容字段（始终包含，可能为空）
        "success": len(failed_steps) == 0,
        "review_result": {"success": _ok(review_r), "report": review_report},
        "analysis_result": {"success": _ok(analysis_r), "report": analysis_report},
        "fix_result": {"success": _ok(fixer_r), "report": fix_report},
        "validation_result": {"success": _ok(validator_r), "report": validation_report},
        "review": {
            "bugs_found": 1 if review_report else 0,
            "candidates": [{"location": code_path, "type": "bug", "severity": "HIGH", "description": review_report[:200]}],
            "code_quality": "needs_fix",
        },
        "discussion": _discussion_payload(results, analysis_report),
        "analysis": {
            "bug_location": code_path,
            "bug_type": "bug",
            "root_cause": analysis_report[:300],
            "fix_suggestion": fix_report[:300],
            "confidence": 0.9 if _ok(analysis_r) else 0.5,
        },
        "patch": final_fix["patch"] or final_fix["fixed_code"] or fix_report,
        "fixed_code": final_fix["fixed_code"] or final_fix["patch"] or fix_report,
        "test_passed": _ok(validator_r),
        "total_steps": len(agent_plan),
        "steps": dynamic_steps,
        "error": None if len(failed_steps) == 0 else f"Failed: {failed_steps}",
        "created_at": datetime.now().isoformat(),
        "completed_at": datetime.now().isoformat(),
    }


# ═══════════════════════════════════════════════════════════════
# API Endpoints
# ═══════════════════════════════════════════════════════════════

# ── Auth ────────────────────────────────────────────────────────

@app.post("/api/register")
async def register(user: UserRegister):
    if _kv_get(f"user:{user.username}", "password"):
        raise HTTPException(400, "User already exists")
    _kv_set(f"user:{user.username}", "password", _hash_pwd(user.password))
    if user.email:
        _kv_set(f"user:{user.username}", "email", user.email)
    return {"status": "registered", "username": user.username}


@app.post("/api/login")
async def login(user: UserLogin):
    stored = _kv_get(f"user:{user.username}", "password")
    if not stored:
        raise HTTPException(401, "User not found")
    if stored != _hash_pwd(user.password):
        raise HTTPException(401, "Wrong password")
    payload = {
        "sub": user.username,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS),
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
    return {"status": "success", "token": token, "username": user.username}


# ── Bug Fix ─────────────────────────────────────────────────────

@app.post("/api/bug/submit")
async def submit_bug(
    bug: BugSubmitRequest,
    username: str = Depends(get_current_user),
):
    """提交 Bug 修复任务（异步后台执行）"""
    task_id = f"task_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    session_id = f"session-{task_id}"

    _kv_set(f"task:{task_id}", "session_id", session_id)
    _kv_set(f"task:{task_id}", "username", username)
    _kv_set(f"task:{task_id}", "code", bug.code[:2000])
    _kv_set(f"task:{task_id}", "language", bug.language)
    _kv_set(f"task:{task_id}", "description", bug.description or "")
    _kv_set(f"task:{task_id}", "file_path", bug.file_path or "")
    _kv_set(f"task:{task_id}", "severity", bug.severity or "MEDIUM")
    _kv_set(f"task:{task_id}", "status", "pending")
    _kv_set(f"task:{task_id}", "created_at", datetime.now().isoformat())

    # 后台异步执行
    asyncio.create_task(_execute_task_async(task_id, session_id, bug))

    return {
        "status": "submitted",
        "task_id": task_id,
        "session_id": session_id,
        "message": "Task submitted. Poll GET /api/bug/task/{task_id} for results.",
    }


# ── 离线 memory（做梦）触发 ─────────────────────────────────────

_last_dream_date: Optional[str] = None


async def _maybe_run_dream(force: bool = False):
    """每日任务结束后触发一次离线「做梦」整理。

    对应 Simon Zheng 的指导：统计机制 = memory，触发时机 = 每日任务结束后。
    - 低频 skill 归档到 ARCHIVED（外置记忆，不参与默认发现）
    - 归档后重新变热的 skill 恢复到原 scope
    - 每天只跑一次（用 Redis/in-memory 记录上次日期，跨重启不重复）
    - force=True 时跳过日期守卫（手动触发/调试用）
    """
    global _last_dream_date
    today = datetime.now().strftime("%Y-%m-%d")
    if not force:
        if _last_dream_date == today:
            return None
        if _kv_get("skill:dream:meta", "last_date") == today:
            _last_dream_date = today
            return None

    from agent.skills.offline_memory import SkillDreamer
    try:
        comps = await _init_components()
        mgr = comps.get("skill_manager")
        if mgr is None:
            return None
        # dream 涉及同步 Redis 读，放线程池避免阻塞事件循环
        report = await asyncio.to_thread(SkillDreamer(mgr).dream)
        _kv_set("skill:dream:meta", "last_date", today)
        _kv_set("skill:dream:meta", "last_summary", report["summary"])
        _last_dream_date = today
        logger.info(f"[Dream] {report['summary']}")

        # ── 升级路线①（AWM）：生命周期整理后，从成功轨迹归纳候选 skill ──
        # 只学 Validator 判定成功的轨迹；产物入 DRAFT，不参与默认发现，待审晋升。
        # 默认模板模式（零成本、确定性）；归纳失败绝不影响 dream 主流程。
        try:
            from agent.skills.trajectory_induction import SkillInducer
            induce_report = await SkillInducer(mgr).induce()
            report["induce"] = induce_report["summary"]
            _kv_set("skill:dream:meta", "last_induce_summary", induce_report["summary"])
            logger.info(f"[Induce] {induce_report['summary']}")
        except Exception as ie:
            logger.warning(f"[Induce] skipped: {ie}")

        return report
    except Exception as e:
        logger.warning(f"[Dream] skipped: {e}")
        return None


async def _execute_task_async(task_id: str, session_id: str, bug: BugSubmitRequest):
    """后台执行任务并更新状态"""
    try:
        _kv_set(f"task:{task_id}", "status", "running")

        result = await _run_full_pipeline(
            code=bug.code,
            language=bug.language,
            session_id=session_id,
            description=bug.description or "",
            file_path=bug.file_path or "",
        )

        # 序列化完整结果到 Redis（前端轮询时需要）
        _kv_set(f"task:{task_id}", "status", result["status"])
        _kv_set(f"task:{task_id}", "progress", str(result["progress"]))
        _kv_set(f"task:{task_id}", "completed_steps", json.dumps(result["completed_steps"]))
        _kv_set(f"task:{task_id}", "failed_steps", json.dumps(result["failed_steps"]))
        _kv_set(f"task:{task_id}", "completed_at", datetime.now().isoformat())
        # 旧前端兼容字段
        _kv_set(f"task:{task_id}", "success", str(result.get("success", False)))
        _kv_set(f"task:{task_id}", "test_passed", str(result.get("test_passed", False)))
        _kv_set(f"task:{task_id}", "patch", str(result.get("patch", ""))[:1000])
        _kv_set(f"task:{task_id}", "fixed_code", str(result.get("fixed_code", ""))[:1000])
        _kv_set(f"task:{task_id}", "bug_location", str(result.get("analysis", {}).get("bug_location", "")))
        _kv_set(f"task:{task_id}", "bug_type", str(result.get("analysis", {}).get("bug_type", "")))
        _kv_set(f"task:{task_id}", "root_cause", str(result.get("analysis", {}).get("root_cause", ""))[:500])
        _kv_set(f"task:{task_id}", "fix_suggestion", str(result.get("analysis", {}).get("fix_suggestion", ""))[:500])
        _kv_set(f"task:{task_id}", "confidence", str(result.get("analysis", {}).get("confidence", "")))
        _kv_set(f"task:{task_id}", "total_steps", str(result.get("total_steps", 0)))
        _kv_set(f"task:{task_id}", "steps", json.dumps(result.get("steps", []), ensure_ascii=False))
        if result.get("review"):
            _kv_set(f"task:{task_id}", "review_result", json.dumps(result["review"], ensure_ascii=False))
        if result.get("analysis"):
            _kv_set(f"task:{task_id}", "analysis_result", json.dumps(result["analysis"], ensure_ascii=False))
        if result.get("error"):
            _kv_set(f"task:{task_id}", "error", result["error"])
        # 完整结果快照
        _kv_set(f"task:{task_id}", "full_result", json.dumps(result, ensure_ascii=False, default=str))

        logger.info(f"[Task:{task_id}] Completed: {result['status']}")
    except Exception as e:
        logger.exception(f"[Task:{task_id}] Failed: {e}")
        _kv_set(f"task:{task_id}", "status", "failed")
        _kv_set(f"task:{task_id}", "error", str(e))
    finally:
        # 任务结束（无论成败）→ 触发离线做梦整理
        await _maybe_run_dream()


@app.post("/api/bug/submit-sync")
async def submit_bug_sync(
    bug: BugSubmitRequest,
    username: str = Depends(get_current_user),
):
    """提交 Bug 并同步等待结果（适合快速测试）"""
    task_id = f"task_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    session_id = f"session-{task_id}"

    _kv_set(f"task:{task_id}", "session_id", session_id)
    _kv_set(f"task:{task_id}", "username", username)
    _kv_set(f"task:{task_id}", "status", "running")
    _kv_set(f"task:{task_id}", "created_at", datetime.now().isoformat())

    try:
        result = await _run_full_pipeline(
            code=bug.code,
            language=bug.language,
            session_id=session_id,
            description=bug.description or "",
            file_path=bug.file_path or "",
        )
        result["task_id"] = task_id
        # 存储完整字段到 Redis
        _kv_set(f"task:{task_id}", "status", result["status"])
        _kv_set(f"task:{task_id}", "completed_at", datetime.now().isoformat())
        _kv_set(f"task:{task_id}", "success", str(result.get("success", False)))
        _kv_set(f"task:{task_id}", "test_passed", str(result.get("test_passed", False)))
        _kv_set(f"task:{task_id}", "patch", str(result.get("patch", ""))[:1000])
        _kv_set(f"task:{task_id}", "fixed_code", str(result.get("fixed_code", ""))[:1000])
        _kv_set(f"task:{task_id}", "root_cause", str(result.get("analysis", {}).get("root_cause", ""))[:500])
        _kv_set(f"task:{task_id}", "confidence", str(result.get("analysis", {}).get("confidence", "")))
        _kv_set(f"task:{task_id}", "total_steps", str(result.get("total_steps", 0)))
        _kv_set(f"task:{task_id}", "steps", json.dumps(result.get("steps", []), ensure_ascii=False))
        _kv_set(f"task:{task_id}", "full_result", json.dumps(result, ensure_ascii=False, default=str))
        await _maybe_run_dream()
        return result
    except Exception as e:
        logger.exception(f"[Task:{task_id}] Failed")
        _kv_set(f"task:{task_id}", "status", "failed")
        _kv_set(f"task:{task_id}", "error", str(e))
        raise HTTPException(500, str(e))


@app.get("/api/bug/task/{task_id}")
async def get_task(task_id: str):
    """查询任务状态和结果"""
    data = _kv_getall(f"task:{task_id}")
    if not data:
        raise HTTPException(404, "Task not found")

    # 如果有完整快照，直接返回
    full = data.get("full_result", "")
    if full:
        try:
            result = json.loads(full)
            result["task_id"] = task_id
            return result
        except json.JSONDecodeError:
            pass

    # 回退：从 Redis 字段拼装
    return {
        "task_id": task_id,
        "status": data.get("status", "unknown"),
        "success": data.get("success", "False") == "True",
        "test_passed": data.get("test_passed", "False") == "True",
        "patch": data.get("patch", ""),
        "fixed_code": data.get("fixed_code", ""),
        "review": json.loads(data.get("review_result", "{}")),
        "analysis": {
            "bug_location": data.get("bug_location", ""),
            "bug_type": data.get("bug_type", ""),
            "root_cause": data.get("root_cause", ""),
            "fix_suggestion": data.get("fix_suggestion", ""),
            "confidence": data.get("confidence", ""),
        },
        "total_steps": int(data.get("total_steps", "0") or "0"),
        "steps": json.loads(data.get("steps", "[]")),
        "completed_steps": json.loads(data.get("completed_steps", "[]")),
        "failed_steps": json.loads(data.get("failed_steps", "[]")),
        "created_at": data.get("created_at", ""),
        "completed_at": data.get("completed_at", ""),
        "error": data.get("error"),
    }


@app.get("/api/bug/tasks")
async def list_tasks(
    username: str = Query(None),
    status: str = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """列出任务"""
    tasks = []
    keys = _kv_keys("task:*")
    for key in keys:
        task_id = key.replace("task:", "") if isinstance(key, str) else key.decode()
        data = _kv_getall(key) if isinstance(key, str) else _kv_getall(key.decode())
        if username and data.get("username") != username:
            continue
        if status and data.get("status") != status:
            continue
        tasks.append({"task_id": task_id, **data})
    tasks.sort(key=lambda t: t.get("created_at", ""), reverse=True)
    return {"tasks": tasks[:limit], "total": len(tasks)}


@app.get("/api/bug/tasks/{username}")
async def list_tasks_by_user(username: str):
    """列出用户的所有任务（兼容旧 API 路径格式）"""
    tasks = []
    keys = _kv_keys("task:*")
    for key in keys:
        k = key.replace("task:", "") if isinstance(key, str) else key.decode()
        data = _kv_getall(key) if isinstance(key, str) else _kv_getall(key.decode())
        if data.get("username") == username:
            data["task_id"] = k
            tasks.append(data)
    tasks.sort(key=lambda t: t.get("created_at", ""), reverse=True)
    return {"tasks": tasks}


@app.post("/api/bug/analyze")
async def analyze_bug(bug: BugSubmitRequest, username: str = Depends(get_current_user)):
    """分析 Bug（兼容旧 API，等同于 submit-sync）"""
    return await submit_bug_sync(bug, username)


@app.post("/api/bug/fix")
async def fix_bug(bug: BugSubmitRequest, username: str = Depends(get_current_user)):
    """修复 Bug（兼容旧 API，等同于 submit-sync）"""
    return await submit_bug_sync(bug, username)


# ── HITL (Human-in-the-Loop) ────────────────────────────────────

@app.get("/api/hitl/pending")
async def list_pending_hitl():
    """列出所有待处理的 HITL 请求"""
    comp = await _init_components()
    hitl = comp["hitl"]

    pending = []
    for req in hitl._pending_approvals.values():
        pending.append({
            "request_id": req.request_id,
            "type": "approval",
            "action": req.action,
            "detail": req.detail,
            "severity": req.severity,
            "created_at": req.created_at,
            "timeout": req.timeout,
        })
    for req in hitl._pending_data_requests.values():
        pending.append({
            "request_id": req.request_id,
            "type": "data_request",
            "question": req.question,
            "context": req.context,
            "created_at": req.created_at,
        })
    return {"pending": pending, "count": len(pending)}


@app.post("/api/hitl/approve")
async def hitl_approve(req: HITLApproveRequest):
    """批准或拒绝 HITL 审批请求"""
    comp = await _init_components()
    hitl = comp["hitl"]

    allowed = ["approved", "rejected", "modified"]
    if req.decision not in allowed:
        raise HTTPException(400, f"Decision must be one of {allowed}")

    success = hitl.submit_approval(req.approval_id, req.decision, req.comment)
    if not success:
        raise HTTPException(404, "Approval request not found or already processed")

    logger.info(f"[HITL] Approval {req.approval_id}: {req.decision} by human")
    return {"status": "ok", "decision": req.decision}


@app.post("/api/hitl/data")
async def hitl_submit_data(req: HITLDataRequest):
    """提交 HITL 数据补充"""
    comp = await _init_components()
    hitl = comp["hitl"]

    success = hitl.submit_data_response(req.request_id, req.answer, req.metadata or {})
    if not success:
        raise HTTPException(404, "Data request not found or already answered")

    logger.info(f"[HITL] Data submitted for {req.request_id}")
    return {"status": "ok"}


# ── Session Resume ──────────────────────────────────────────────

@app.post("/api/session/resume")
async def resume_session(req: ResumeRequest):
    """恢复崩溃前未完成的会话"""
    comp = await _init_components()
    tp = comp["tp"]

    try:
        result = await tp.resume_session(req.session_id)
        return {
            "status": "ok",
            "resumable": result["resumable"],
            "plan": {
                "title": result["plan"].title,
                "current_step": result["plan"].current_step,
                "total_steps": result["plan"].total_steps,
                "progress": result["plan"].progress,
            },
            "state": result["state"],
            "pending_steps": [
                t.title for t in result["plan"].todos
                if t.status.value not in ("completed", "skipped")
            ],
        }
    except Exception as e:
        raise HTTPException(500, f"Resume failed: {e}")


@app.get("/api/session/list")
async def list_sessions():
    """列出所有可恢复的会话"""
    comp = await _init_components()
    tp = comp["tp"]

    plans = await tp.get_pending_plans()
    return {
        "sessions": [
            {
                "plan_id": p.plan_id,
                "title": p.title,
                "progress": p.progress,
                "current_step": p.current_step,
                "total_steps": p.total_steps,
                "created_at": p.created_at,
            }
            for p in plans
        ],
        "total": len(plans),
    }


# ── System Status ───────────────────────────────────────────────

@app.get("/api/health")
async def health():
    """健康检查 + 组件状态"""
    try:
        comp = await _init_components()
        tp = comp["tp"]
        registry = comp["registry"]
        stats = await tp.get_stats()

        return {
            "status": "healthy",
            "version": "3.0.0",
            "uptime_seconds": time.time() - _start_time,
            "redis": "connected" if _redis else "memory_fallback",
            "components": {
                "composite_backend": "active",
                "context_isolation": "active",
                "context_compressor": "active",
                "hitl_manager": "active",
                "task_persistence": f"active (backend={stats['storage_backend']})",
                "agent_registry": f"active ({len(registry.list_briefs())} agents)",
                "communication_bus": "active",
                "hierarchical_memory": "active",
                "trajectory_store": "active",
                "sub_agent_runtime": "active",
            },
            "stats": {
                "total_plans": stats["total_plans"],
                "pending_plans": stats["pending_plans"],
            },
        }
    except Exception as e:
        return {"status": "degraded", "error": str(e)}


@app.get("/api/stats")
async def system_stats():
    """系统统计信息"""
    comp = await _init_components()
    tp = comp["tp"]
    registry = comp["registry"]
    hitl = comp["hitl"]

    tp_stats = await tp.get_stats()
    tasks = _kv_keys("task:*")

    return {
        "tasks": {
            "total": len(tasks),
            "completed": sum(1 for k in tasks if _kv_get(k, "status") == "completed"),
            "failed": sum(1 for k in tasks if _kv_get(k, "status") == "failed"),
            "pending": sum(1 for k in tasks if _kv_get(k, "status") == "pending"),
            "running": sum(1 for k in tasks if _kv_get(k, "status") == "running"),
        },
        "persistence": {
            "total_plans": tp_stats["total_plans"],
            "pending_plans": tp_stats["pending_plans"],
            "storage_backend": tp_stats["storage_backend"],
        },
        "agents": {
            "registered": len(registry.list_briefs()),
            "types": [b.split(" ")[0] for b in registry.list_briefs()],
        },
        "hitl": {
            "approval_log_count": len(hitl.get_approval_log()),
            "pending_approvals": len(getattr(hitl, '_pending_approvals', {})),
        },
    }


# ── 离线 memory（做梦）──

@app.post("/api/skills/dream")
async def trigger_dream(force: bool = False):
    """手动触发一次离线「做梦」整理。

    默认走每日守卫（今天已跑过则跳过）；force=true 强制重跑，用于调试。
    """
    report = await _maybe_run_dream(force=force)
    if report is None:
        return {
            "status": "already_run_today",
            "hint": "pass force=true to re-run",
            "last_summary": _kv_get("skill:dream:meta", "last_summary"),
        }
    return {"status": "ok", **report}


# ── 轨迹归纳（AWM 路线：自我进化闭环最后一环）──

@app.post("/api/skills/induce")
async def trigger_induce(min_support: int = 1, use_llm: bool = False):
    """从成功修复轨迹归纳候选 Skill（AWM: Agent Workflow Memory 路线）。

    - 只学 success=True 的轨迹（Validator 判定 = AWM 的 correct-only 过滤器）
    - 产物入 DRAFT scope：不参与默认发现，审核后 promote 晋升
    - use_llm=true 用 LLM 精炼 body（需 .env 的 API key）；默认模板模式（零成本、确定性）
    - min_support: 一个 bug_type 分组至少几条成功轨迹才归纳（生产建议 2-3）
    """
    comps = await _init_components()
    mgr = comps.get("skill_manager")
    if mgr is None:
        raise HTTPException(status_code=503, detail="SkillManager not available")

    llm_config = None
    if use_llm:
        llm_config = {
            "api_key": os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY"),
            "base_url": os.environ.get("DEEPSEEK_BASE_URL") or os.environ.get("OPENAI_BASE_URL"),
            "model": os.environ.get("INDUCE_MODEL", "deepseek-chat"),
        }

    from agent.skills.trajectory_induction import SkillInducer
    report = await SkillInducer(mgr, min_support=min_support, llm_config=llm_config).induce()
    return {"status": "ok", **report}


@app.get("/api/skills/drafts")
async def list_draft_skills():
    """列出待审核的自动归纳候选 Skill（DRAFT scope）。"""
    comps = await _init_components()
    mgr = comps.get("skill_manager")
    if mgr is None:
        raise HTTPException(status_code=503, detail="SkillManager not available")
    from agent.skills.progressive import SkillScope
    fms = mgr.list_frontmatters(include_draft=True)
    return {"drafts": [f.to_dict() for f in fms if f.scope == SkillScope.DRAFT]}


@app.post("/api/skills/{name}/promote")
async def promote_skill_api(name: str):
    """审核通过：DRAFT 候选 Skill 晋升到 USER（此后参与默认发现与路由）。"""
    comps = await _init_components()
    mgr = comps.get("skill_manager")
    if mgr is None:
        raise HTTPException(status_code=503, detail="SkillManager not available")
    if not mgr.promote_skill(name):
        raise HTTPException(status_code=404, detail=f"draft skill not found: {name}")
    return {"status": "ok", "skill": name, "new_scope": "user"}


# ── SPA 托管 ────────────────────────────────────────────────────

@app.get("/")
async def root():
    index_path = _frontend_dist / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return {
        "name": "OpenHarness BugFix Agent v3.0",
        "description": "Multi-Agent Bug Fix System — 15+ Integrated Components",
        "components": [
            "CompositeBackend", "ContextIsolation", "ContextCompressor",
            "HITLManager", "TaskPersistence",
            "AgentRegistry", "SubAgent", "CommunicationBus",
            "HierarchicalMemory", "TrajectoryStore",
        ],
        "endpoints": {
            "submit": "POST /api/bug/submit",
            "submit_sync": "POST /api/bug/submit-sync",
            "task": "GET /api/bug/task/{task_id}",
            "tasks": "GET /api/bug/tasks",
            "hitl_pending": "GET /api/hitl/pending",
            "hitl_approve": "POST /api/hitl/approve",
            "hitl_data": "POST /api/hitl/data",
            "session_resume": "POST /api/session/resume",
            "session_list": "GET /api/session/list",
            "health": "GET /api/health",
            "stats": "GET /api/stats",
            "docs": "/docs",
        },
    }


@app.get("/{path:path}")
async def spa_fallback(path: str):
    index_path = _frontend_dist / "index.html"
    if index_path.exists() and not path.startswith("api/") and path not in ("docs", "redoc", "openapi.json"):
        return FileResponse(index_path)
    raise HTTPException(404, "Not found")


# ═══════════════════════════════════════════════════════════════
# Main Entry Point
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("RELOAD", "").lower() == "true"

    print()
    print("╔══════════════════════════════════════════════╗")
    print("║  OpenHarness BugFix Agent v3.0               ║")
    print("║  15+ Components Integrated                   ║")
    print("╠══════════════════════════════════════════════╣")
    print(f"║  API:      http://{host}:{port}              ║")
    print(f"║  Docs:     http://{host}:{port}/docs         ║")
    print(f"║  Health:   http://{host}:{port}/api/health   ║")
    print(f"║  Reload:   {str(reload):20}     ║")
    print("╚══════════════════════════════════════════════╝")
    print()

    uvicorn.run(
        "server:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )
