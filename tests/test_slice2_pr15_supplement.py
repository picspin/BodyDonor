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
        assert "confirmed_absent_fp_volume_ml_mean_over_fp_cases" in v
        assert "confirmed_absent_pred_volume_ml_mean_over_all_absent" in v
        assert "confirmed_absent_fp_volume_ml" not in v
    # 分母未无声缩小：30 例全部进入 cells
    assert len({c["case_id"] for c in d["amos_dual_track"]["cells"]}) == 30


# ---------------------------------------------------------------------------
# Minor5（pr15-fix）：口径
# ---------------------------------------------------------------------------


def test_min_slices_imported_from_series_selector() -> None:
    from bodydonor import series_selector

    mod = _load()
    assert mod.MIN_SLICES is series_selector.MIN_SLICES
    assert "MIN_SLICES = 30" not in (REPO / "scripts/slice2_pr15_supplement.py").read_text(
        encoding="utf-8"
    )


def _fake_amos(tmp_path: Path, *, with_gt: tuple[str, ...], pred_prostate: dict[str, int]):
    import nibabel as nib
    import numpy as np

    root, ts = tmp_path / "amos", tmp_path / "ts"
    (root / "labelsTr").mkdir(parents=True)
    meta = tmp_path / "meta.csv"
    lines = ["amos_id,Patient's Sex"]
    for cid in ("amos_0001", "amos_0002", "amos_0003"):
        if cid in with_gt:
            nib.save(
                nib.Nifti1Image(np.zeros((4, 4, 4), np.uint8), np.eye(4)),
                str(root / "labelsTr" / f"{cid}.nii.gz"),
            )
        (ts / cid).mkdir(parents=True)
        m = np.zeros((4, 4, 4), np.uint8)
        m.flat[: pred_prostate.get(cid, 0)] = 1
        nib.save(nib.Nifti1Image(m, np.eye(4)), str(ts / cid / "prostate.nii.gz"))
        lines.append(f"{int(cid.split('_')[1])},F")
    meta.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root, ts, meta


def test_amos_gt_missing_raises(tmp_path: Path) -> None:
    mod = _load()
    root, ts, meta = _fake_amos(tmp_path, with_gt=("amos_0001", "amos_0002"), pred_prostate={})
    with pytest.raises(FileNotFoundError, match="amos_0003"):
        mod.amos_dual_track(
            ["amos_0001", "amos_0002", "amos_0003"], amos_root=root, ts_root=ts, meta_csv=meta
        )


def test_fp_volume_fields_distinguish_denominators(tmp_path: Path) -> None:
    mod = _load()
    ids = ("amos_0001", "amos_0002", "amos_0003")
    # 三名女性 → prostate confirmed_absent；仅 0001 预测 8 vox（1 mm³/vox → 0.008 ml）
    root, ts, meta = _fake_amos(tmp_path, with_gt=ids, pred_prostate={"amos_0001": 8})
    pr = mod.amos_dual_track(list(ids), amos_root=root, ts_root=ts, meta_csv=meta)["classes"][
        "prostate"
    ]
    assert pr["confirmed_absent_n"] == 3 and pr["confirmed_absent_fp_n"] == 1
    assert pr["confirmed_absent_fp_volume_ml_mean_over_fp_cases"] == pytest.approx(0.008)
    assert pr["confirmed_absent_pred_volume_ml_mean_over_all_absent"] == pytest.approx(0.008 / 3)
    assert "confirmed_absent_fp_volume_ml" not in pr


def test_unlabeled_definition_matches_code(tmp_path: Path) -> None:
    """其余器官 GT 空 → unlabeled（无盆腔覆盖条件）；定义文字须写明这一点。"""
    mod = _load()
    assert (
        mod.classify_gt_state(
            "spleen", gt_present=False, sex="M", pelvis_covered=False, has_teacher_channel=True
        )
        == "unlabeled"
    )
    root, ts, meta = _fake_amos(tmp_path, with_gt=("amos_0001",), pred_prostate={})
    defs = mod.amos_dual_track(["amos_0001"], amos_root=root, ts_root=ts, meta_csv=meta)[
        "gt_state_definitions"
    ]
    assert "其余器官 GT 空即记此" in defs["unlabeled"]


# ---------------------------------------------------------------------------
# PR15 Copilot 批次 4（C10/C14）：缺失预测不静默
# ---------------------------------------------------------------------------


def test_missing_prediction_not_counted_as_absent(tmp_path: Path) -> None:
    """prostate 预测文件缺失：记 pred_missing，不进 confirmed_absent 分母、不按 0 计 FP。"""
    mod = _load()
    ids = ("amos_0001", "amos_0002", "amos_0003")
    root, ts, meta = _fake_amos(tmp_path, with_gt=ids, pred_prostate={"amos_0001": 8})
    (ts / "amos_0002" / "prostate.nii.gz").unlink()
    pr = mod.amos_dual_track(list(ids), amos_root=root, ts_root=ts, meta_csv=meta)["classes"][
        "prostate"
    ]
    assert pr["prediction_missing_n"] == 1
    assert pr["confirmed_absent_n"] == 2
    assert pr["confirmed_absent_fp_rate"] == pytest.approx(0.5)
    assert pr["confirmed_absent_pred_volume_ml_mean_over_all_absent"] == pytest.approx(0.004)


def test_pred_dirs_follow_calib_records(tmp_path: Path) -> None:
    """附报读 calib 记录的实际预测目录（复用 mri_gate 目录时可读）；目录缺失报错。"""
    mod = _load()
    local, hist = tmp_path / "ts_out", tmp_path / "mri_gate/ts_out"
    (local / "amos_0001").mkdir(parents=True)
    (hist / "amos_0002").mkdir(parents=True)
    res = {
        "amos_0001": {"mean": 0.8},
        "amos_0002": {
            "mean": 0.8,
            "inference": {"reused": True, "ts_dir": str(hist / "amos_0002")},
        },
        "amos_0003": {"mean": 0.8, "ts_dir": str(hist / "amos_0003")},
    }
    with pytest.raises(FileNotFoundError, match="amos_0003"):
        mod.amos_pred_dirs(res, local)
    del res["amos_0003"]
    dirs = mod.amos_pred_dirs(res, local)
    assert dirs == {"amos_0001": local / "amos_0001", "amos_0002": hist / "amos_0002"}


def test_reused_dir_read_in_dual_track(tmp_path: Path) -> None:
    """ts_dirs 指向非本地目录时读该目录（不把合法复用误判为缺失）。"""
    mod = _load()
    root, ts, meta = _fake_amos(tmp_path, with_gt=("amos_0001",), pred_prostate={"amos_0001": 8})
    moved = tmp_path / "elsewhere"
    (ts / "amos_0001").rename(moved)
    pr = mod.amos_dual_track(
        ["amos_0001"],
        amos_root=root,
        ts_root=ts,
        meta_csv=meta,
        ts_dirs={"amos_0001": moved},
    )["classes"]["prostate"]
    assert pr["prediction_missing_n"] == 0 and pr["confirmed_absent_fp_n"] == 1
