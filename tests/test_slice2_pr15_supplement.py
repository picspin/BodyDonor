"""切片 2 PR15：补充统计（配对 / 短序列 / AMOS 双轨附报）与双肾 candidate 登记。"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
REGISTRY = REPO / "eval/mri_sequence_sensitive.json"


def _load():
    p = REPO / "scripts/slice2_pr15_supplement.py"
    spec = importlib.util.spec_from_file_location("pr15_supp", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_paired_stats_values_and_sign_test() -> None:
    mod = _load()
    diffs = [0.1, 0.2, 0.15, 0.05]
    st = mod.paired_stats(diffs)
    assert st["n"] == 4
    assert st["mean"] == pytest.approx(0.125)
    lo, hi = st["ci95_paired_t"]
    assert lo < st["mean"] < hi
    assert st["n_positive"] == 4 and st["n_negative"] == 0
    assert st["sign_test_binom_p"] == pytest.approx(2 * 0.5**4)
    # 区间半宽 = t(0.975,3) * sd / sqrt(n)
    from scipy import stats

    sd = (sum((d - 0.125) ** 2 for d in diffs) / 3) ** 0.5
    hw = stats.t.ppf(0.975, 3) * sd / math.sqrt(4)
    assert hi - st["mean"] == pytest.approx(hw)


def test_pair_cases_requires_both_sequences_min_slices() -> None:
    mod = _load()
    res = {
        "chaos_1_T1DUAL": {"n_slices": 35, "mean": 0.8, "per_class": {}},
        "chaos_1_T2SPIR": {"n_slices": 36, "mean": 0.9, "per_class": {}},
        "chaos_2_T1DUAL": {"n_slices": 26, "mean": 0.8, "per_class": {}},
        "chaos_2_T2SPIR": {"n_slices": 26, "mean": 0.9, "per_class": {}},
        "chaos_3_T1DUAL": {"n_slices": 30, "mean": 0.8, "per_class": {}},
        "chaos_3_T2SPIR": {"n_slices": 29, "mean": 0.9, "per_class": {}},
    }
    pairs = mod.pair_cases(res)
    assert pairs == [{"patient": "1", "t1": "chaos_1_T1DUAL", "t2": "chaos_1_T2SPIR"}]


def test_gt_state_five_categories() -> None:
    mod = _load()
    assert mod.GT_STATES == (
        "labeled_present",
        "confirmed_absent",
        "unlabeled",
        "coverage_uncertain",
        "not_applicable",
    )
    # 标注存在优先
    assert (
        mod.classify_gt_state(
            "prostate", gt_present=True, sex="M", pelvis_covered=True, has_teacher_channel=True
        )
        == "labeled_present"
    )
    # 性别确认不存在
    assert (
        mod.classify_gt_state(
            "prostate", gt_present=False, sex="F", pelvis_covered=True, has_teacher_channel=True
        )
        == "confirmed_absent"
    )
    assert (
        mod.classify_gt_state(
            "uterus", gt_present=False, sex="M", pelvis_covered=True, has_teacher_channel=False
        )
        == "confirmed_absent"
    )
    # 空标签不当缺席：有盆腔覆盖 → unlabeled，无覆盖 → coverage_uncertain
    assert (
        mod.classify_gt_state(
            "prostate", gt_present=False, sex="M", pelvis_covered=True, has_teacher_channel=True
        )
        == "unlabeled"
    )
    assert (
        mod.classify_gt_state(
            "prostate", gt_present=False, sex="M", pelvis_covered=False, has_teacher_channel=True
        )
        == "coverage_uncertain"
    )
    assert (
        mod.classify_gt_state(
            "urinary_bladder",
            gt_present=False,
            sex="M",
            pelvis_covered=False,
            has_teacher_channel=True,
        )
        == "coverage_uncertain"
    )
    assert (
        mod.classify_gt_state(
            "uterus", gt_present=False, sex="F", pelvis_covered=True, has_teacher_channel=False
        )
        == "not_applicable"
    )


def test_kidney_candidates_registered_not_promoted() -> None:
    doc = json.loads(REGISTRY.read_text(encoding="utf-8"))
    # 正式名单不变（CrossPan >0.15 口径）
    assert doc["sequence_sensitive_classes"] == ["pancreas"]
    cands = {c["class"]: c for c in doc["sequence_sensitive_candidates"]}
    assert set(cands) == {"kidney_left", "kidney_right"}
    for cls in ("kidney_left", "kidney_right"):
        ev = cands[cls]["evidence"]
        assert ev["dataset"] == "CHAOS"
        assert ev["comparison"] == "T1DUAL_InPhase_vs_T2SPIR"
        assert ev["paired_patients"] == 14
        assert ev["status"] == "candidate"
    # 正式类不在 candidate 里重复
    assert not set(cands) & set(doc["sequence_sensitive_classes"])


@pytest.mark.local_artifacts
def test_real_supplement_output_consistent() -> None:
    path = Path.home() / "data/BodyDonor/downloads/n1/slice2_eval/pr15_supplement.json"
    if not path.exists():
        pytest.skip("pr15_supplement.json 不在本机")
    d = json.loads(path.read_text(encoding="utf-8"))
    assert d["paired"]["n_pairs"] == 14
    for cls in ("liver", "kidney_right", "kidney_left", "spleen"):
        st = d["paired"]["per_organ"][cls]
        assert st["n"] == 14
        assert len(st["diffs"]) == 14
    # 左右肾分别给出且全部为正
    for cls in ("kidney_right", "kidney_left"):
        assert d["paired"]["per_organ"][cls]["n_positive"] == 14
    # 短序列 10 例（T1DUAL 4 + T2SPIR 6）
    short = d["short_series"]
    assert sum(1 for s in short if s["sequence"] == "T1DUAL") == 4
    assert sum(1 for s in short if s["sequence"] == "T2SPIR") == 6
    assert all(s["n_slices"] < 30 for s in short)
    assert all(s["coverage_mm"] > 0 and s["slice_thickness_mm"] > 0 for s in short)
    # 双轨主评分字段
    for v in d["amos_dual_track"]["classes"].values():
        assert set(v["gt_state_counts"]) == {
            "labeled_present",
            "confirmed_absent",
            "unlabeled",
            "coverage_uncertain",
            "not_applicable",
        }
        assert "positive_case_dice" in v
        assert "confirmed_absent_fp_rate" in v
        assert "confirmed_absent_fp_volume_ml" in v
