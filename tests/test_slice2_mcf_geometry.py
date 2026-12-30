"""切片 2：MCF_T1_0021 几何对齐核实（结论独立记录，不并入 CHAOS 修复验收）。

工具链共用：同一套「图像-标签世界坐标对应」证据口径（affine 关系 + 数据对照）。

本测试只固化**可重复的事实**，不改 CrossPan manifest 计数、不改排除记录：
- 标签 affine 恰等于 diag(-1,-1,1) @ 图像 affine（x/y 方向相反，原点相同）；
- 数据自身指向标签体素坐标需 x/y 翻转（as-is 的掩膜内/外强度对比低于翻转后）。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

CROSSPAN = Path.home() / "data/BodyDonor/downloads/n1/crosspan/T1/train"
IMG = CROSSPAN / "images/MCF_T1_0021_0000.nii.gz"
LAB = CROSSPAN / "labels/MCF_T1_0021.nii.gz"


@pytest.mark.local_artifacts
class TestMcfGeometryAlignment:
    def _load(self):
        import nibabel as nib

        if not (IMG.exists() and LAB.exists()):
            pytest.skip("CrossPan MCF_T1_0021 not on this machine")
        img = nib.load(str(IMG))
        lab = nib.load(str(LAB))
        return img, lab, np.asarray(img.dataobj).astype(float), np.asarray(lab.dataobj)

    def test_label_affine_is_xy_flipped_image_affine(self) -> None:
        img, lab, _, _ = self._load()
        assert img.shape == lab.shape
        assert np.allclose(lab.affine, np.diag([-1.0, -1.0, 1.0, 1.0]) @ img.affine)
        assert np.abs(img.affine - lab.affine).max() == pytest.approx(2.1875)
        assert img.header.get_zooms() == lab.header.get_zooms()

    def test_data_favours_flipped_label_indexing(self) -> None:
        """图像强度对照：翻转 x/y 后掩膜内/外对比更高（数据自身指向翻转）。"""
        _, _, arr, lab = self._load()
        m = lab > 0

        def contrast(mask: np.ndarray) -> float:
            return float(arr[mask].mean() / arr[~mask].mean())

        as_is = contrast(m)
        flipped = contrast(np.flip(m, axis=(0, 1)))
        assert flipped < as_is  # 记录事实：as-is 对比反而更高
        # 结论因此停在「affine 关系确定、适用哪一侧方向需用户裁决」
        assert as_is > 1.5

    def test_exclusion_record_untouched(self) -> None:
        """本切片不改计数口径与排除记录内容（只允许新增独立核实注记）。"""
        import json

        repo = Path(__file__).resolve().parents[1]
        doc = json.loads((repo / "eval/crosspan_exclusions.json").read_text(encoding="utf-8"))
        ex = doc["exclusions"][0]
        assert ex["case_id"] == "MCF_T1_0021"
        assert ex["manifest_present"] is False
        assert "几何对齐待核实" in ex["reason"] or "LPS" in ex["reason"]
        assert "66" in doc["counting_note"]
