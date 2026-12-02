"""BugFix Agent 评估 harness（升级路线⑦）—— 2×2 机制对照实验。

    维度: skills on/off × compression on/off → 4 个 cell
    每个 cell 跑同一组固定任务（描述无歧义 → 规划走规则路径，不引入 LLM 噪声）

指标（每 cell）:
  - 任务成功率 / 规划的 Agent 数
  - LLM 调用次数、估算 token（chars/4，跨 cell 口径一致）
  - 墙钟耗时
  - 压缩触发次数、压缩前后 token、节省量
  - Skill 注入次数（load_full_skill 命中）

两种模式:
  --mock   确定性假 LLM（零成本、离线、可重复；验证机制管线本身）
  默认     真实 LLM（读 .env 的 DEEPSEEK/OPENAI key；测机制的真实边际贡献）

副产物: 评估会话（session_id 前缀 eval-）会写入真实轨迹文件，
可直接作为 POST /api/skills/induce 的归纳素材（① 轨迹归纳的演示数据）。

用法:
  python scripts/run_eval_harness.py --mock
  python scripts/run_eval_harness.py            # 真实 LLM
"""
import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── 固定评估任务（描述关键词无歧义 → _plan_agents 规则路径）──
BENCH_TASKS = [
    {"name": "full-4agent",   "desc": "全面检查并修复这段代码的所有Bug，然后验证修复结果", "expected_agents": 4},
    {"name": "fix-3agent",    "desc": "审查代码漏洞并修复，然后验证",                     "expected_agents": 3},
    {"name": "analyze-2agent","desc": "分析这段代码Bug的根因和影响范围",                   "expected_agents": 2},
    {"name": "review-1agent", "desc": "审查这段代码",                                     "expected_agents": 1},
]

# 植入 3 个 bug 的 Java 样本（构造器不校验除零 / 整数除法 / equals 只比分子且不判空）
TEST_CODE = """public class BigFraction {
    private final long numerator;
    private final long denominator;

    public BigFraction(long n, long d) {
        numerator = n;
        denominator = d;   // BUG: d==0 不校验
    }

    public double toDouble() {
        return numerator / denominator;   // BUG: 整数除法丢精度
    }

    public boolean equalsValue(BigFraction other) {
        return this.numerator == other.numerator;   // BUG: 只比分子; other 可能为 null
    }
}
"""


class Tracer:
    """每 cell 重置的计数器。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.llm_calls = 0
        self.in_chars = 0
        self.out_chars = 0
        self.skill_loads = 0
        self.compressions = 0
        self.orig_tokens = 0
        self.summary_tokens = 0

    def as_dict(self):
        return {
            "llm_calls": self.llm_calls,
            "est_input_tokens": self.in_chars // 4,
            "est_output_tokens": self.out_chars // 4,
            "skill_loads": self.skill_loads,
            "compressions": self.compressions,
            "compressed_tokens": self.orig_tokens,
            "summary_tokens": self.summary_tokens,
            "tokens_saved": self.orig_tokens - self.summary_tokens,
        }


# ── mock LLM：确定性假响应 ──────────────────────────────────────

def make_mocks(tracer: Tracer):
    async def fake_sub_llm(self, messages):
        tracer.llm_calls += 1
        tracer.in_chars += sum(len(m.get("content", "")) for m in messages)
        system = messages[0].get("content", "") if messages else ""
        if "结构化报告" in system:  # _synthesize
            out = json.dumps({
                "report": f"[mock] {self.definition.name} 完成: {self.task_prompt[:60]}",
                "bug_type": "mock", "confidence": 0.9,
            }, ensure_ascii=False)
        else:  # _think → 直接 finalize
            out = json.dumps({
                "analysis": "[mock] 分析完成",
                "action": "finalize",
                "final_answer": f"[mock] {self.definition.name}: {self.task_prompt[:80]}",
            }, ensure_ascii=False)
        tracer.out_chars += len(out)
        return out

    async def fake_text_llm(prompt: str, max_tokens: int = 2000) -> str:
        tracer.llm_calls += 1
        tracer.in_chars += len(prompt)
        if "验证补丁" in prompt or "passed" in prompt:      # FeedbackProtocol
            out = '{"passed": true, "issues": [], "suggestions": [], "confidence": 0.95}'
        elif "agree" in prompt:                              # DiscussionProtocol
            out = ('{"agree": true, "reason": "[mock] 共识", "my_view": "同意",'
                   ' "consensus": "[mock] Bug 判定共识", "disagreement_point": "", "confidence": 0.9}')
        else:
            out = '{"result": "[mock]"}'
        tracer.out_chars += len(out)
        return out

    async def fake_comp_llm(self, messages):
        tracer.llm_calls += 1
        tracer.in_chars += sum(len(m.get("content", "")) for m in messages)
        # 固定短摘要：模拟「压缩后比原文短」这一事实（真摘要在 --real 由真 LLM 生成）。
        # 若回显原文会导致 summary_tokens > compressed_tokens（假节省为负），失真。
        out = "[mock 摘要] 已压缩历史上下文（保留关键结论）"
        tracer.out_chars += len(out)
        return out

    async def fake_llm_match(self, *a, **kw):
        tracer.llm_calls += 1
        return None  # 路由级联止步于 LLM 层之前

    return fake_sub_llm, fake_text_llm, fake_comp_llm, fake_llm_match


def make_wrappers(tracer: Tracer):
    """真实模式：只包一层计数，不改行为。"""
    from agent.delegation.sub_agent import SubAgent
    import server

    orig_sub = SubAgent._call_llm
    orig_text = server._call_llm_text

    async def wrapped_sub(self, messages):
        tracer.llm_calls += 1
        tracer.in_chars += sum(len(m.get("content", "")) for m in messages)
        out = await orig_sub(self, messages)
        tracer.out_chars += len(out or "")
        return out

    async def wrapped_text(prompt: str, max_tokens: int = 2000) -> str:
        tracer.llm_calls += 1
        tracer.in_chars += len(prompt)
        out = await orig_text(prompt, max_tokens)
        tracer.out_chars += len(out or "")
        return out

    return wrapped_sub, wrapped_text


def install(tracer: Tracer, mock: bool):
    """打补丁，返回恢复函数。"""
    from agent.delegation.sub_agent import SubAgent
    from agent.context_compressor import ContextCompressor
    from agent.skills.skill_router import SkillRouter
    from agent.skills.manager import SkillManager
    from agent.task_persistence import TaskPersistence
    import server

    undo = []

    def patch(obj, attr, new):
        undo.append((obj, attr, getattr(obj, attr)))
        setattr(obj, attr, new)

    # 中和 TaskPersistence 每次操作重探 Redis 的延迟（localhost→IPv6 连接超时，
    # 与被测机制 skills/compression 正交；file 后端本就不需要 Redis）
    async def fast_ensure_storage(self):
        return self._storage

    patch(TaskPersistence, "_ensure_storage", fast_ensure_storage)

    if mock:
        f_sub, f_text, f_comp, f_match = make_mocks(tracer)
        patch(SubAgent, "_call_llm", f_sub)
        patch(server, "_call_llm_text", f_text)
        patch(ContextCompressor, "_call_llm", f_comp)
        patch(SkillRouter, "_llm_match", f_match)
    else:
        w_sub, w_text = make_wrappers(tracer)
        patch(SubAgent, "_call_llm", w_sub)
        patch(server, "_call_llm_text", w_text)

    # 两种模式都追踪：压缩统计 + skill 注入计数
    orig_compress = ContextCompressor.compress

    async def traced_compress(self, force=False):
        d = await orig_compress(self, force=force)
        if d is not None:
            tracer.compressions += 1
            tracer.orig_tokens += d.original_tokens
            tracer.summary_tokens += d.summary_tokens
        return d

    patch(ContextCompressor, "compress", traced_compress)

    orig_load = SkillManager.load_full_skill

    def traced_load(self, name):
        c = orig_load(self, name)
        if c:
            tracer.skill_loads += 1
        return c

    patch(SkillManager, "load_full_skill", traced_load)

    def restore():
        for obj, attr, orig in reversed(undo):
            setattr(obj, attr, orig)

    return restore


# ── 死轴修复②：种一个 user 作用域技能 ───────────────────────────
# 内置技能全是 main 作用域，而 _init_components 只对 user/downloaded 做预分配
# （server.py: fm.scope.value in ("user","downloaded")）→ skill_assignments 恒空，
# 「技能注入」这条消融轴从未真正触发过。评测前临时种一条能路由到 code-reviewer
# 的 user 技能（4 个任务里 reviewer 都会跑），跑完即删，不污染仓库。
#
# 路由验证过：name 的连字符转空格 + description + tags 全小写后评分——
# tier1 命中「空指针」「null pointer」(+3 each)、「review」，score≥8 → confidence 0.95
# 走第一层关键词路由（不进 LLM 层）；description 刻意避开 code-reviewer 的
# exclude 词（修复/fix/补丁/patch/生成/generate），保证只分配给 reviewer。

EVAL_SKILL_NAME = "eval-null-pointer-review"
EVAL_SKILL_DESC = "审查空指针与null pointer风险，检查边界条件与代码质量"
EVAL_SKILL_TAGS = ["空指针", "null pointer", "代码审查", "review"]


async def seed_eval_skill():
    """写入临时 user 技能，返回 manager（供 cleanup 用）。幂等：先清残留。"""
    import shutil

    from agent.skills.manager import SkillManager
    from agent.skills.progressive import SkillScope

    mgr = SkillManager()
    d = Path(mgr.skills_root) / "user" / EVAL_SKILL_NAME
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    await mgr.create_skill(
        name=EVAL_SKILL_NAME,
        description=EVAL_SKILL_DESC,
        body=(
            f"# {EVAL_SKILL_DESC}\n\n"
            "审查代码时重点检查：\n"
            "1. 引用型参数是否判空（空指针 / null pointer 解引用）\n"
            "2. 除零、数组越界等边界条件是否校验\n"
            "3. 资源释放与异常路径是否完整\n"
        ),
        scope=SkillScope.USER,
        tags=EVAL_SKILL_TAGS,
    )
    return mgr


def cleanup_eval_skill(mgr) -> None:
    """删除临时技能目录（内存里的 init 缓存随进程退出丢弃）。"""
    import shutil

    try:
        d = Path(mgr.skills_root) / "user" / EVAL_SKILL_NAME
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass


# ── cell 执行 ───────────────────────────────────────────────────

async def run_cell(skills: bool, compression: bool, tracer: Tracer, run_ts: str) -> dict:
    import server

    tag = f"s{int(skills)}c{int(compression)}"
    tracer.reset()
    t0 = time.time()
    task_results = []

    for i, task in enumerate(BENCH_TASKS):
        session_id = f"eval-{tag}-{i}-{run_ts}"
        tt0 = time.time()
        r = await server._run_full_pipeline(
            code=TEST_CODE,
            language="java",
            session_id=session_id,
            description=task["desc"],
            enable_skills=skills,
            enable_compression=compression,
        )
        planned = [s["agent"] for s in r.get("agent_plan", [])]
        task_results.append({
            "task": task["name"],
            "success": bool(r.get("success")),
            "status": r.get("status"),
            "planned_agents": planned,
            "expected_agents": task["expected_agents"],
            "plan_ok": len(planned) == task["expected_agents"],
            "duration_s": round(time.time() - tt0, 2),
            "session_id": session_id,
        })
        print(f"  [{tag}] {task['name']}: success={r.get('success')} "
              f"agents={len(planned)}/{task['expected_agents']} "
              f"{task_results[-1]['duration_s']}s")

    cell = {
        "cell": tag,
        "skills": skills,
        "compression": compression,
        "wall_s": round(time.time() - t0, 2),
        "tasks": task_results,
        "metrics": tracer.as_dict(),
    }
    cell["success_rate"] = round(
        sum(1 for t in task_results if t["success"]) / len(task_results), 3)
    cell["plan_ok_rate"] = round(
        sum(1 for t in task_results if t["plan_ok"]) / len(task_results), 3)
    return cell


def write_reports(mode: str, cells: list, run_ts: str) -> tuple:
    out_dir = ROOT / "data" / "benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "mode": mode,
        "generated_at": datetime.now().isoformat(),
        "run_ts": run_ts,
        "tasks": [{"name": t["name"], "desc": t["desc"],
                   "expected_agents": t["expected_agents"]} for t in BENCH_TASKS],
        "cells": cells,
        "notes": [
            "token 为 chars/4 估算，跨 cell 口径一致，用于相对比较",
            "评估会话轨迹已写入 data/trajectories（session 前缀 eval-），可喂给 POST /api/skills/induce",
        ],
    }
    json_path = out_dir / f"eval_report_{run_ts}.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # Markdown 摘要表
    md = [f"# BugFix Agent 评估报告（{mode} 模式）", "",
          f"- 生成时间: {report['generated_at']}",
          f"- 任务数/cell: {len(BENCH_TASKS)}，2×2 = {len(cells)} cells", "",
          "| cell | skills | compression | 成功率 | 规划正确率 | LLM调用 | est_in_tok | est_out_tok | 压缩次数 | 节省tok | skill注入 | 总耗时s |",
          "|------|--------|-------------|--------|-----------|---------|-----------|------------|---------|---------|----------|---------|"]
    for c in cells:
        m = c["metrics"]
        md.append(
            f"| {c['cell']} | {'✓' if c['skills'] else '✗'} | {'✓' if c['compression'] else '✗'} "
            f"| {c['success_rate']:.0%} | {c['plan_ok_rate']:.0%} | {m['llm_calls']} "
            f"| {m['est_input_tokens']} | {m['est_output_tokens']} | {m['compressions']} "
            f"| {m['tokens_saved']} | {m['skill_loads']} | {c['wall_s']} |")
    md += ["", "## 任务明细", ""]
    for c in cells:
        md.append(f"### cell {c['cell']} (skills={c['skills']}, compression={c['compression']})")
        for t in c["tasks"]:
            md.append(f"- {t['task']}: success={t['success']}, "
                      f"agents={len(t['planned_agents'])}/{t['expected_agents']}"
                      f"{' ✓' if t['plan_ok'] else ' ✗'}, {t['duration_s']}s")
        md.append("")
    md_path = out_dir / f"eval_report_{run_ts}.md"
    md_path.write_text("\n".join(md), encoding="utf-8")
    return json_path, md_path


async def main():
    ap = argparse.ArgumentParser(description="2×2 机制对照评估")
    ap.add_argument("--mock", action="store_true", help="确定性假 LLM（离线、零成本）")
    args = ap.parse_args()
    mode = "mock" if args.mock else "real"

    import server

    # ── 死轴修复①：调小压缩触发条件（只影响本 harness 进程，生产默认不动）──
    # 生产 window=6000/min_keep=4，但合成任务太短：code[:3000]≈160 token、
    # 4-agent 全程也只有 6 条消息，窗口和消息数都够不到触发线 → 压缩从不发生。
    # window 必须 > reserved_output_tokens(2000)：available = 2200-2000 = 200，
    # 触发线 = 200×0.8 = 160 token → 从第一个 agent 起 needs_compression 即为真；
    # min_keep=2 → 消息数 >2 就允许压（analyzer/fixer 阶段），压缩次数与节省量为真。
    server._COMPRESSION_WINDOW = 2200
    server._COMPRESSION_MIN_KEEP = 2

    run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    tracer = Tracer()

    # 死轴修复②：种 user 技能。必须赶在第一次 _run_full_pipeline 之前——
    # _init_components 的结果（含 skill_assignments）被全局缓存，只算一次。
    skill_mgr = await seed_eval_skill()

    restore = install(tracer, mock=args.mock)

    # 预热 _init_components：首次调用含 Redis 探测/组件构造的冷启动开销（本机 IPv6
    # localhost 超时可达数十秒），若计入第一个 cell 会让 cell 间耗时不可比。这里
    # 先跑一次让它缓存下来，正式 4 个 cell 都走热路径，wall_s 才有横向可比性。
    # （tracer 会在每个 run_cell 开头 reset，预热期的计数不会污染结果。）
    await server._init_components()

    print(f"═══ BugFix Eval Harness ({mode}) ═══")
    cells = []
    try:
        for skills, compression in [(True, True), (True, False), (False, True), (False, False)]:
            print(f"\n── cell s{int(skills)}c{int(compression)} "
                  f"(skills={skills}, compression={compression}) ──")
            cells.append(await run_cell(skills, compression, tracer, run_ts))
    finally:
        restore()
        cleanup_eval_skill(skill_mgr)

    json_path, md_path = write_reports(mode, cells, run_ts)
    print(f"\n═══ 完成 ═══")
    print(f"JSON: {json_path}")
    print(f"MD  : {md_path}")

    # 终端摘要
    print(f"\n{'cell':6} {'成功率':>6} {'LLM调用':>7} {'est_in':>8} {'压缩':>4} {'skill注入':>8} {'耗时s':>7}")
    for c in cells:
        m = c["metrics"]
        print(f"{c['cell']:6} {c['success_rate']:>7.0%} {m['llm_calls']:>8} "
              f"{m['est_input_tokens']:>9} {m['compressions']:>5} {m['skill_loads']:>9} {c['wall_s']:>8}")


if __name__ == "__main__":
    asyncio.run(main())
