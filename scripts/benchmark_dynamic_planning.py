#!/usr/bin/env python
"""Benchmark: 固定 4-Agent vs 动态 Agent 规划 的 LLM 调用节省率"""

import asyncio
import sys
from pathlib import Path
from collections import defaultdict

_project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_project_root))

# 加载 .env（如果需要 LLM 分类）
from dotenv import load_dotenv
load_dotenv(_project_root / ".env", override=True)

from server import _plan_agents, _AVAILABLE_AGENTS

# ── 每 Agent 的 LLM 调用估算 ──
# SubAgent ReAct 循环: max_iterations=2, 每轮 Think(1次)+Act/Finalize(1次) = 2次
# 实际平均: think + finalize ≈ 2次 LLM 调用/Agent
LLM_CALLS_PER_AGENT = 2
OLD_PIPELINE_AGENTS = 4         # 固定 pipeline: reviewer→analyzer→fixer→validator
OLD_PIPELINE_COST = OLD_PIPELINE_AGENTS * LLM_CALLS_PER_AGENT  # = 8

# ── 均衡测试集: 覆盖不同任务复杂度 ──
# 格式: (描述, 预期场景)
TEST_CASES = [
    # ── 简单审查 (1 agent) ──
    ("帮我审查这段代码的安全性", "只看不修"),
    ("检查一下有没有空指针", "只看不修"),
    ("review this code for bugs", "只看不修"),
    ("看看代码质量怎么样", "只看不修"),
    ("检测这段代码的SQL注入风险", "只看不修"),
    ("帮我看看有什么问题", "只看不修"),
    ("代码审查", "只看不修"),

    # ── 审查+分析 (2 agents) ──
    ("深入分析这个并发bug的根因", "看+分析"),
    ("帮我分析一下为什么会出现死锁", "看+分析"),
    ("analyze the root cause of this NPE", "看+分析"),
    ("分析一下内存泄漏的原因和影响范围", "看+分析"),

    # ── 修复已知Bug (3 agents: 审查+修复+验证) ──
    ("帮我修复BigFraction的除零异常", "修复bug"),
    ("修复这个空指针问题", "修复bug"),
    ("fix this null pointer exception", "修复bug"),
    ("帮我生成修复补丁", "修复bug"),
    ("改正这个逻辑错误", "修复bug"),
    ("修一下这个类型转换bug", "修复bug"),
    ("帮我把这个安全漏洞修了", "修复bug"),

    # ── 全面修复 (4 agents) ──
    ("全面检查并修复所有安全漏洞", "全流程"),
    ("完整分析代码找出所有bug并修复验证", "全流程"),
    ("彻底排查所有潜在问题并一一修复", "全流程"),
    ("full comprehensive bug fix and validation", "全流程"),
    ("全面代码审查+根因分析+修复+验证", "全流程"),

    # ── 模糊描述 (LLM 分类 / 默认回退) ──
    ("帮我看看这段代码", "模糊"),
    ("这段代码有问题", "模糊"),
    ("something is wrong with this code", "模糊"),
    ("", "空描述"),
    ("优化一下", "模糊"),
]

# ── 额外: 大批量模拟测试(100个场景) ──
BULK_SCENARIOS = [
    ("审查", 0.40),    # 40% 只需要审查
    ("分析", 0.10),    # 10% 需要审查+分析
    ("修复", 0.35),    # 35% 需要修复(审查+修复+验证)
    ("全面", 0.15),    # 15% 需要全流程
]

def generate_bulk_cases(n: int = 100):
    """按比例生成大量模拟场景"""
    import random
    random.seed(42)  # 可复现
    cases = []
    for _ in range(n):
        r = random.random()
        cumulative = 0
        for scenario, prob in BULK_SCENARIOS:
            cumulative += prob
            if r < cumulative:
                cases.append((f"{scenario}相关任务 #{_}", scenario))
                break
    return cases


async def benchmark():
    print("=" * 70)
    print("  动态 Agent 规划 Benchmark")
    print(f"  固定 Pipeline: {OLD_PIPELINE_AGENTS} agents × {LLM_CALLS_PER_AGENT} calls = {OLD_PIPELINE_COST} LLM calls")
    print("=" * 70)

    code = """public BigFraction divide(BigFraction other) {
        if (other == null) throw new NullPointerException("other cannot be null");
        if (other.numerator == 0) throw new ArithmeticException("division by zero");
        return new BigFraction(
            this.numerator * other.denominator,
            this.denominator * other.numerator
        );
    }"""

    # ── Part 1: 均衡测试集(25条) ──
    print("\n" + "─" * 70)
    print("  Part 1: 均衡测试集 (25 条)")
    print("─" * 70)
    print(f"  {'描述':36s} {'旧Agent数':>10s} {'新Agent数':>10s} {'节省LLM调用':>12s} {'场景':12s}")
    print(f"  {'─'*36} {'─'*10} {'─'*10} {'─'*12} {'─'*12}")

    total_old_calls = 0
    total_new_calls = 0

    for desc, scenario in TEST_CASES:
        plan = await _plan_agents(desc, code, "java", None)
        new_agents = len(plan)
        old_calls = OLD_PIPELINE_COST
        new_calls = new_agents * LLM_CALLS_PER_AGENT
        saved = old_calls - new_calls
        total_old_calls += old_calls
        total_new_calls += new_calls

        pct = (saved / old_calls * 100) if old_calls else 0
        print(f"  {desc[:35]:36s} {OLD_PIPELINE_AGENTS:>10d} {new_agents:>10d} {saved:>6d} ({pct:>4.0f}%) {scenario:12s}")

    print(f"  {'─'*36} {'─'*10} {'─'*10} {'─'*12}")
    overall_saved = total_old_calls - total_new_calls
    overall_pct = overall_saved / total_old_calls * 100 if total_old_calls else 0
    print(f"  {'均衡测试集合计':36s} {total_old_calls:>10d} {total_new_calls:>10d} {overall_saved:>6d} ({overall_pct:>3.0f}%)")

    # ── Part 2: 按场景分组统计 ──
    print("\n" + "─" * 70)
    print("  Part 2: 按场景分组统计")
    print("─" * 70)
    print(f"  {'场景':20s} {'条数':>6s} {'旧LLM调用':>10s} {'新LLM调用':>10s} {'节省':>10s}")

    groups = defaultdict(lambda: {"count": 0, "old": 0, "new": 0})
    for desc, scenario in TEST_CASES:
        plan = await _plan_agents(desc, code, "java", None)
        g = groups[scenario]
        g["count"] += 1
        g["old"] += OLD_PIPELINE_COST
        g["new"] += len(plan) * LLM_CALLS_PER_AGENT

    for scenario in ["只看不修", "看+分析", "修复bug", "全流程", "模糊", "空描述"]:
        g = groups.get(scenario)
        if g:
            saved = g["old"] - g["new"]
            pct = saved / g["old"] * 100 if g["old"] else 0
            print(f"  {scenario:20s} {g['count']:>6d} {g['old']:>10d} {g['new']:>10d} {saved:>6d} ({pct:>3.0f}%)")

    # ── Part 3: 大批量模拟(100条按比例) ──
    print("\n" + "─" * 70)
    print("  Part 3: 大批量模拟 (100 条, 按真实场景比例分布)")
    print("─" * 70)

    bulk_cases = generate_bulk_cases(100)
    bulk_old = 0
    bulk_new = 0
    scenario_counts = defaultdict(lambda: {"count": 0, "old": 0, "new": 0})

    for desc, scenario in bulk_cases:
        plan = await _plan_agents(desc, code, "java", None)
        bulk_old += OLD_PIPELINE_COST
        bulk_new += len(plan) * LLM_CALLS_PER_AGENT
        s = scenario_counts[scenario]
        s["count"] += 1
        s["old"] += OLD_PIPELINE_COST
        s["new"] += len(plan) * LLM_CALLS_PER_AGENT

    for scenario in ["审查", "分析", "修复", "全面"]:
        s = scenario_counts[scenario]
        saved = s["old"] - s["new"]
        pct = saved / s["old"] * 100 if s["old"] else 0
        print(f"  {scenario:12s} ({s['count']:>3d}条): 旧={s['old']:>4d}  新={s['new']:>4d}  节省={saved:>4d} ({pct:>3.0f}%)")

    bulk_saved = bulk_old - bulk_new
    bulk_pct = bulk_saved / bulk_old * 100
    print(f"\n  100条总计: 旧={bulk_old} LLM calls → 新={bulk_new} LLM calls")
    print(f"  节省: {bulk_saved} calls ({bulk_pct:.1f}%)")
    print(f"  每请求平均: 旧={OLD_PIPELINE_COST} → 新={bulk_new/100:.1f} LLM calls")

    # ── Summary ──
    print("\n" + "=" * 70)
    print(f"  结论: 动态规划节省 {bulk_pct:.0f}% LLM 调用")
    print(f"  按 DeepSeek v4-pro 定价 ($2/M input, $6/M output)")
    avg_tokens_per_call = 3000  # 估算每次LLM调用的输入+输出token
    cost_per_call = avg_tokens_per_call / 1_000_000 * (2 + 6)  # ≈$0.024
    old_cost_1000 = 1000 * OLD_PIPELINE_COST * cost_per_call
    new_cost_1000 = 1000 * (bulk_new / 100) * cost_per_call
    print(f"  每1000次请求: ${old_cost_1000:.1f} → ${new_cost_1000:.1f} (省 ${old_cost_1000 - new_cost_1000:.1f})")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(benchmark())
