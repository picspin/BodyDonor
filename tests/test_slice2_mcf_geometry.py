"""切片 2：MCF_T1_0021 几何对齐核实（结论独立记录，不并入 CHAOS 修复验收）。

工具链共用：同一套「图像-标签世界坐标对应」证据口径（affine 关系 + 数据对照）。

本测试只固化**可重复的事实**，不改 CrossPan manifest 计数、不改排除记录：
- 标签 affine 恰等于 diag(-1,-1,1) @ 图像 affine（x/y 方向相反，原点相同）；
- 数据对照**未指向** x/y 翻转：as-is 掩膜内/外强度对比 2.647，x/y 全翻后 1.770
  （只翻 x 1.796、只翻 y 1.976）；高分位亮组织与掩膜重合率 as-is 也更高
  （p90：0.696 vs 0.285）。即数据自身支持「标签按原体素索引与图像对齐」，
  affine 关系虽为 diag(-1,-1,1) 复合，哪一侧方向约定适用仍须上游/用户裁决。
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

    def test_data_does_not_favour_xy_flip(self) -> None:
        """图像强度对照：as-is 掩膜内/外对比高于 x/y 翻转后（数据不支持翻转标签）。"""
        _, _, arr, lab = self._load()
        m = lab > 0

        def contrast(mask: np.ndarray) -> float:
            return float(arr[mask].mean() / arr[~mask].mean())

        as_is = contrast(m)
        flipped = contrast(np.flip(m, axis=(0, 1)))
        assert as_is > 2.5
        assert flipped < as_is
        # 高分位亮组织重合率同向：as-is > 翻转
        bright = arr >= np.percentile(arr, 90)
        assert float((m & bright).sum() / m.sum()) > float(
            (np.flip(m, axis=(0, 1)) & bright).sum() / m.sum()
        )
        # 结论因此停在「affine 关系确定、适用哪一侧方向需用户裁决」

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
