"""轨迹归纳（SkillInducer，AWM 路线）自测 —— 不依赖 Redis/ChromaDB/LLM，纯 fallback。

验证点：
  1. AWM 过滤器：只学 success=True 的轨迹，失败轨迹被忽略
  2. 归纳产物入 DRAFT scope，body 含证据（bug_id + 步骤报告）
  3. DRAFT 不参与默认发现（include_draft=True 才可见）
  4. 重复归纳幂等：同名 DRAFT 全量重生成（updated），不重复创建
  5. min_support：证据不足的分组被跳过
  6. promote：DRAFT → USER，进入默认发现
  7. 审计报告写入 memory（skill:induce:YYYYMMDD）
  8. 文件收集路径：trajectories=None 时从 TrajectoryStore 读盘
  9. 硬裁判过滤：hard_verdict 优先于内部 success 标志（错修不进学习集）
 10. few-shot 挖掘：root_cause + patch/fixed_code 渲染进正文修复示例
 11. 效果计数：record_outcome 累计 effective_hits / failed_hits
 12. 做梦效果规则：高频有害降级、生效率不够拒绝复活
 13. mock 轨迹过滤：消融实验的假轨迹不进学习集
 14. 残缺 JSON 打捞：旧轨迹 [:500] 截断的 fixer 报告仍能挖出 diff
 15. 根因 JSON 打捞：reviewer 原始 JSON 不进正文，description 挖成根因
 16. 方法名锚定防护：few-shot 示例章节开头必含「保持原方法名」硬约束
"""
import asyncio
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.skills.progressive import SkillFrontmatter, SkillScope
from agent.skills.persistence import SkillPersistence
from agent.skills.manager import SkillManager
from agent.skills.trajectory_induction import SkillInducer
from agent.skills.offline_memory import SkillDreamer


def make_persist():
    """绕过 __init__ 的网络连接，构造纯 fallback 的持久层。"""
    p = SkillPersistence.__new__(SkillPersistence)
    p._redis = None
    p._collection = None
    p._chroma_client = None
    p._fallback = {}
    p._memory_fallback = {}
    return p


def traj(bug_id, bug_type, success, reports=None):
    """构造一条与真实管线 save_task_trajectory 同构的轨迹。"""
    reports = reports or {}
    steps = [
        {"bug_id": bug_id, "agent": "bug-analyzer", "step": "think",
         "content": {"step": 1, "task": f"分析 {bug_type} 根因", "success": True},
         "timestamp": "2026-11-07T10:00:00"},
    ]
    for agent, report in reports.items():
        steps.append({
            "bug_id": bug_id, "agent": agent, "step": "act",
            "content": {"action": "execute",
                        "result": {"report": report, "step_count": 1, "duration": 0.5}},
            "timestamp": "2026-11-07T10:01:00",
        })
    return {
        "bug_id": bug_id,
        "success": success,
        "final_result": {"bug_type": bug_type, "bug_location": "Foo.java:10",
                         "root_cause": "", "fix_suggestion": ""},
        "trajectory": steps,
        "stats": {"total_steps": len(steps), "think_count": 1,
                  "act_count": len(steps) - 1, "discuss_count": 0, "reflect_count": 0},
        "timestamp": "2026-11-07T10:02:00",
    }


async def main():
    now = datetime.now(timezone.utc)

    # ── 测试数据 ──
    np1 = traj("eval-npe-001", "null-pointer", True,
               {"code-fixer": "在 divide() 入口添加空值检查并抛出 NullPointerException"})
    np2 = traj("eval-npe-002", "null-pointer", True,
               {"code-fixer": "对 other 参数判空，返回 Optional 包装结果"})
    div1 = traj("eval-div-001", "divide-by-zero", True,
                {"code-fixer": "toDouble() 先转 double 再除，避免整除"})
    fail1 = traj("eval-fail-001", "failed-only-type", False,
                 {"code-fixer": "这次修复失败了"})

    with TemporaryDirectory() as tmp:
        persist = make_persist()
        mgr = SkillManager(skills_root=Path(tmp), persistence=persist)
        inducer = SkillInducer(mgr, min_support=1)

        # ══ 1. 首次归纳 ══
        report = await inducer.induce(now=now, trajectories=[np1, np2, div1, fail1])
        print("summary :", report["summary"])
        print("created :", report["created"])
        print("groups  :", report["groups"])

        # AWM 过滤器：失败轨迹被忽略，failed-only-type 不成组
        assert report["total_trajectories"] == 4
        assert report["successful_trajectories"] == 3
        assert report["failed_ignored"] == 1
        assert "failed-only-type" not in report["groups"]
        assert sorted(report["created"]) == ["induced-divide-by-zero", "induced-null-pointer"]

        # DRAFT scope + tags
        fm_np = mgr.get_frontmatter("induced-null-pointer")
        assert fm_np is not None and fm_np.scope == SkillScope.DRAFT
        assert "induced" in fm_np.tags and "null-pointer" in fm_np.tags

        # body 含证据：两条 bug_id + fixer 报告
        body = mgr.load_full_skill("induced-null-pointer")
        assert "eval-npe-001" in body and "eval-npe-002" in body
        assert "空值检查" in body
        assert "DRAFT" in body  # 状态标注

        # ══ 2. DRAFT 不参与默认发现 ══
        default_names = {f.name for f in mgr.list_frontmatters()}
        draft_names = {f.name for f in mgr.list_frontmatters(include_draft=True)}
        assert "induced-null-pointer" not in default_names
        assert "induced-null-pointer" in draft_names
        # load_full_skill 命中记录（统计机制 = memory 对 DRAFT 同样生效）
        assert persist.get_usage("induced-null-pointer")["hit_count"] == 1

        # ══ 3. 重复归纳幂等：updated 而非重复 created ══
        np3 = traj("eval-npe-003", "null-pointer", True,
                   {"code-fixer": "用 Objects.requireNonNull 做构造期判空"})
        report2 = await inducer.induce(now=now, trajectories=[np1, np2, np3, div1])
        assert report2["created"] == []
        assert "induced-null-pointer" in report2["updated"]
        body2 = mgr.load_full_skill("induced-null-pointer")
        assert "eval-npe-003" in body2 and "requireNonNull" in body2

        # ══ 4. 审计报告写入 memory ══
        # 当日 key 固定：同日多次 induce 覆盖同一审计槽（以最后一次为准，与做梦机制一致）
        mem_key = f"skill:induce:{now.strftime('%Y%m%d')}"
        mem = persist.get_memory(mem_key)
        assert mem is not None and mem["successful_trajectories"] == 4
        assert sorted(mem["updated"]) == ["induced-divide-by-zero", "induced-null-pointer"]

        # ══ 5. promote：DRAFT → USER，进入默认发现 ══
        assert mgr.promote_skill("induced-null-pointer") is True
        assert mgr.get_frontmatter("induced-null-pointer").scope == SkillScope.USER
        assert "induced-null-pointer" in {f.name for f in mgr.list_frontmatters()}
        # 非 DRAFT 不可 promote
        assert mgr.promote_skill("not-exists") is False

        # ══ 6. 已晋升的 skill 不被后续归纳覆盖 ══
        report3 = await inducer.induce(now=now, trajectories=[np1, np2, np3])
        assert "induced-null-pointer" in report3["skipped_exists"]
        assert report3["updated"] == []

        # ══ 7. min_support：证据不足跳过 ══
        persist2 = make_persist()
        with TemporaryDirectory() as tmp2:
            mgr2 = SkillManager(skills_root=Path(tmp2), persistence=persist2)
            inducer2 = SkillInducer(mgr2, min_support=2)
            report4 = await inducer2.induce(now=now, trajectories=[np1, div1])
            assert report4["created"] == []
            assert sorted(report4["skipped_low_support"]) == ["divide-by-zero", "null-pointer"]
            # 补足证据后可归纳
            report5 = await inducer2.induce(now=now, trajectories=[np1, np2, div1])
            assert report5["created"] == ["induced-null-pointer"]

        # ══ 8. 文件收集路径：trajectories=None → 读 TrajectoryStore ══
        import agent.trajectory_store as tjs
        orig_dir = tjs.TRAJECTORY_DIR
        with TemporaryDirectory() as tmp3:
            try:
                tjs.TRAJECTORY_DIR = Path(tmp3)
                (Path(tmp3) / "eval-file-001_20261107_100000.json").write_text(
                    json.dumps(traj("eval-file-001", "file-collect", True,
                                    {"code-fixer": "从文件读取的轨迹证据"}), ensure_ascii=False),
                    encoding="utf-8")
                persist3 = make_persist()
                with TemporaryDirectory() as tmp4:
                    mgr3 = SkillManager(skills_root=Path(tmp4), persistence=persist3)
                    report6 = await SkillInducer(mgr3).induce(now=now)
                    assert report6["total_trajectories"] == 1
                    assert report6["created"] == ["induced-file-collect"]
                    body3 = mgr3.load_full_skill("induced-file-collect")
                    assert "从文件读取的轨迹证据" in body3
            finally:
                tjs.TRAJECTORY_DIR = orig_dir

        # ══ 9. 硬裁判过滤：hard_verdict 优先于内部 success 标志 ══
        # "撒谎轨迹"：内部 Validator 自判 success=True，硬裁判判 fail（return 0 冒充 -1 型错修）
        lying = traj("eval-lie-001", "integer-division", True,
                     {"code-fixer": "直接 return 0 让测试闭嘴"})
        lying["hard_verdict"] = {"status": "fail", "passed": False, "detail": "exit=2"}
        # "老实轨迹"：内部判 fail 但硬裁判 pass（以硬裁判为准进学习集）
        honest = traj("eval-honest-001", "integer-division", False,
                      {"code-fixer": "转 double 再除"})
        honest["hard_verdict"] = {"status": "pass", "passed": True}
        persist4 = make_persist()
        with TemporaryDirectory() as tmp5:
            mgr4 = SkillManager(skills_root=Path(tmp5), persistence=persist4)
            report7 = await SkillInducer(mgr4, min_support=1).induce(
                now=now, trajectories=[lying, honest])
            assert report7["excluded_by_hard_judge"] == 1     # lying 被硬裁判否决
            assert report7["successful_trajectories"] == 1    # 只有 honest 进学习集
            body4 = mgr4.load_full_skill("induced-integer-division")
            assert "eval-honest-001" in body4
            assert "eval-lie-001" not in body4                # 错修套路不进 skill

        # ══ 10. few-shot 挖掘：root_cause + patch/fixed_code 进正文 ══
        rich = traj("eval-rich-001", "off-by-one", True,
                    {"code-reviewer": "## 审查报告\n- 循环边界差一",
                     "code-fixer": "改成 i<n"})
        rich["final_result"].update({
            "root_cause": "off-by-one: 循环边界 <= 应为 <",
            "patch": ("--- a/Bug.java\n+++ b/Bug.java\n@@ -1,3 +1,3 @@\n"
                      "-for (int i = 0; i <= n; i++) {\n"
                      "+for (int i = 0; i < n; i++) {"),
        })
        # rich2：final_result 无产物 → 兜底解包 fixer 报告（围栏 + schema 包装 dict）；
        # root_cause 兜底取 reviewer 报告第一段实质内容
        rich2 = traj("eval-rich-002", "off-by-one", True,
                     {"code-reviewer": "循环多跑了一次，边界差一导致越界",
                      "code-fixer": '```json\n{"fixed_code": {"type": "string", '
                                    '"description": "class Bug { void f() { for (int i=0;i<n;i++){} } }"}}\n```'})
        persist5 = make_persist()
        with TemporaryDirectory() as tmp6:
            mgr5 = SkillManager(skills_root=Path(tmp6), persistence=persist5)
            report8 = await SkillInducer(mgr5, min_support=1).induce(
                now=now, trajectories=[rich, rich2])
            assert report8["created"] == ["induced-off-by-one"]
            body5 = mgr5.load_full_skill("induced-off-by-one")
            # few-shot 章节 + 两个示例都在
            assert "## 修复示例" in body5
            assert "### 示例：eval-rich-001" in body5
            assert "### 示例：eval-rich-002" in body5
            # patch 优先渲染成 diff 块
            assert "```diff" in body5
            assert "i <= n" in body5
            # fixer 报告解包兜底：schema dict 里的代码被挖出来渲染成 java 块
            assert "```java" in body5
            assert "for (int i=0;i<n;i++)" in body5
            # root_cause：final_result 直取 + reviewer 报告兜底
            assert "off-by-one: 循环边界 <= 应为 <" in body5
            assert "循环多跑了一次，边界差一导致越界" in body5

        # ══ 11. 效果计数：record_outcome 累计 effective/failed ══
        persist6 = make_persist()
        with TemporaryDirectory() as tmp7:
            mgr6 = SkillManager(skills_root=Path(tmp7), persistence=persist6)
            await mgr6.create_skill(name="outcome-probe", description="d", body="b",
                                    scope=SkillScope.USER, tags=["probe"])
            assert mgr6.record_outcome("outcome-probe", True)
            assert mgr6.record_outcome("outcome-probe", True)
            assert mgr6.record_outcome("outcome-probe", False)
            usage = persist6.get_usage("outcome-probe")
            assert usage["effective_hits"] == 2
            assert usage["failed_hits"] == 1
            fm6 = mgr6.get_frontmatter("outcome-probe")
            assert fm6.effective_hits == 2
            assert fm6.failed_hits == 1
            # 不存在的 skill：不炸、返回 False
            assert mgr6.record_outcome("not-exists", True) is False

        # ══ 12. 做梦效果规则：降级 + 复活门槛 ══
        persist7 = make_persist()
        with TemporaryDirectory() as tmp8:
            mgr7 = SkillManager(skills_root=Path(tmp8), persistence=persist7)
            recent = now.isoformat()
            # A 高频但有害（生效率 1/3）→ 降级归档；B 效果好 → 常驻；
            # C 归档+最近命中但生效率 0 → 拒绝复活；D 归档+最近命中无样本 → 正常复活
            for nm, scope, eff, fail in [
                ("harmful-hot", SkillScope.USER, 1, 2),
                ("good-hot", SkillScope.USER, 3, 0),
                ("bad-archived", SkillScope.ARCHIVED, 0, 2),
                ("cold-archived", SkillScope.ARCHIVED, 0, 0),
            ]:
                persist7.store_skill(SkillFrontmatter(
                    name=nm, description=nm, scope=scope,
                    effective_hits=eff, failed_hits=fail,
                    last_hit_at=recent, created_at=recent, updated_at=recent))
            rep9 = SkillDreamer(manager=mgr7).dream(now=now)
            assert rep9["demoted"] == ["harmful-hot"]
            assert "good-hot" in rep9["kept"]
            assert rep9["restore_blocked"] == ["bad-archived"]
            assert rep9["restored"] == ["cold-archived"]
            assert rep9["effectiveness"]["harmful-hot"] == 0.333
            # 孤证不降级：只有 1 个效果样本且 fail → 仍按频率规则保持常驻
            persist7.store_skill(SkillFrontmatter(
                name="single-fail", description="s", scope=SkillScope.USER,
                effective_hits=0, failed_hits=1,
                last_hit_at=recent, created_at=recent, updated_at=recent))
            rep10 = SkillDreamer(manager=mgr7).dream(now=now)
            assert "single-fail" in rep10["kept"]

        # ══ 13. mock 轨迹过滤：消融实验的假轨迹不进学习集 ══
        mock_traj = traj("eval-mock-001", "mock-type", True,
                         {"code-reviewer": "[mock] code-reviewer 完成: 审查以下代码"})
        persist8 = make_persist()
        with TemporaryDirectory() as tmp9:
            mgr8 = SkillManager(skills_root=Path(tmp9), persistence=persist8)
            report11 = await SkillInducer(mgr8, min_support=1).induce(
                now=now, trajectories=[mock_traj, np1])
            assert report11["skipped_mock"] == 1
            assert report11["successful_trajectories"] == 1
            assert report11["created"] == ["induced-null-pointer"]
            assert "mock-type" not in report11["groups"]

        # ══ 14. 残缺 JSON 打捞：截断的 fixer 报告仍能挖出 diff ══
        full = json.dumps({
            "patch": {"type": "string",
                      "description": "--- a/Bug.java\n+++ b/Bug.java\n@@ -1,2 +1,2 @@\n-old line\n+new line"},
            "fixed_code": "class Bug {}",
        }, ensure_ascii=False)
        cut = full[:full.find("+new line") + 5]        # 断在值中间（模拟 [:500] 截断）
        sal = traj("eval-salvage-001", "salvage-type", True, {"code-fixer": cut})
        sal["final_result"]["fix_suggestion"] = full[:200]  # 旧管线存的是 JSON 头部
        persist9 = make_persist()
        with TemporaryDirectory() as tmp10:
            mgr9 = SkillManager(skills_root=Path(tmp10), persistence=persist9)
            report12 = await SkillInducer(mgr9, min_support=1).induce(
                now=now, trajectories=[sal])
            body6 = mgr9.load_full_skill("induced-salvage-type")
            # 打捞出的 diff 渲染成 few-shot 示例
            assert "```diff" in body6
            assert "-old line" in body6
            # JSON 碎片不进正文
            assert '"type"' not in body6

        # ══ 15. 根因 JSON 打捞：reviewer 原始 JSON 不进正文，description 被挖成根因 ══
        jr = traj("eval-jsonroot-001", "json-root", True, {"code-fixer": "转 double 再除"})
        jr["final_result"]["root_cause"] = (
            '{"bug_candidates": [{"severity": "CRITICAL", '
            '"description": "整数除法导致精度丢失，div(5,2) 返回 2.0 而非 2.5"'
        )  # 截断的 JSON（[:300] 后的真实形状）
        persist10 = make_persist()
        with TemporaryDirectory() as tmp11:
            mgr10 = SkillManager(skills_root=Path(tmp11), persistence=persist10)
            await SkillInducer(mgr10, min_support=1).induce(now=now, trajectories=[jr])
            body7 = mgr10.load_full_skill("induced-json-root")
            assert "整数除法导致精度丢失" in body7
            assert '"bug_candidates"' not in body7

        # ══ 16. 方法名锚定防护：few-shot 示例章节开头必含硬约束 ══
        # 消融实测副作用（ablation_20261108.md ③）：average-03 修复逻辑对了，
        # 但方法名被 skill 示例里的 div 锚定（原方法叫 average）→ compile_error。
        # 约束进 skill 正文层，随 few-shot 示例一起注入。
        persist11 = make_persist()
        with TemporaryDirectory() as tmp12:
            mgr11 = SkillManager(skills_root=Path(tmp12), persistence=persist11)
            report13 = await SkillInducer(mgr11, min_support=1).induce(
                now=now, trajectories=[rich])
            assert report13["created"] == ["induced-off-by-one"]
            body8 = mgr11.load_full_skill("induced-off-by-one")
            # 约束关键词：保持原方法名 / 签名 / 修饰符 + 禁止抄示例名
            assert "保持原方法名" in body8
            assert "原方法签名" in body8
            assert "static/final" in body8
            assert "禁止把示例里的方法名/类名抄进修复" in body8
            # 位置：在示例章节开头、首个 few-shot 示例之前
            assert "## 修复示例" in body8
            assert body8.index("硬性约束") < body8.index("### 示例：eval-rich-001")

    print("\n[OK] ALL ASSERTIONS PASSED (16 组)")


if __name__ == "__main__":
    asyncio.run(main())
