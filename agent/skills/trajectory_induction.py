"""
Trajectory → Skill 自动归纳（SkillInducer）
===========================================

自我进化闭环的最后一环（升级路线①，AWM 路线）：

  参考 Agent Workflow Memory (arXiv:2409.07429, ICML 2025)——
  从历史轨迹归纳可复用 workflow 回注给 Agent。两个关键设计对齐：

  1. **只从判定成功的轨迹归纳**（AWM 的 correct-only 过滤器）。
     失败轨迹不进学习集——一次修复失败不足以说明 skill 写错了，
     但把失败经验固化成 skill 一定会污染后续任务。
     成功判定优先信**硬裁判回写**（trajectory.hard_verdict，真编译+真跑
     测试），没有硬裁判才退回内部 Validator 的 success 标志——LLM 自判
     会把「return 0 冒充 -1」这种错修标成 success（评测实测案例），
     硬裁判在场时必须以它为准。

  2. **归纳产物先进 DRAFT，不直接参与默认发现**。
     审核（人工或 Agent）通过 promote_skill() 晋升到 USER 后才进入
     路由/命中统计的正常生命周期——生成与采信分离，和流水线里
     「生成方永不自评」是同一个原则。

数据流：

  成功轨迹 → 按 bug_type 分组 → 挖掘证据（act/reflect/discuss 步骤）
    → 候选 SKILL.md（LLM 精炼，无 LLM 时模板兜底=确定性、零成本）
    → 判重（同名 DRAFT 存在 → 全量重生成更新；已晋升 → 跳过不覆盖）
    → create_skill(scope=DRAFT) → 决策报告写入 memory（可审计）

触发时机：与做梦机制相同（每日任务结束后），见 server._maybe_run_dream；
也可 POST /api/skills/induce 手动触发。
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .progressive import SkillScope

logger = logging.getLogger("skills.trajectory_induction")


def _slug(text: str) -> str:
    """bug_type → kebab-case skill 名后缀。"""
    slug = re.sub(r"[^a-z0-9一-鿿]+", "-", (text or "").lower()).strip("-")
    return slug or "general"


class SkillInducer:
    """从成功修复轨迹归纳候选 Skill（DRAFT scope，待审晋升）。"""

    def __init__(
        self,
        manager=None,
        min_support: int = 1,
        llm_config: Optional[Dict] = None,
    ):
        """
        Args:
            manager: SkillManager（缺省自建）
            min_support: 一个 bug_type 分组至少要有几条成功轨迹才归纳。
                         默认 1（单条也归纳）；生产建议 2-3，防止把偶发
                         修复路径固化成「规律」。
            llm_config: {'api_key','base_url','model'}。None = 模板模式
                        （确定性、零成本、可离线测试）；提供时用 LLM
                        把证据轨迹精炼成可复用修复指导。
        """
        from .manager import SkillManager

        self.manager: SkillManager = manager or SkillManager()
        self.min_support = max(1, int(min_support))
        self.llm_config = llm_config

    # ── 主入口 ──────────────────────────────────────────────────

    async def induce(
        self,
        now: Optional[datetime] = None,
        trajectories: Optional[List[Dict]] = None,
    ) -> Dict:
        """执行一次轨迹归纳，返回可审计报告。

        Args:
            trajectories: 直接注入轨迹列表（测试用）；None 时从
                          TrajectoryStore 的文件持久化读取全量轨迹。
        """
        now = now or datetime.now(timezone.utc)

        if trajectories is None:
            from ..trajectory_store import TrajectoryStore
            trajectories = TrajectoryStore().list_all_trajectories()

        total = len(trajectories)

        # ── AWM 过滤器：只学成功轨迹（硬裁判判定优先于 LLM 自判）──
        effective = [t for t in trajectories if self._effective_success(t)]
        failed_ignored = total - len(effective)
        # 数据质量过滤：消融实验的 mock 轨迹（报告全是 "[mock] xxx 完成: <提示词>"）
        # 进学习集只会把垃圾证据灌进 skill 正文
        successful = [t for t in effective if not self._is_mock(t)]
        skipped_mock = len(effective) - len(successful)
        # 审计口径：被硬裁判否决的"自判成功"轨迹（success=True 但 verdict=fail）
        excluded_by_hard_judge = sum(
            1 for t in trajectories
            if t.get("success") is True and not self._effective_success(t)
        )

        # ── 按 bug_type 分组 ──
        groups: Dict[str, List[Dict]] = defaultdict(list)
        for t in successful:
            bug_type = (t.get("final_result") or {}).get("bug_type") or "general"
            groups[bug_type].append(t)

        created: List[str] = []
        updated: List[str] = []
        skipped_exists: List[str] = []
        skipped_low_support: List[str] = []

        for bug_type, trajs in sorted(groups.items()):
            if len(trajs) < self.min_support:
                skipped_low_support.append(bug_type)
                continue

            name = f"induced-{_slug(bug_type)}"
            evidence = self._mine_evidence(trajs)
            description = (
                f"从 {len(trajs)} 条成功修复轨迹自动归纳的 {bug_type} 修复模式"
                f"（AWM 路线，DRAFT 待审）"
            )

            existing = self.manager.get_frontmatter(name)
            if existing is not None:
                if existing.scope == SkillScope.DRAFT:
                    # 同组新证据 → 全量重生成更新（幂等，不做增量拼接防漂移）
                    body = await self._build_body(bug_type, evidence)
                    await self.manager.update_skill(name=name, description=description, body=body)
                    updated.append(name)
                    logger.info(f"[SkillInducer] updated draft: {name} (+{len(trajs)} 条证据)")
                else:
                    # 已晋升或人工管理 → 不覆盖正式 skill
                    skipped_exists.append(name)
                continue

            body = await self._build_body(bug_type, evidence)
            fm = await self.manager.create_skill(
                name=name,
                description=description,
                body=body,
                scope=SkillScope.DRAFT,
                tags=["induced", _slug(bug_type)],
            )
            if fm:
                created.append(name)
                logger.info(f"[SkillInducer] created draft: {name} (证据 {len(trajs)} 条)")

        summary = (
            f"induce @ {now.isoformat()}: trajectories={total} "
            f"(成功={len(successful)}, 失败忽略={failed_ignored}, "
            f"硬裁判否决={excluded_by_hard_judge}, mock忽略={skipped_mock}), "
            f"created={len(created)}, updated={len(updated)}, "
            f"skipped_exists={len(skipped_exists)}, low_support={len(skipped_low_support)}"
        )
        report = {
            "at": now.isoformat(),
            "total_trajectories": total,
            "successful_trajectories": len(successful),
            "failed_ignored": failed_ignored,
            "excluded_by_hard_judge": excluded_by_hard_judge,
            "skipped_mock": skipped_mock,
            "groups": {k: len(v) for k, v in groups.items()},
            "min_support": self.min_support,
            "created": created,
            "updated": updated,
            "skipped_exists": skipped_exists,
            "skipped_low_support": skipped_low_support,
            "summary": summary,
        }

        # 决策报告写入 memory（沿用做梦机制的审计模式：可查、可回滚）
        memory_key = f"skill:induce:{now.strftime('%Y%m%d')}"
        try:
            self.manager.persistence.store_memory(memory_key, report)
            report["memory_key"] = memory_key
        except Exception as e:  # memory 写失败不影响归纳结果
            logger.warning(f"[SkillInducer] memory 写入失败: {e}")
            report["memory_key"] = None

        logger.info(f"[SkillInducer] {summary}")
        return report

    # ── 成功判定（硬裁判优先）──────────────────────────────────

    @staticmethod
    def _effective_success(t: Dict) -> bool:
        """轨迹是否进学习集：有硬裁判回写以它为准，否则退回 success 标志。

        为什么不能只信 success：它来自内部 Validator（LLM 自判），评测里
        出现过「越界应返回 -1，模型写 return 0，自判 passed，硬裁判 FAIL」
        ——这种轨迹进了学习集就是把错误套路固化成 skill。
        """
        hv = t.get("hard_verdict")
        if isinstance(hv, dict) and hv.get("status"):
            return bool(hv.get("passed", hv.get("status") == "pass"))
        return t.get("success") is True

    @staticmethod
    def _is_mock(t: Dict) -> bool:
        """消融实验的 mock 轨迹（评测 harness 用假 LLM 跑通链路用的）。

        判定信号：agent 报告以 "[mock]" 开头——mock runner 的固定前缀。
        这类轨迹没有真实修复内容，进学习集只会污染 skill 正文。
        """
        for rec in t.get("trajectory") or []:
            result = (rec.get("content") or {}).get("result")
            if isinstance(result, dict) and str(result.get("report", "")).startswith("[mock]"):
                return True
        return False

    # ── 证据挖掘 ────────────────────────────────────────────────

    @staticmethod
    def _unwrap_fix_report(report: str) -> Dict[str, str]:
        """从 fixer 报告解包 patch/fixed_code。

        真实形状（qwen3.8-max 实测）：JSON 可能带 ```json 围栏，字段值
        可能再套一层 schema 对象 {"type":"string","description":"<代码>"}，
        甚至双重编码。这里做与 server._parse_fix_payload 同款的递归解包
        （归纳器独立可用，不 import server）。
        """
        empty = {"patch": "", "fixed_code": ""}
        if not report:
            return dict(empty)
        text = report.strip()
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if m and ('"patch"' in m.group(1) or '"fixed_code"' in m.group(1)):
            text = m.group(1).strip()
        data = None
        for cand in (text,):
            try:
                data = json.loads(cand)
                break
            except Exception:
                # 双重编码：整体是个 JSON 字符串字面量
                try:
                    once = json.loads(f'"{cand}"')
                    data = json.loads(once)
                except Exception:
                    data = None
        if isinstance(data, str):
            # 双重编码的另一形态：外层 loads 成功但得到内层 JSON 字符串
            try:
                data = json.loads(data)
            except Exception:
                data = None
        if not isinstance(data, dict):
            # JSON 残缺（旧轨迹 record_act [:500] 截断）→ 正则打捞字符串值
            return {
                "patch": SkillInducer._salvage_str_value(text, "patch"),
                "fixed_code": SkillInducer._salvage_str_value(text, "fixed_code"),
            }

        def dig(v, depth=0):
            if v is None or depth > 3:
                return ""
            if isinstance(v, str):
                return v
            if isinstance(v, dict):
                for k in ("description", "code", "content", "text", "value"):
                    if k in v:
                        got = dig(v[k], depth + 1)
                        if got:
                            return got
                return ""
            if isinstance(v, (list, tuple)):
                for it in v:
                    got = dig(it, depth + 1)
                    if got:
                        return got
            return ""

        return {"patch": dig(data.get("patch")), "fixed_code": dig(data.get("fixed_code"))}

    @staticmethod
    def _salvage_str_value(text: str, key: str) -> str:
        """从残缺 JSON 文本里打捞 "key": "..." 的字符串值（容忍截断）。

        旧轨迹的 fixer 报告被 [:500] 截断，json.loads 必挂，但 diff 内容
        往往还在——从值起点抓到首个未转义引号（抓不到就取到末尾），
        再反转义 \\n \\" 等。尾部断在转义序列中间时逐字符回退重试。
        """
        # 值起点：直接 "key": " 或 schema 包装 "key": {..."description": "
        m = re.search(rf'"{key}"\s*:\s*(?:\{{[^{{}}]*?"description"\s*:\s*)?"', text)
        if not m:
            return ""
        frag = text[m.end():]
        closed = re.match(r'(?:[^"\\]|\\.)*"', frag)
        cand = closed.group(0)[:-1] if closed else frag
        for trim in range(0, 4):
            piece = cand[: len(cand) - trim] if trim else cand
            if not piece:
                return ""
            try:
                return json.loads(f'"{piece}"')
            except Exception:
                continue
        return ""

    def _mine_evidence(self, trajs: List[Dict]) -> List[Dict]:
        """从一组成功轨迹挖掘结构化证据。

        挖掘优先级（新轨迹 → 旧轨迹逐层兜底）：
          1. final_result.fixed_code / patch / root_cause——管线现在落盘
             全长修复产物（few-shot 示例的原料）；
          2. fixer 的 act 报告 JSON 解包——旧轨迹（[:500] 截断）尽力而为；
          3. reviewer/analyzer 报告摘录——根因一句话的来源。
        """
        evidence = []
        for t in trajs:
            fr = t.get("final_result") or {}
            steps_summary = []
            fixer_report = ""
            reviewer_report = ""
            for rec in t.get("trajectory") or []:
                content = rec.get("content") or {}
                agent = rec.get("agent", "")
                # act 步骤：content = {"action": ..., "result": {"report": ...}}
                report = ""
                if isinstance(content.get("result"), dict):
                    report = str(content["result"].get("report", ""))
                if report:
                    if agent == "code-fixer" and not fixer_report:
                        fixer_report = report
                    if agent == "code-reviewer" and not reviewer_report:
                        reviewer_report = report
                    steps_summary.append({"agent": agent, "report": report[:300]})
                else:
                    # think 步骤：content = {"task": ..., "success": ...}
                    task = str(content.get("task", ""))[:200]
                    if task:
                        steps_summary.append({"agent": agent, "task": task})

            fixed_code = str(fr.get("fixed_code", "") or "")
            patch = str(fr.get("patch", "") or "")
            fix_suggestion = str(fr.get("fix_suggestion", "") or "")
            if not (fixed_code or patch) and fixer_report:
                unw = self._unwrap_fix_report(fixer_report)
                fixed_code, patch = unw["fixed_code"], unw["patch"]
            # 旧轨迹的 fix_suggestion 存的是 fixer 原始 JSON 的头部（[:200] 截断）：
            # 从中打捞 patch/fixed_code，JSON 碎片本身不进正文（无指导价值）
            if fix_suggestion.lstrip().startswith("{"):
                unw2 = self._unwrap_fix_report(fix_suggestion)
                fixed_code = fixed_code or unw2["fixed_code"]
                patch = patch or unw2["patch"]
                fix_suggestion = ""

            root_cause = str(fr.get("root_cause", "") or "")[:300]
            if root_cause.lstrip().startswith(("{", "[")):
                # 管线没规划 analyzer 时 root_cause 存的是 reviewer 原始 JSON 头部：
                # 从（可能被截断的）JSON 里打捞第一条 description 当根因一句话
                root_cause = self._salvage_str_value(root_cause, "description")[:300]
            if not root_cause and reviewer_report:
                # 从审查报告抓第一段实质内容当根因摘录。
                # 真实报告里混着 JSON 碎片、表格线、markdown 标题（实测教训），
                # 光看长度会把 "bug_candidates": [ 这种垃圾当根因，加起始字符门槛
                for ln in reviewer_report.splitlines():
                    ln = ln.strip().lstrip("#-*> ").strip()
                    if len(ln) < 12 or ln[0] in '{["|`*=':
                        continue
                    root_cause = ln[:300]
                    break

            evidence.append({
                "bug_id": t.get("bug_id", ""),
                "root_cause": root_cause,
                "fix_suggestion": fix_suggestion[:300],
                "fixed_code": fixed_code[:2500],
                "patch": patch[:1500],
                "key_steps": steps_summary[:6],
                "stats": t.get("stats", {}),
                "timestamp": t.get("timestamp", ""),
            })
        return evidence

    # ── Body 生成（LLM 精炼 / 模板兜底）─────────────────────────

    async def _build_body(self, bug_type: str, evidence: List[Dict]) -> str:
        if self.llm_config and self.llm_config.get("api_key"):
            try:
                return await self._llm_refine(bug_type, evidence)
            except Exception as e:
                logger.warning(f"[SkillInducer] LLM 精炼失败，回退模板: {e}")
        return self._template_body(bug_type, evidence)

    @staticmethod
    def _cap_lines(text: str, n: int) -> str:
        lines = (text or "").rstrip().splitlines()
        if len(lines) <= n:
            return "\n".join(lines)
        return "\n".join(lines[:n]) + f"\n…（省略 {len(lines) - n} 行）"

    # ── few-shot 锚定防护（消融实测教训，data/benchmark/ablation_20261108.md ③）──
    # s1c1 格 Math-average-03：修复逻辑对了（空数组守卫 + (double) 强转），
    # 但方法名被两条注入 skill 示例里的 `div` 锚定（原方法叫 average）
    # → 硬裁判编译「找不到符号」。server.py code-fixer prompt 层的同款约束
    # 挡不住示例细节渗入——锚定发生在 skill 正文层，约束就必须跟着正文注入。
    ANCHOR_GUARD = (
        "> **硬性约束（看示例前先读这句）**：下方示例仅供参考修复模式；"
        "实际修复时必须保持原方法名、原方法签名、原修饰符（static/final 等）完全不变，"
        "禁止把示例里的方法名/类名抄进修复——方法名被示例带偏，编译期「找不到符号」直接挂。"
    )

    def _template_body(self, bug_type: str, evidence: List[Dict]) -> str:
        """模板兜底：确定性、零成本、离线可测。

        设计原则（对齐 AWM）：skill 的价值在**具体**——真实的 before/after
        代码对（diff）比抽象描述有用得多，LLM 拿到 few-shot 示例能直接
        模仿修法。所以「修复示例」是本文的主体，占位符只在真没料时出现。
        示例章节开头固定渲染 ANCHOR_GUARD（方法名锚定防护，见其注释）。
        """
        lines = [
            f"# {bug_type} 修复模式（自动归纳）",
            "",
            f"> 由 SkillInducer 从 **{len(evidence)} 条成功修复轨迹** 自动归纳（AWM 路线）。",
            "> 状态 DRAFT：不参与默认发现；审核后 `promote_skill()` 晋升到 USER。",
            "",
            "## 适用场景",
            f"出现 {bug_type} 类问题、且症状与下述根因模式匹配时参考本 Skill。",
            "",
            "## 根因模式",
        ]
        # 有代码产物的证据排前面（更可信），且封顶——skill 正文会被整段注入
        # prompt，112 条证据全渲染就是 100KB 的上下文炸弹（实测教训）
        with_cause = sorted(
            [e for e in evidence if e.get("root_cause")],
            key=lambda e: not (e.get("patch") or e.get("fixed_code")),
        )
        if with_cause:
            lines += [f"- [{e['bug_id']}] {e['root_cause']}" for e in with_cause[:8]]
            if len(with_cause) > 8:
                lines.append(f"- （另有 {len(with_cause) - 8} 条证据未列出）")
        else:
            lines.append("- （待补充：轨迹中无显式根因）")

        # ── few-shot 修复示例：diff 优先（自带 before/after），否则完整修复代码 ──
        examples = sorted(
            [e for e in evidence if e.get("patch") or e.get("fixed_code")],
            key=lambda e: not e.get("patch"),
        )
        if examples:
            lines += ["", "## 修复示例（few-shot，优先模仿这里的修法）", self.ANCHOR_GUARD]
            for e in examples[:3]:
                lines.append(f"### 示例：{e['bug_id']}")
                if e.get("root_cause"):
                    lines.append(f"根因：{e['root_cause'][:160]}")
                if e.get("patch"):
                    lines += ["```diff", self._cap_lines(e["patch"], 30), "```"]
                elif e.get("fixed_code"):
                    lines += ["```java", self._cap_lines(e["fixed_code"], 30), "```"]
                lines.append("")

        lines += ["", "## 修复策略要点"]
        fixes = [e for e in evidence if e.get("fix_suggestion")]
        if fixes:
            lines += [f"- [{e['bug_id']}] {self._cap_lines(e['fix_suggestion'], 6)}" for e in fixes]
        elif examples:
            lines.append("- 参照上方修复示例：保持类名/方法签名不变，做最小修改，边界条件显式处理。")
        else:
            lines.append("- （待补充：轨迹中无修复策略记录）")

        # ── 证据轨迹：只渲染真有内容的，且封顶 5 条（溯源够用即可）──
        # 原始 JSON 报告（fixer 输出碎片）不渲染——产物已挖进上方修复示例
        def _human_steps(e):
            return [s for s in e.get("key_steps", [])
                    if s.get("report") and not s["report"].lstrip().startswith("{")]

        with_steps = [e for e in evidence if _human_steps(e)]
        if with_steps:
            lines += ["", "## 证据轨迹"]
            if len(with_steps) > 5:
                lines.append(f"（共 {len(with_steps)} 条证据轨迹，仅展示前 5 条）")
            for e in with_steps[:5]:
                lines.append(f"### {e['bug_id']} ({e.get('timestamp', '')[:19]})")
                for s in _human_steps(e):
                    lines.append(f"- **{s['agent']}**: {s['report'][:200]}")
                lines.append("")

        lines += [
            "## 晋升标准",
            "- 注入后任务通过硬裁判 ≥3 次（effective_hits≥3）→ 审核晋升到 USER",
            "- 注入后硬裁判屡判挂（failed_hits 高、生效率低）→ 保持 DRAFT 或删除，做梦机制会自动降级",
        ]
        return "\n".join(lines)

    async def _llm_refine(self, bug_type: str, evidence: List[Dict]) -> str:
        """LLM 精炼：把证据轨迹压缩成可复用修复指导（一次调用）。"""
        import aiohttp
        import os

        api_key = self.llm_config.get("api_key")
        base_url = (
            self.llm_config.get("base_url")
            or os.environ.get("DEEPSEEK_BASE_URL")
            or "https://api.deepseek.com/v1"
        ).rstrip("/")
        model = self.llm_config.get("model", "deepseek-chat")

        system = (
            "你是 Skill 精炼器。输入是同一类 bug 的多条成功修复轨迹证据（JSON），"
            "输出是一份可复用的修复指导 Markdown body（不要 frontmatter）。要求："
            "①从具体案例抽象出通用模式，不要照抄单条轨迹；"
            "②结构固定为：## 适用场景 / ## 根因模式 / ## 修复步骤 / ## 反例与边界；"
            "③只写证据支持的内容，证据不足的部分明确标注「待补充」，不许编造；"
            "④中文，总长不超过 800 字。"
        )
        user = f"bug 类型: {bug_type}\n\n证据轨迹:\n{json.dumps(evidence, ensure_ascii=False, indent=2)[:6000]}"
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        payload = {"model": model, "messages": messages, "max_tokens": 1500, "temperature": 0.3}

        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"LLM API error {resp.status}: {text[:200]}")
                data = await resp.json()
                body = data["choices"][0]["message"]["content"]

        # 附上证据溯源（LLM 精炼也不丢原始轨迹引用——可审计）
        trace = "\n\n## 证据溯源\n" + "\n".join(
            f"- {e['bug_id']} ({e.get('timestamp', '')[:19]})" for e in evidence
        )
        return body + trace
