"""promote_skill 落盘持久化自测 —— 不依赖 Redis/ChromaDB/LLM，纯 fallback + 临时目录。

背景：旧 promote 只翻持久层内存里的 scope，磁盘上 skills/draft/<name>/SKILL.md
纹丝不动。本机无 Redis，进程一重启 sync_all 按「目录即 scope」重建元数据，
晋升过的 skill 就变回 DRAFT，永远不会被路由注入。

验证点：
  1. promote 后磁盘目录真移动：draft/<name>/ → user/<name>/
  2. SKILL.md frontmatter 的 scope 重写为 user，其余内容逐字节保留
  3. 元数据同步：scope/path/checksum 更新，效果计数（effective/failed_hits）保留
  4. 重启存活：全新 SkillManager + 全新持久层 + sync_all 后仍是 USER
  5. 重启后归纳器不覆盖已晋升 skill（skipped_exists 兼容）
  6. 失败回滚：目标位置已存在 → 拒绝 promote，draft 目录/frontmatter/元数据原封不动
  7. 边界：promote 不存在 / 非 DRAFT / 目标为 draft，都返回 False 不炸
  8. 文件式 draft（<name>.md，无 scope 行）也能晋升并补写 scope
"""
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.skills.progressive import SkillScope, parse_frontmatter, compute_checksum
from agent.skills.persistence import SkillPersistence
from agent.skills.manager import SkillManager
from agent.skills.trajectory_induction import SkillInducer


def make_persist():
    """绕过 __init__ 的网络连接，构造纯 fallback 的持久层。"""
    p = SkillPersistence.__new__(SkillPersistence)
    p._redis = None
    p._collection = None
    p._chroma_client = None
    p._fallback = {}
    p._memory_fallback = {}
    return p


def traj(bug_id, bug_type):
    """最小成功轨迹（与真实管线 save_task_trajectory 同构）。"""
    return {
        "bug_id": bug_id,
        "success": True,
        "final_result": {"bug_type": bug_type, "bug_location": "Foo.java:10",
                         "root_cause": "", "fix_suggestion": ""},
        "trajectory": [
            {"bug_id": bug_id, "agent": "bug-analyzer", "step": "think",
             "content": {"step": 1, "task": f"分析 {bug_type} 根因", "success": True},
             "timestamp": "2026-11-08T10:00:00"},
        ],
        "stats": {"total_steps": 1, "think_count": 1, "act_count": 0,
                  "discuss_count": 0, "reflect_count": 0},
        "timestamp": "2026-11-08T10:02:00",
    }


async def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        persist = make_persist()
        mgr = SkillManager(skills_root=root, persistence=persist)

        # ── 构造一个 draft skill（走真实归纳同款 create_skill 落盘路径）──
        await mgr.create_skill(
            name="induced-demo",
            description="demo: 带'引号'和冒号: 值",
            body="## 修复示例\n```java\nint a = 1;\n```",
            scope=SkillScope.DRAFT,
            tags=["induced", "demo"],
        )
        # 先记两个效果分，验证 promote 后原样保留
        assert mgr.record_outcome("induced-demo", True)
        assert mgr.record_outcome("induced-demo", False)

        draft_md = root / "draft" / "induced-demo" / "SKILL.md"
        assert draft_md.exists()
        before = draft_md.read_text(encoding="utf-8")
        before_fm = parse_frontmatter(before)
        assert before_fm.scope == SkillScope.DRAFT

        # ══ 1. promote：磁盘移动 + frontmatter 重写 + 元数据同步 ══
        assert mgr.promote_skill("induced-demo") is True

        assert not (root / "draft" / "induced-demo").exists()
        user_md = root / "user" / "induced-demo" / "SKILL.md"
        assert user_md.exists()

        after = user_md.read_text(encoding="utf-8")
        after_fm = parse_frontmatter(after)
        assert after_fm.scope == SkillScope.USER
        # 其余字段原样：name/description/tags/created_at/version 全不变
        assert after_fm.name == before_fm.name == "induced-demo"
        assert after_fm.description == before_fm.description
        assert after_fm.tags == before_fm.tags == ["induced", "demo"]
        assert after_fm.created_at == before_fm.created_at
        assert after_fm.version == before_fm.version
        # 最强断言：除 scope 那一行，整个文件逐字节一致（正文也原样）
        assert after.replace("scope: user", "scope: draft", 1) == before

        # 元数据：scope/path/checksum 更新，效果计数保留
        meta = mgr.get_frontmatter("induced-demo")
        assert meta.scope == SkillScope.USER
        assert Path(meta.path).resolve() == user_md.resolve()
        assert meta.checksum == compute_checksum(after)
        assert meta.effective_hits == 1 and meta.failed_hits == 1

        # load_full_skill 从新路径读到内容
        assert "int a = 1;" in mgr.load_full_skill("induced-demo")

        # ══ 2. 模拟重启：全新 manager + 全新持久层，只共享磁盘 ══
        persist2 = make_persist()
        mgr2 = SkillManager(skills_root=root, persistence=persist2)
        report = mgr2.sync_all()
        assert "induced-demo" in report["synced"]
        meta2 = mgr2.get_frontmatter("induced-demo")
        assert meta2 is not None and meta2.scope == SkillScope.USER
        # 参与默认发现（server 启动就是靠这个给 user scope 分配路由）
        assert "induced-demo" in {f.name for f in mgr2.list_frontmatters()}
        drafts2 = {f.name for f in mgr2.list_frontmatters(include_draft=True)
                   if f.scope == SkillScope.DRAFT}
        assert "induced-demo" not in drafts2

        # ══ 3. 重启后归纳器不覆盖已晋升 skill（skipped_exists 兼容）══
        rep = await SkillInducer(mgr2, min_support=1).induce(
            trajectories=[traj("demo-001", "demo")])
        assert "induced-demo" in rep["skipped_exists"]
        assert rep["created"] == [] and rep["updated"] == []
        # 晋升后的正文没被归纳重写
        assert user_md.read_text(encoding="utf-8") == after

        # update_skill 反向兼容：promote 后按 USER scope 定位新路径，正常写回
        upd = await mgr2.update_skill("induced-demo", body="## 更新后的正文")
        assert upd is not None and upd.scope == SkillScope.USER
        upd_text = user_md.read_text(encoding="utf-8")
        assert "## 更新后的正文" in upd_text
        assert parse_frontmatter(upd_text).scope == SkillScope.USER

        # ══ 4. 失败回滚：目标位置已存在 → 拒绝且不留半状态 ══
        await mgr2.create_skill(name="induced-collide", description="d",
                                body="b", scope=SkillScope.DRAFT)
        (root / "user" / "induced-collide").mkdir(parents=True)  # 制造目标冲突
        collide_md = root / "draft" / "induced-collide" / "SKILL.md"
        collide_before = collide_md.read_text(encoding="utf-8")
        assert mgr2.promote_skill("induced-collide") is False
        # draft 原封不动：目录在、frontmatter 还是 draft、元数据还是 DRAFT
        assert collide_md.exists()
        assert collide_md.read_text(encoding="utf-8") == collide_before
        assert "scope: draft" in collide_before
        assert mgr2.get_frontmatter("induced-collide").scope == SkillScope.DRAFT

        # ══ 5. 边界：全都不炸、返回 False ══
        assert mgr2.promote_skill("not-exists") is False
        assert mgr2.promote_skill("induced-demo") is False  # 已是 USER，非 DRAFT
        assert mgr2.promote_skill("induced-collide", target=SkillScope.DRAFT) is False

        # ══ 6. 文件式 draft（<name>.md，frontmatter 无 scope 行）══
        flat_md = root / "draft" / "flat-demo.md"
        flat_md.write_text(
            "---\nname: flat-demo\ndescription: 文件式\nversion: 1.0.0\n---\n正文",
            encoding="utf-8")
        rep2 = mgr2.sync_all()
        assert "flat-demo" in rep2["synced"]
        assert mgr2.promote_skill("flat-demo") is True
        assert not flat_md.exists()
        flat_new = root / "user" / "flat-demo.md"
        assert flat_new.exists()
        flat_fm = parse_frontmatter(flat_new.read_text(encoding="utf-8"))
        assert flat_fm.scope == SkillScope.USER       # 无 scope 行 → 补写
        assert flat_fm.description == "文件式"        # 其余字段保留

        # ══ 7. 再重启一次：文件式 + 目录式都还是 USER ══
        persist3 = make_persist()
        mgr3 = SkillManager(skills_root=root, persistence=persist3)
        mgr3.sync_all()
        assert mgr3.get_frontmatter("induced-demo").scope == SkillScope.USER
        assert mgr3.get_frontmatter("flat-demo").scope == SkillScope.USER

    print("[OK] promote 落盘持久化 ALL ASSERTIONS PASSED (7 组)")


if __name__ == "__main__":
    asyncio.run(main())
