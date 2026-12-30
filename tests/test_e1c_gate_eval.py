"""e1c 门禁评估驱动：两种空类规则在原始计数上的聚合（纯函数，无 GPU/数据）。"""

from __future__ import annotations

import pytest

ege = pytest.importorskip("eval.e1c_gate_eval")


def _cell(case, cls, g, p, i):
    return {
        "case_id": case,
        "class_name": cls,
        "gt_voxels": g,
        "pred_voxels": p,
        "intersection_voxels": i,
    }


CELLS = [
    _cell("a", "liver", 10, 10, 10),  # 1.0
    _cell("b", "liver", 10, 0, 0),  # GT 有预测空 → 0.0
    _cell("a", "prostate", 0, 0, 0),  # 双空
    _cell("b", "prostate", 0, 5, 0),  # 仅假阳性
]


def test_gt_present_rule_excludes_gt_absent_cells():
    r = ege.gt_present_rule(CELLS, ["liver", "prostate"])
    assert r["per_class_dice"] == {"liver": 0.5}
    assert r["n_per_class"] == {"liver": 2}
    assert r["mean_dice"] == 0.5


def test_v2_rule_empty_empty_is_one_fp_is_zero():
    r = ege.v2_rule(CELLS, ["liver", "prostate"])
    assert r["per_class_dice"] == {"liver": 0.5, "prostate": 0.5}
    assert r["mean_dice"] == 0.5


def test_predict_refuses_nonempty_pred_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ege, "EVAL_ROOT", tmp_path)
    pred = ege.arm_dir("w", "pred", "final")
    pred.mkdir(parents=True)
    (pred / "x.nii.gz").write_bytes(b"")
    import argparse

    with pytest.raises(SystemExit, match="非空"):
        ege.cmd_predict(argparse.Namespace(arm="w", checkpoint="final"))
