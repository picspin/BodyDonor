"""M7 Vb V3 guard 测试：diff 触发清单（docs/diff-trigger-checklist.md）六条规则。

断言规则被违反时测试失败（guard 失守 = 规则可被静默违反）。每条规则对应
清单里的 D1–D6。

follow-up（P2-8/P2-9）guard：清单 D20–D21 + 影子走查 scratch 隔离。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = REPO_ROOT / "docs" / "diff-trigger-checklist.md"


class TestChecklistExists:
    def test_checklist_tracked_with_all_rules(self) -> None:
        """清单文件存在且六条规则齐备（D1–D6）。"""
        assert CHECKLIST.exists()
        text = CHECKLIST.read_text(encoding="utf-8")
        for rule in ("D1", "D2", "D3", "D4", "D5", "D6"):
            assert f"### {rule}." in text, f"清单缺 {rule}"


class TestScopeNoBatchMix:
    """D2：scope 不混批次标识（adaptation-institution-<n>-cases 已废止）。"""

    def test_default_research_eval_scope_no_batch_suffix(self) -> None:
        """config/research_eval.yaml（若存在）的 scope 值无 -cases 批次后缀。"""
        import yaml

        p = REPO_ROOT / "config" / "research_eval.yaml"
        if not p.exists():
            return  # 未建配置（默认关）不违反本规则
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        scope = (raw or {}).get("research_eval", {}).get("scope") or []
        for s in scope:
            assert not str(s).endswith("-cases"), f"scope 值 {s!r} 混批次标识"
            assert "-cases" not in str(s)

    def test_batch_id_is_separate_field(self) -> None:
        """批次维度走独立 run 字段（research_eval_runs.run_id / entry_source）。"""
        from bodydonor.models import ResearchEvalRun
        from bodydonor.research_eval import ENTRY_SOURCES

        # run 维度独立字段存在（批次/入口可区分，不靠 scope 字符串承载）
        assert "run_id" in ResearchEvalRun.__table__.columns
        assert set(ENTRY_SOURCES) == {"ingest", "eval", "coldstart", "distill"}


class TestSourceRenameNoAdmission:
    """D3：改 source 名拿不得蒸馏准入（§2.2/S7 阴性对照）。"""

    def test_institution_local_source_rejected(self) -> None:
        """source=institution_local（不补用途授权）→ (False, …)，阴性对照。"""
        from bodydonor.distill_data import check_distill_source

        allowed, reason = check_distill_source("institution_local")
        assert allowed is False
        assert reason  # 带原因（非静默拒绝）

    def test_whitelist_closed_set(self) -> None:
        """白名单是封闭集：total 教师 + 纯人工修正，新名字不在内。"""
        from bodydonor.distill_data import ALLOWED_TRAIN_SOURCES

        assert frozenset({"total", "manual-correction"}) == ALLOWED_TRAIN_SOURCES


class TestUnreviewedNotGroundTruth:
    """D5：未审核区域不进真值（reviewed 只含 replace ∪ deletable）。"""

    def test_reviewed_excludes_unreviewed(self) -> None:
        from bodydonor.label_contract import partition_regions, reviewed_mask

        domain = np.array([True, True, True, True, False])
        replace = np.array([True, False, False, False, False])
        deletable = np.array([False, True, False, False, False])
        regions = partition_regions(domain, replace, deletable)
        reviewed = reviewed_mask(regions)
        # 未审核区（index 2, 3）不在 reviewed
        assert not reviewed[2] and not reviewed[3]
        assert reviewed[0] and reviewed[1]
        # 全 unreviewed（无替换无删除）→ reviewed 全零
        regions2 = partition_regions(domain, np.zeros_like(domain), None)
        assert not reviewed_mask(regions2).any()


class TestDirectRunTotalWiring:
    """D6：直调 run_total 的独立入口须接研究运行配置校验 + 审计。"""

    def test_eval_entries_have_research_eval_guard(self) -> None:
        """三个既有独立入口（eval/coldstart/distill）源码含 load_research_eval。"""
        entries = [
            REPO_ROOT / "eval" / "evaluate_holdout.py",
            REPO_ROOT / "scripts" / "qc_coldstart.py",
            REPO_ROOT / "scripts" / "run_distill_teacher_inference.py",
        ]
        for p in entries:
            assert p.exists(), f"入口缺失：{p}"
            src = p.read_text(encoding="utf-8")
            if "run_total" in src:
                assert "load_research_eval" in src, (
                    f"{p.name} 直调 run_total 但未接 load_research_eval"
                    "（研究入口运行配置校验，§12）"
                )
                assert "log_run_line" in src, (
                    f"{p.name} 直调 run_total 但未接独立审计 log_run_line（§12）"
                )


class TestConvergenceDirectionGuard:
    """D1：收敛判定方向（相似度 vs 差异度）由属性测试钉住（复核在位）。"""

    def test_direction_properties_exist(self) -> None:
        src = (REPO_ROOT / "tests" / "test_interaction_metrics.py").read_text(
            encoding="utf-8"
        )
        assert "test_dice_one_always_converges" in src
        assert "test_dice_zero_never_converges" in src
        assert "test_all_unstable_never_converges" in src


class TestDeterminantGuard:
    """D4：determinant 符号无关性硬红线由测试钉住（复核在位）。"""

    def test_negative_determinant_test_exists(self) -> None:
        src = (REPO_ROOT / "tests" / "test_geometry_check.py").read_text(
            encoding="utf-8"
        )
        assert "test_negative_determinant_passes" in src


class TestSecondRoundGuards:
    """第二轮续跑 D7–D11（submit-nni 接线 + 6 nit 轮）guard 复核在位。"""

    def test_checklist_tracks_second_round_rules(self) -> None:
        """清单文件含 D7–D11 五条新规则。"""
        text = CHECKLIST.read_text(encoding="utf-8")
        for rule in ("D7", "D8", "D9", "D10", "D11"):
            assert f"### {rule}." in text, f"清单缺 {rule}"

    def test_allowlist_deployed_settings_hook_exists(self) -> None:
        """D7：allowlist 默认回退读部署方配置（_deployed_settings 钩子在位）。"""
        src = (REPO_ROOT / "src" / "bodydonor" / "ingest.py").read_text(
            encoding="utf-8"
        )
        assert "_deployed_settings" in src
        assert "OnPremLimits()" not in src.split("def ingest(")[1].split("def ")[0], (
            "ingest dicomweb 分支回退硬编码默认清单（D7 违反：应读 _deployed_settings）"
        )

    def test_frozen_dataclass_injection_retired(self) -> None:
        """D8：object.__setattr__ 注入路径退役（src 内清零）。"""
        src_dir = REPO_ROOT / "src" / "bodydonor"
        offenders = [
            p.name
            for p in src_dir.glob("*.py")
            if "object.__setattr__" in p.read_text(encoding="utf-8")
        ]
        assert offenders == [], f"src 内仍有 object.__setattr__ 注入：{offenders}"
        # pixel_dir 显式字段在 dataclass 契约内
        ingest_src = (REPO_ROOT / "src" / "bodydonor" / "ingest.py").read_text(
            encoding="utf-8"
        )
        assert "pixel_dir: Path | None = None" in ingest_src

    def test_flip_per_component_test_exists(self) -> None:
        """D9：flip 逐分量符号比对参数化测试在位。"""
        src = (REPO_ROOT / "tests" / "test_geometry_check.py").read_text(
            encoding="utf-8"
        )
        assert "test_flip_per_component_all_iop_orientations_pass" in src

    def test_preview_slice_differential_test_exists(self) -> None:
        """D10：预览切片双路径差分测试在位。"""
        src = (REPO_ROOT / "tests" / "test_v5_differential.py").read_text(
            encoding="utf-8"
        )
        assert "test_preview_slice_same_both_paths" in src

    def test_run_record_persistence_test_exists(self) -> None:
        """D11：三入口 record_research_run 落库测试在位（新连接回读）。"""
        src = (REPO_ROOT / "tests" / "test_wiring_nits_e.py").read_text(
            encoding="utf-8"
        )
        assert "test_ts_teacher_inference_persists_run_record" in src
        assert "test_ts_teacher_mask_persists_run_record" in src
        assert "test_distill_main_loop_persists_run_record" in src


class TestThirdRoundGuards:
    """第三轮（PR #11 评审修复轮）：清单 D12–D19 + 各 guard 测试存在。"""

    def test_checklist_tracks_third_round_rules(self) -> None:
        src = CHECKLIST.read_text(
            encoding="utf-8"
        )
        for n in range(12, 20):
            assert f"### D{n}." in src, f"清单缺 D{n}"
        assert "第三轮新增" in src

    def test_third_round_guard_tests_exist(self) -> None:
        root = Path(__file__).resolve().parents[1] / "tests"
        checks = {
            "test_geometry_check.py": ["TestDicomToRasConvention"],
            "test_review_api.py": [
                "TestSessionSubmitPersistence",
                "test_reviewed_mask_versioned_keys",
                "test_storage_path_unchanged_except_reviewed_key",
                "test_session_image_route_alive",
            ],
            "test_institution_session.py": [
                "TestSessionIntensityScaling",
                "TestSessionMultiSeries",
            ],
            "test_wiring_nits_e.py": [
                "test_distill_main_loop_persists_run_record",
                "TestResearchBudgetEnforced",
            ],
        }
        for fname, names in checks.items():
            src = (root / fname).read_text(encoding="utf-8")
            for name in names:
                assert name in src, f"{fname} 缺 guard {name}"


class TestShadowWalkthroughScratch:
    """P2-9：影子走查剧本须显式 scratch 隔离（DB/data_dir/storage/tmp/QC）。"""

    def test_shadow_doc_scratch_isolation(self) -> None:
        doc = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "shadow-walkthrough-script.md"
        ).read_text(encoding="utf-8")
        assert "BodyDonor-shadow-scratch" in doc
        assert "sqlite:////home/gogvf/work/BodyDonor-shadow/bodydonor.db" in doc
        assert "git checkout -- config/settings.yaml config/qc_thresholds.yaml" in doc
        assert "只读" in doc  # 公开原始输入只读引用
        assert "数据目录 `~/data/BodyDonor/`" not in doc


class TestFollowupGuards:
    """follow-up（P2-8/P2-9）：清单 D20–D21 + 各 guard 测试存在。"""

    def test_checklist_tracks_followup_rules(self) -> None:
        src = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "diff-trigger-checklist.md"
        ).read_text(encoding="utf-8")
        assert "### D20." in src
        assert "### D21." in src

    def test_followup_guard_tests_exist(self) -> None:
        root = Path(__file__).resolve().parents[1] / "tests"
        assert "test_keep_server_preserves_tmpd_and_server" in (
            root / "test_run_chain_keep_server.py"
        ).read_text(encoding="utf-8")
        assert "TestShadowWalkthroughScratch" in (
            root / "test_v3_diff_trigger_guards.py"
        ).read_text(encoding="utf-8")
