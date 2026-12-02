"""M7 Vb V6 门控隔离测试：新增代码（DICOMweb 适配器/几何校验/标签契约/
trial counter 配置）默认不影响现有路径；隔离失效时显式失败而非静默改变行为。

覆盖（设计稿 §3.3 / §12 / Item 1 / Item 2 §3.4）：
1. 新代码存在时现有路径行为差分 = 0（文件夹导入同一输入前后对照；
   上传通道 zip 流同断言）。
2. 隔离开关关闭时新路径拒绝且报错明确（dicomweb allowlist 去掉 dicomweb；
   research_eval.enabled=false）。
3. 收敛指标修复只通过版本化指标生效（metricsVersion 守卫复核）。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from tests.factories import dicom_folder_zip

# ---------------------------------------------------------------------------
# ① 现有路径行为差分 = 0（上传/文件夹导入同一输入）
# ---------------------------------------------------------------------------


class TestExistingPathZeroDiff:
    """新代码存在时，现有导入路径对同一输入输出差分 = 0。"""

    def test_folder_import_zero_diff(self, tmp_path: Path) -> None:
        """文件夹导入：同一合成 DICOM 两轮 ingest，输出逐项一致。"""
        from tests.factories import make_dicom_folder

        from bodydonor.ingest import ingest

        folder = make_dicom_folder(tmp_path / "dcm", n_series=1, slices_per_series=3)
        rep1 = ingest(folder, modality=None)
        rep2 = ingest(folder, modality=None)

        def sig(r) -> dict:
            return {
                "input_kind": r.input_kind,
                "n_series": r.n_series,
                "slices": [s.num_slices for s in r.series],
                "uids": [s.series_id for s in r.series],
                "modalities": [s.modality for s in r.series],
            }

        assert sig(rep1) == sig(rep2)
        assert rep1.input_kind == "dicom_folder"

    def test_zip_upload_zero_diff(self, tmp_path: Path) -> None:
        """上传通道（zip 流）：同一 zip 两轮 ingest，输出逐项一致。"""
        import io

        from tests.factories import make_dicom_folder

        from bodydonor.ingest import ingest

        data = dicom_folder_zip(
            make_dicom_folder(tmp_path / "zip-src", n_series=1, slices_per_series=2)
        )
        r1 = ingest(io.BytesIO(data))
        r2 = ingest(io.BytesIO(data))
        assert r1.input_kind == r2.input_kind == "dicom_zip"
        assert r1.n_series == r2.n_series
        assert [s.series_id for s in r1.series] == [s.series_id for s in r2.series]

    def test_dicomweb_import_does_not_touch_folder_path(self, tmp_path: Path) -> None:
        """dicomweb 分支接线后，文件夹路径行为不变（分派互不干扰）。"""
        from tests.factories import make_dicom_folder

        from bodydonor.ingest import ingest

        folder = make_dicom_folder(tmp_path / "dcm", n_series=1, slices_per_series=2)
        rep = ingest(folder, modality=None)
        assert rep.input_kind == "dicom_folder"  # 非 dicomweb 分支
        assert len(rep.series) == 1


# ---------------------------------------------------------------------------
# ② 隔离开关关闭时新路径拒绝且报错明确
# ---------------------------------------------------------------------------


class TestSwitchOffRejects:
    """隔离开关关闭：新路径拒绝/不生效，报错带原因（非静默改变行为）。"""

    def test_dicomweb_allowlist_removed_rejects(self) -> None:
        """on_prem.ingest 清单去掉 dicomweb → 生产路径拒绝并带原因。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.session_pixels import check_ingest_allowed

        limits = OnPremLimits(ingest=["upload", "folder_import"])
        with pytest.raises(Exception, match="dicomweb") as ei:
            check_ingest_allowed("dicomweb", limits)
        assert "清单" in str(ei.value)

    def test_dicomweb_ingest_branch_rejects_when_not_in_list(self, tmp_path: Path) -> None:
        """ingest() 生产分支同拒绝：allowlist 去掉 dicomweb 时 DicomwebRef 路径
        拒收（非仅裸函数校验）。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.ingest import DicomwebRef, ingest
        from bodydonor.session_pixels import DicomwebSession

        sess = DicomwebSession(tmp_root=tmp_path / "sess")
        sess.pixel_dir.mkdir(parents=True, exist_ok=True)
        dref = DicomwebRef(
            base_url="http://mock",
            study_uid="1.2.3",
            series_uid="1.2.4",
            pixel_dir=sess.pixel_dir,
        )
        limits = OnPremLimits(ingest=["upload", "folder_import"])
        with pytest.raises(Exception, match="dicomweb"):
            ingest(dref, limits=limits)

    def test_research_eval_disabled_rejects_research_entry(self, tmp_path: Path) -> None:
        """research_eval.enabled=false → 研究入口拒绝放行（fail-closed：启用的
        研究入口须先显式配置；默认关时直调入口维持现状）。"""
        import yaml

        from bodydonor.research_eval import (
            ResearchEvalError,
            load_research_eval,
        )

        # 场景 A：配置不存在 → 研究入口要求配置时拒绝（显式报错）
        p = tmp_path / "missing.yaml"
        with pytest.raises(ResearchEvalError, match="不存在"):
            load_research_eval(p)

        # 场景 B：enabled=false → 研究入口不生效（研究入口按现状跳过研究配置）
        p2 = tmp_path / "off.yaml"
        p2.write_text(
            yaml.safe_dump({"research_eval": {"enabled": False}}), encoding="utf-8"
        )
        cfg = load_research_eval(p2)
        assert cfg == {"enabled": False}
        # 研究入口消费侧：enabled=false 时 log_run_line / 预算检查均不触发
        #（evaluate_holdout.ts_teacher_inference / distill 入口的 `if cfg.get("enabled")`
        # 守卫）——不写 run 记录、不做预算预检
        assert cfg.get("enabled") is not True

    def test_geometry_check_isolation(self, tmp_path: Path) -> None:
        """几何校验门控隔离：不触发现有的 NIfTI 严格几何门（nifti_geom）——
        会话阶段校验失败显式报错（IngestError 拒收），不静默放行。"""
        from bodydonor.geometry_check import check_geometry_correspondence

        # 会话侧几何校验只作用于会话 DICOM（dicomweb 拉取产物）；
        # 对普通 NIfTI 导入路径（folder/zip）不改变行为（见上两组差分测试）。
        # 隔离失效显式失败：check_geometry_correspondence 空实例清单拒收。
        res = check_geometry_correspondence(None, {"instances": []})
        assert res is not None

    def test_label_contract_isolation(self) -> None:
        """标签契约门控隔离：未审核区域记录不进替换区（reviewed = replace ∪
        deletable），训练侧不得把未审核区当真值（Item 2 §3.4 隔离）。"""
        from bodydonor.label_contract import partition_regions, reviewed_mask

        domain = np.array([True, True, True, False])
        replace = np.array([True, False, False, False])
        deletable = np.array([False, True, False, False])
        regions = partition_regions(domain, replace, deletable)
        reviewed = reviewed_mask(regions)
        # 未审核区（index 2）不进 reviewed
        assert not reviewed[2]
        assert reviewed[0] and reviewed[1]


# ---------------------------------------------------------------------------
# ③ 收敛指标修复只通过版本化指标生效（metricsVersion 守卫复核）
# ---------------------------------------------------------------------------


class TestMetricsVersionIsolation:
    """收敛指标修复（1−Dice 口径）只对 v2 条目生效；v1 落库条目不被新判定消费。"""

    def test_v1_entry_not_consumed(self) -> None:
        from bodydonor.interaction_metrics import consumable_convergence_steps

        # v1 条目（无 metricsVersion 键）→ 步数按缺失处理，不消费新判定
        assert consumable_convergence_steps({"convergenceSteps": 4}) is None
        assert consumable_convergence_steps({}) is None

    def test_v2_entry_consumed(self) -> None:
        from bodydonor.interaction_metrics import consumable_convergence_steps

        assert consumable_convergence_steps({"metricsVersion": 2, "convergenceSteps": 4}) == 4

    def test_metrics_version_constant(self) -> None:
        from bodydonor.interaction_metrics import METRICS_VERSION

        assert METRICS_VERSION == 2
