"""
Offline Memory — SkillDreamer（离线「做梦」机制）
=================================================

灵感来自 Claude Code / Codex 的离线后台总结（见 coding-agent-memory-mechanisms）：

  每日任务结束后，不再有实时请求压力时，系统对 skill 做一次「频率分层」整理：
  - 高频 skill 继续常驻（resident）
  - 低频 skill 归档到 ARCHIVED scope（外置记忆，不参与默认发现，仍可语义检索/按需加载）
  - 归档后重新变热的 skill 恢复到原 scope

「统计机制 = memory」：hit_count / last_hit_at 就是关于 skill 的元记忆，
由本模块在离线时段消费，驱动生命周期升降级，从而给 skill 膨胀找到退路。

效果信号（2026-11 升级）：频率只说明"被用过"，不说明"用了有用"。
硬裁判回写（TrajectoryStore.apply_hard_verdict → record_outcome）给每个
skill 积累 effective_hits / failed_hits，本模块据此：
  - **降级**：有 ≥2 个效果样本且生效率 <50% → 归档（哪怕最近很热）——
    "高频但有害"的 skill 是最危险的，它每次注入都在把错误套路喂给下游；
  - **复活门槛**：归档 skill 想靠"最近被命中"复活，生效率 <50% 的拒 reviving。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from .progressive import SkillFrontmatter, SkillScope

logger = logging.getLogger("skills.offline_memory")


def _parse_ts(ts: str) -> Optional[datetime]:
    """解析 ISO 时间戳，失败返回 None。"""
    if not ts:
        return None
    try:
        # 兼容有无时区的 ISO 字符串
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


class SkillDreamer:
    """离线对 skill 做频率分层整理（archive / restore / keep）。"""

    def __init__(
        self,
        manager=None,
        archive_after_days: int = 7,
        restore_recent_days: int = 3,
        min_outcomes_for_verdict: int = 2,
        min_effectiveness: float = 0.5,
    ):
        # 延迟 import，避免循环依赖（manager → offline_memory → manager）
        from .manager import SkillManager

        self.manager: SkillManager = manager or SkillManager()
        self.archive_after_days = archive_after_days
        self.restore_recent_days = restore_recent_days
        # 效果判定门槛：至少几个硬裁判样本才下结论（孤证不降级），
        # 生效率低于多少算"有害"
        self.min_outcomes_for_verdict = min_outcomes_for_verdict
        self.min_effectiveness = min_effectiveness

    def _effectiveness(self, fm: SkillFrontmatter) -> Optional[float]:
        """硬裁判生效率 = effective / (effective + failed)；样本不足返回 None。"""
        eff = getattr(fm, "effective_hits", 0) or 0
        fail = getattr(fm, "failed_hits", 0) or 0
        total = eff + fail
        if total < self.min_outcomes_for_verdict:
            return None
        return eff / total

    def _last_activity(self, fm: SkillFrontmatter) -> Optional[datetime]:
        """最近活动时间 = last_hit_at 优先，其次 created_at，其次 updated_at。"""
        return (
            _parse_ts(fm.last_hit_at)
            or _parse_ts(fm.created_at)
            or _parse_ts(fm.updated_at)
        )

    def _dream_archived(self, fm: SkillFrontmatter, restore_cutoff: datetime) -> str:
        """归档 skill 的复活判定：最近变热才复活，生效率不够的拒绝。"""
        last_hit = _parse_ts(fm.last_hit_at)
        if not (last_hit and last_hit >= restore_cutoff):
            return "noop"
        eff = self._effectiveness(fm)
        if eff is not None and eff < self.min_effectiveness:
            return "restore_blocked"
        return "restored" if self.manager.restore_skill(fm.name) else "noop"

    def _dream_one(
        self,
        fm: SkillFrontmatter,
        archive_cutoff: datetime,
        restore_cutoff: datetime,
    ) -> tuple:
        """对单个 skill 做生命周期判定，返回 (action, effectiveness)。

        action ∈ restored / restore_blocked / demoted / archived / kept / noop
        （noop = 本轮不动它：归档且没变热，或状态切换调用失败）
        """
        eff = self._effectiveness(fm)

        if fm.scope == SkillScope.ARCHIVED:
            return self._dream_archived(fm, restore_cutoff), eff

        # ── 效果降级：硬裁判样本足够且生效率低 → 归档（优先于频率规则）──
        if eff is not None and eff < self.min_effectiveness:
            return ("demoted" if self.manager.archive_skill(fm.name) else "noop"), eff

        # ── 常驻 → 低频：活动时间超过阈值则归档 ──
        last_activity = self._last_activity(fm)
        if last_activity is None or last_activity < archive_cutoff:
            return ("archived" if self.manager.archive_skill(fm.name) else "noop"), eff
        return "kept", eff

    def dream(self, now: Optional[datetime] = None) -> Dict:
        """执行一次离线整理，返回报告。

        Returns:
            {
              "archived": [name, ...],          # 低频归档
              "demoted": [name, ...],           # 效果降级（高频但有害）
              "restored": [name, ...],          # 重新变热恢复
              "restore_blocked": [name, ...],   # 想复活但生效率不够
              "kept": [name, ...],              # 保持常驻
              "effectiveness": {name: rate},    # 有硬裁判样本的 skill 生效率
              "summary": "...",
              "memory_key": "skill:dream:...",  # 报告写入 memory 的 key
            }
        """
        now = now or datetime.now(timezone.utc)
        archive_cutoff = now - timedelta(days=self.archive_after_days)
        restore_cutoff = now - timedelta(days=self.restore_recent_days)

        buckets: Dict[str, List[str]] = {
            k: [] for k in ("archived", "restored", "kept", "demoted", "restore_blocked")
        }
        effectiveness_log: Dict[str, float] = {}

        # 一次性取全部（含 ARCHIVED），在内存里分层，避免边改边遍历
        for fm in self.manager.persistence.list_skills():
            action, eff = self._dream_one(fm, archive_cutoff, restore_cutoff)
            if eff is not None:
                effectiveness_log[fm.name] = round(eff, 3)
            if action in buckets:
                buckets[action].append(fm.name)

        archived = buckets["archived"]
        restored = buckets["restored"]
        kept = buckets["kept"]
        demoted = buckets["demoted"]
        restore_blocked = buckets["restore_blocked"]

        summary = (
            f"dream @ {now.isoformat()}: "
            f"archived={len(archived)}, demoted={len(demoted)}, "
            f"restored={len(restored)}, restore_blocked={len(restore_blocked)}, "
            f"kept={len(kept)}"
        )
        report = {
            "archived": archived,
            "demoted": demoted,
            "restored": restored,
            "restore_blocked": restore_blocked,
            "kept": kept,
            "effectiveness": effectiveness_log,
            "summary": summary,
            "at": now.isoformat(),
        }

        # 决策报告本身写入 memory（「用 memory 兜底」：可审计、可回滚）
        memory_key = f"skill:dream:{now.strftime('%Y%m%d')}"
        self.manager.persistence.store_memory(memory_key, report)
        report["memory_key"] = memory_key

        logger.info(f"[SkillDreamer] {summary}")
        return report
