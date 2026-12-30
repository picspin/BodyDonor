"""e1c 扩集评估驱动：纯函数（冻结 §8 剔除、§9 判读、两臂 GT 一致性），无 GPU/数据。"""

from __future__ import annotations

import pytest

ee = pytest.importorskip("eval.e1c_expanded_eval")


@pytest.mark.parametrize(
    ("main", "paired", "want"),
    [
        ([0.001, 0.01], [0.0005, 0.02], "支持加权收益"),
        ([-0.01, -0.001], [-0.02, -0.0001], "提示加权损害"),
        ([0.001, 0.01], [-0.001, 0.02], "证据不足（收益未证实）"),  # 只一个下限 >0
        ([-0.01, 0.0], [-0.02, -0.001], "证据不足（收益未证实）"),  # 上限 =0 不算 <0
        ([0.0, 0.01], [0.001, 0.02], "证据不足（收益未证实）"),  # 下限 =0 不算 >0
    ],
)
def test_judge_frozen_s9(main, paired, want):
    assert ee.judge(main, paired) == want


def test_excluded_union_drops_from_both_arms():
    recs = {"w": {"excluded": ["amos_0008"]}, "u": {"excluded": ["amos_0013", "amos_0008"]}}
    assert ee.excluded_union(recs) == ["amos_0008", "amos_0013"]


def test_missing_cases(tmp_path):
    (tmp_path / "a.nii.gz").write_bytes(b"x")
    assert ee.missing_cases(tmp_path, ["a", "b"]) == ["b"]


def _c(arm, case, cls, g, p=0, i=0):
    return {
        "arm": arm,
        "case_id": case,
        "class_name": cls,
        "gt_voxels": g,
        "pred_voxels": p,
        "intersection_voxels": i,
    }


def test_build_cd_rejects_gt_mismatch_between_arms():
    with pytest.raises(AssertionError):
        ee.build_cd([_c("w", "a", "liver", 5), _c("u", "a", "liver", 6)], ["liver"])


def test_label15_subset_splits_present_and_absent():
    cells = [
        _c("w", "a", "prostate", 10, 10, 10),
        _c("u", "a", "prostate", 10, 0, 0),
        _c("w", "b", "prostate", 0, 4, 0),
        _c("u", "b", "prostate", 0, 0, 0),
    ]
    cd = ee.build_cd(cells, ["prostate"])
    r = ee.label15_subset(cd, ["a", "b"], {"a": 1.0, "b": 0.5})
    assert r["n_gt_present"] == 1 and r["gt_absent_cases"] == ["b"]
    assert r["w"]["dice_mean_gt_present"] == 1.0 and r["u"]["dice_mean_gt_present"] == 0.0
    assert r["w"]["fp_cases"] == 1 and r["w"]["fp_ml_by_case"] == {"b": 2.0}
    assert r["u"]["fp_cases"] == 0
