"""PR15 Copilot Fix3 批次 B（N1/N6/N7）+ 相邻 Fix2 Minor（NaN mean / pair_cases / 空记录）。"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import pytest
from tests.test_slice2_calib_report import _doc, _edit, _fixture, _run
from tests.test_slice2_pr15_writeback import _run_verify, _synthetic

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ N1 层数核对


def test_n1_consistent_slices_scored(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    assert _run(s2, v2).returncode == 0
    c = _doc(s2)["cases"]["chaos_21_T1DUAL"]
    assert c["score"]["status"] == "scored"


@pytest.mark.parametrize("rec_n", [35, 40, 29])
def test_n1_record_slices_disagree_with_convert_excluded(tmp_path: Path, rec_n: int) -> None:
    """记录 n_slices 与 convert_report 已验收层数（34）不一致 → 排除并写明原因。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T1DUAL"].update(n_slices=rec_n),
    )
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c = doc["cases"]["chaos_21_T1DUAL"]
    assert c["score"]["status"] == "excluded"
    assert "convert_report" in c["score"]["reason"] and "层数" in c["score"]["reason"]
    assert "chaos_21_T1DUAL" not in doc["version_record"]["valid_calib_ids"]


def test_n1_convert_slices_missing_excluded(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].pop("n_slices"))
    assert _run(s2, v2).returncode == 0
    assert _doc(s2)["cases"]["chaos_21_T1DUAL"]["score"]["status"] == "excluded"


def test_n1_amos_not_applicable_not_killed(tmp_path: Path) -> None:
    """AMOS 无 convert 条目：走 not_applicable，照常 scored。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    assert _run(s2, v2).returncode == 0
    c = _doc(s2)["cases"]["amos_0507"]
    assert c["geometry"]["status"] == "not_applicable"
    assert c["score"]["status"] == "scored"


def test_n1_observation_slices_disagree_excluded(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "chaos_new_results.json", lambda d: d["results"]["chaos_21_T2SPIR"].update(n_slices=40)
    )
    assert _run(s2, v2).returncode == 0
    obs = _doc(s2)["version_record"]["observation_cases"]["chaos_21_T2SPIR"]
    assert obs["status"] == "excluded" and obs["mean_dice"] is None
    assert "convert_report" in obs["reason"]


# ------------------------------------------------------------------ Minor：NaN mean


def test_minor_nan_mean_not_scored(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    p = s2 / "amos_calib_results.json"
    p.write_text(p.read_text().replace('"mean": 0.77', '"mean": NaN'))
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    assert doc["cases"]["amos_0507"]["score"]["status"] == "excluded"
    assert "amos_0507" not in doc["version_record"]["valid_calib_ids"]


# ------------------------------------------------------------------ Minor：supplement


def test_minor_pair_cases_t1_reason_kept() -> None:
    """同一患者两序列都不合格：excluded 原因优先保留 T1DUAL（原条件恒真、后者覆盖）。"""
    mod = _load("slice2_pr15_supplement", "scripts/slice2_pr15_supplement.py")
    z = "0" * 64
    e = {
        "n_slices": 35,
        "n_slices_with_gt": 35,
        "pixel_layer_check": True,
        "gt_layer_check": True,
        "gt_covers_all_layers": True,
        "residual_after_mm": 1e-5,
        "residual_reread_mm": 1e-5,
        "image_sha256": z,
        "label_sha256": z,
    }
    rec = {"n_slices": 35, "mean": 0.8, "per_class": {}, "input_sha256": "1" * 64, "gt_sha256": z}
    res = {"chaos_1_T1DUAL": dict(rec), "chaos_1_T2SPIR": dict(rec)}
    geo = {"1_T1DUAL": e, "1_T2SPIR": e}
    pairs, excluded = mod.pair_cases(res, geo)
    assert pairs == []
    assert excluded == [{"patient": "1", "reason": excluded[0]["reason"]}]
    assert excluded[0]["reason"].startswith("chaos_1_T1DUAL")


@pytest.mark.parametrize("rec", [None, {}, {"per_class": {}}, {"mean": float("nan")}])
def test_minor_amos_empty_record_not_eligible(rec) -> None:
    mod = _load("slice2_pr15_supplement", "scripts/slice2_pr15_supplement.py")
    ok, excl = mod.eligible_amos_ids({"amos_0001": rec, "amos_0002": {"mean": 0.7}})
    assert ok == ["amos_0002"]
    assert [x["case_id"] for x in excl] == ["amos_0001"]


# ------------------------------------------------------------------ N6 ref 传原图


def _amos_env(tmp_path: Path, monkeypatch, *, img_aff=None, img_shape=(8, 8, 4)):
    import nibabel as nib
    import numpy as np
    from tests.test_slice2_calib_cache_fingerprint import _write_all_classes

    mod = _load("run_slice2_mr_calib", "scripts/run_slice2_mr_calib.py")
    cid = "amos_0001"
    amos = tmp_path / "amos"
    for sub in ("imagesTr", "labelsTr"):
        (amos / sub).mkdir(parents=True)
    aff = np.eye(4) if img_aff is None else img_aff
    nib.save(
        nib.Nifti1Image(np.ones(img_shape, np.float32), aff),
        str(amos / "imagesTr" / f"{cid}.nii.gz"),
    )
    gt = np.zeros((8, 8, 4), np.uint8)
    gt[2:6, 2:6, :] = 6  # AMOS liver
    nib.save(nib.Nifti1Image(gt, np.eye(4)), str(amos / "labelsTr" / f"{cid}.nii.gz"))
    monkeypatch.setattr(mod, "N1_DATA", tmp_path / "n1")
    monkeypatch.setattr(mod, "AMOS", amos)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(cid, "amos_mri")])
    monkeypatch.setattr(mod, "_existing_worked", lambda: {})

    def fake_infer(image_path, out_dir, job_id):
        _write_all_classes(out_dir)  # 预测与 GT 同网格（eye, (8,8,4)）
        return {"wall_seconds": 0.0}

    monkeypatch.setattr(mod, "_infer", fake_infer)
    out = tmp_path / "out"
    rc = mod._run_group("amos_calib", out, 0)
    rec = json.loads((out / "amos_calib_results.json").read_text())["results"][cid]
    return rc, rec, out


def test_n6_amos_matching_grid_scored(tmp_path: Path, monkeypatch) -> None:
    rc, rec, _ = _amos_env(tmp_path, monkeypatch)
    assert rc == 0 and rec["mean"] == pytest.approx(1.0)


def test_n6_amos_gt_affine_vs_image_mismatch_fail_closed(tmp_path: Path, monkeypatch) -> None:
    import numpy as np

    aff = np.eye(4)
    aff[:3, 3] = [5.0, 0.0, 0.0]  # image 网格平移；GT 与预测仍同网格（旧代码自比放行）
    rc, rec, out = _amos_env(tmp_path, monkeypatch, img_aff=aff)
    assert rc == 1
    assert "error" in rec and "mean" not in rec
    # 不进缓存：重跑仍为 error（不复用）
    lines = (out / "amos_calib_cases.jsonl").read_text().splitlines()
    assert all("mean" not in json.loads(ln) for ln in lines)


def test_n6_amos_gt_shape_vs_image_mismatch_fail_closed(tmp_path: Path, monkeypatch) -> None:
    rc, rec, _ = _amos_env(tmp_path, monkeypatch, img_shape=(8, 8, 5))
    assert rc == 1 and "error" in rec and "mean" not in rec


# ------------------------------------------------------------------ N7 非有限 affine


def _nonfinite(tmp_path: Path, side: str, bad: float) -> dict:
    import nibabel as nib
    import numpy as np

    v2, ts = _synthetic(tmp_path)
    cid = "chaos_1_T1DUAL"
    if side == "ref":
        p = v2 / f"{cid}_image.nii.gz"
    else:
        p = ts / cid / "liver.nii.gz"
    img = nib.load(str(p))
    aff = img.affine.copy()
    aff[0, 3] = bad
    new = nib.Nifti1Image(np.asarray(img.dataobj), aff)
    # nibabel 保存会把 NaN/Inf affine 写进 sform；直接写 header 以保留非有限值
    new.header.set_sform(aff, code=1)
    new.header.set_qform(None, code=0)
    nib.save(new, str(p))
    assert not np.isfinite(nib.load(str(p)).affine).all()
    r = _run_verify(v2, ts, tmp_path / "o.json")
    return r, json.loads((tmp_path / "o.json").read_text())["cases"][cid] if (
        tmp_path / "o.json"
    ).exists() else None


@pytest.mark.parametrize("side", ["ref", "pred"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_n7_nonfinite_affine_fail_closed(tmp_path: Path, side: str, bad: float) -> None:
    r, row = _nonfinite(tmp_path, side, bad)
    assert r.returncode != 0, r.stdout
    assert row is not None and row["ok"] is False
    assert any("非有限" in e for e in row["errors"])


def test_n7_finite_path_unchanged(tmp_path: Path) -> None:
    v2, ts = _synthetic(tmp_path)
    r = _run_verify(v2, ts, tmp_path / "o.json")
    row = json.loads((tmp_path / "o.json").read_text())["cases"]["chaos_1_T1DUAL"]
    assert r.returncode == 0 and row["ok"] is True and row["errors"] == []
    assert row["affine_max_abs_diff"] == 0.0 and math.isfinite(row["origin_max_abs_diff_mm"])


# ------------------------------------------------------------------ N8 注记计数动态化


def _note(s2: Path) -> str:
    return _doc(s2)["version_record"]["gt_fingerprint_note"]


def test_n8_note_counts_follow_input(tmp_path: Path) -> None:
    """fixture：冻结名单内 CHAOS 记录 2 例（21/2）+ 观察 1 例（21 T2SPIR）全 matched。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    assert _run(s2, v2).returncode == 0
    note = _note(s2)
    for stale in ("90 例", "20 例", "14 例", "2027-01-02"):
        assert stale not in note, stale
    assert "冻结名单 CHAOS matched 2/2" in note
    assert "观察集 matched 1/1" in note
    fp = _doc(s2)["version_record"]["gt_fingerprint_counts"]
    assert fp == {
        "frozen_chaos": {"matched": 2, "mismatch": 0},
        "observation": {"matched": 1, "mismatch": 0},
        "results_with_gt_sha256": 3,  # 三组结果记录合计（old 2 + new 3 + amos 2）
        "results_total": 7,
    }


def test_n8_note_counts_mismatch_rerun(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T1DUAL"].update({"gt_sha256": "9" * 64}),
    )
    _edit(s2 / "chaos_new_results.json", lambda d: d["results"]["chaos_21_T2SPIR"].pop("gt_sha256"))
    assert _run(s2, v2).returncode == 0
    note = _note(s2)
    assert "冻结名单 CHAOS matched 1/2" in note
    assert "观察集 matched 0/1" in note
    fp = _doc(s2)["version_record"]["gt_fingerprint_counts"]
    assert fp["frozen_chaos"] == {"matched": 1, "mismatch": 1}
    assert fp["results_with_gt_sha256"] == 2
