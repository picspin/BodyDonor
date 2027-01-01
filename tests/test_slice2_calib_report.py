"""切片 2 / B1+B2：有效校准清单与描述性报告生成测试（纯文件级，不跑 GPU）。

- 几何通过 ≠ 进入校准：层数 < MIN_SLICES 的病例即使几何通过也排除，原因写明。
- 冻结名单不删 ID：valid_calib 覆盖 mri_calib.txt 全部 50 条，逐例带三类资格。
- 有效样本数不预设 50（按输入算）。
- 版本记录含输入内容哈希 / 转换版本 / 教师与推理配置。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/build_slice2_calib_report.py"


def _write(p: Path, obj) -> None:
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _entry(r: float, img: str) -> dict:
    """完整验收通过的 convert_report 条目（image 指纹 = 结果 input_sha256）。"""
    return {
        "n_slices": 34,
        "n_slices_with_gt": 34,
        "pixel_layer_check": True,
        "gt_layer_check": True,
        "gt_covers_all_layers": True,
        "residual_after_mm": r,
        "residual_reread_mm": r,
        "image_sha256": img * 64,
        "label_sha256": "f" * 64,
    }


def _fixture(tmp_path: Path, *, include_all: bool = True) -> tuple[Path, Path]:
    s2 = tmp_path / "slice2"
    v2 = tmp_path / "v2"
    s2.mkdir()
    v2.mkdir()
    _write(
        s2 / "chaos_old_results.json",
        {
            "results": {
                "chaos_21_T1DUAL": {"mean": 0.80, "per_class": {"liver": 0.9}, "n_slices": 34},
                "chaos_2_T1DUAL": {"mean": 0.78, "per_class": {"liver": 0.9}, "n_slices": 26},
            }
        },
    )
    new = {
        "chaos_21_T1DUAL": {
            "mean": 0.81,
            "per_class": {"liver": 0.91},
            "n_slices": 34,
            "input_sha256": "a" * 64,
            "gt_sha256": "f" * 64,
        },
        "chaos_2_T1DUAL": {
            "mean": 0.79,
            "per_class": {"liver": 0.92},
            "n_slices": 26,
            "input_sha256": "b" * 64,
            "gt_sha256": "f" * 64,
        },
        "chaos_21_T2SPIR": {
            "mean": 0.85,
            "per_class": {"liver": 0.93},
            "n_slices": 31,
            "input_sha256": "c" * 64,
            "gt_sha256": "f" * 64,
        },
    }
    if include_all:
        for i in range(1, 18):
            new[f"chaos_{90 + i}_T1DUAL"] = {
                "mean": 0.70,
                "per_class": {"liver": 0.8},
                "n_slices": 35,
                "input_sha256": f"{i:064d}",
            }
    _write(s2 / "chaos_new_results.json", {"results": new})
    _write(
        s2 / "amos_calib_results.json",
        {
            "results": {
                "amos_0507": {
                    "mean": 0.77,
                    "per_class": {"liver": 0.9},
                    "n_slices": 72,
                    "input_sha256": "d" * 64,
                },
                "amos_0508": {"error": "boom", "n_slices": 320},
            }
        },
    )
    conv = {
        "21": {"T1DUAL": _entry(1e-5, "a"), "T2SPIR": _entry(2e-5, "c")},
        "2": {"T1DUAL": _entry(3e-5, "b")},
    }
    _write(v2 / "convert_report.json", conv)
    _write(
        v2 / "version.json",
        {
            "conversion_version": "v2_mr_geometry",
            "residual_threshold_mm": 1e-3,
            "zip_sha256": "e" * 64,
        },
    )
    return s2, v2


def _run(s2: Path, v2: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--slice2-dir", str(s2), "--v2-dir", str(v2)],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )


def test_valid_list_min_slices_not_bypassed_by_geometry(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path)
    r = _run(s2, v2)
    assert r.returncode == 0, r.stderr[-2000:]
    doc = json.loads((s2 / "valid_calib.json").read_text(encoding="utf-8"))
    cases = doc["cases"]
    # 冻结名单 50 条全部有记录（未删 ID）
    assert len(cases) == 50
    c2 = cases["chaos_2_T1DUAL"]
    assert c2["geometry"]["status"] == "passed"  # 几何通过
    assert c2["score"]["status"] == "excluded"  # 但层数 26 < 30
    assert "MIN_SLICES" in c2["score"]["reason"]
    assert cases["chaos_21_T1DUAL"]["score"]["status"] == "scored"
    assert cases["amos_0508"]["score"]["status"] == "not_eligible"


def test_valid_count_not_preset_to_50(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path, include_all=False)
    r = _run(s2, v2)
    assert r.returncode == 0, r.stderr[-2000:]
    doc = json.loads((s2 / "valid_calib.json").read_text(encoding="utf-8"))
    vr = doc["version_record"]
    assert vr["n_frozen"] == 50
    assert vr["n_valid"] == len(vr["valid_calib_ids"]) < 50
    # T2SPIR 不在冻结名单（mri_calib.txt 只有 T1DUAL），只能进观察集
    assert set(vr["valid_calib_ids"]) == {"chaos_21_T1DUAL", "amos_0507"}
    assert vr["observation_cases"]["chaos_21_T2SPIR"]["status"] == "observed"
    assert vr["observation_cases"]["chaos_21_T2SPIR"]["mean_dice"] == pytest.approx(0.85)
    assert "不是独立外部验证" in vr["observation_note"]
    # 版本记录三要素
    assert vr["conversion"]["conversion_version"] == "v2_mr_geometry"
    assert vr["teacher"].startswith("TotalSegmentator")
    assert vr["inputs"]["chaos_21_T1DUAL"] == "a" * 64


def test_descriptive_report_sections(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path)
    assert _run(s2, v2).returncode == 0
    md = (s2 / "descriptive.md").read_text(encoding="utf-8")
    assert "AMOS" in md and "CHAOS T1DUAL" in md and "CHAOS T2SPIR" in md
    # 共同四器官跨集对照表
    for cls in ("liver", "kidney_right", "kidney_left", "spleen"):
        assert cls in md
    # 修复前后配对表只在同序列（T1DUAL）上出现
    assert "chaos_21_T1DUAL" in md and "chaos_2_T1DUAL" in md
    # 明确不做的边界
    assert "不构成患者独立外部验证" in md
    assert "不参与" in md and "阈值" in md


def test_geometry_rerun_reports_before_and_after(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path)
    assert _run(s2, v2).returncode == 0
    doc = json.loads((s2 / "valid_calib.json").read_text(encoding="utf-8"))
    g = doc["cases"]["chaos_21_T1DUAL"]["geometry"]
    assert g["residual_after_mm"] == pytest.approx(1e-5)
    # 历史残差保留（来自 quarantine 记录），不改写
    assert g["residual_before_mm"] is None or g["residual_before_mm"] > 0


# ---------------------------------------------------------------------------
# PR15 Copilot 批次 1（C1/C2/C24/C26/C17）：准入 fail-closed
# ---------------------------------------------------------------------------


def _doc(s2: Path) -> dict:
    return json.loads((s2 / "valid_calib.json").read_text(encoding="utf-8"))


def _edit(p: Path, fn) -> None:
    obj = json.loads(p.read_text(encoding="utf-8"))
    fn(obj)
    _write(p, obj)


def test_geometry_missing_excluded_from_score_and_observation(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path)
    _edit(v2 / "convert_report.json", lambda c: c.pop("21"))
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c21 = doc["cases"]["chaos_21_T1DUAL"]
    assert c21["geometry"]["status"] == "missing"
    assert c21["score"]["status"] == "excluded"
    assert "chaos_21_T1DUAL" not in doc["version_record"]["valid_calib_ids"]
    obs = doc["version_record"]["observation_cases"]["chaos_21_T2SPIR"]
    assert obs["status"] == "excluded" and obs["mean_dice"] is None


def test_tampered_version_threshold_rejected(tmp_path: Path) -> None:
    s2, v2 = _fixture(tmp_path)
    # 放宽阈值到 1.0 让 0.5 mm 残差"通过"：必须拒绝整份报告
    _edit(v2 / "version.json", lambda v: v.update(residual_threshold_mm=1.0))
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].update(residual_after_mm=0.5))
    r = _run(s2, v2)
    assert r.returncode != 0
    assert "冻结阈值" in r.stderr
    assert not (s2 / "valid_calib.json").exists()


@pytest.mark.parametrize(
    "patch",
    [
        {"pixel_layer_check": False},
        {"gt_layer_check": False},
        {"gt_covers_all_layers": False},
        {"n_slices_with_gt": 33},
        {"residual_after_mm": 2e-3},
        {"residual_reread_mm": 2e-3},
    ],
)
def test_acceptance_flag_or_residual_failure_excluded(tmp_path: Path, patch: dict) -> None:
    s2, v2 = _fixture(tmp_path)
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].update(patch))
    assert _run(s2, v2).returncode == 0
    c21 = _doc(s2)["cases"]["chaos_21_T1DUAL"]
    assert c21["geometry"]["status"] == "failed", c21["geometry"]
    assert c21["score"]["status"] == "excluded"


@pytest.mark.parametrize("field", ["input_sha256", "gt_sha256"])
def test_fingerprint_mismatch_excluded(tmp_path: Path, field: str) -> None:
    s2, v2 = _fixture(tmp_path)
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T1DUAL"].update({field: "9" * 64}),
    )
    assert _run(s2, v2).returncode == 0
    c21 = _doc(s2)["cases"]["chaos_21_T1DUAL"]
    assert c21["fingerprint"]["status"] == "mismatch"
    assert c21["score"]["status"] == "excluded"


def test_legacy_result_without_gt_sha_checked_against_disk(tmp_path: Path) -> None:
    """存量结果无 gt_sha256：盘上 label 哈希对 convert_report 一致 → 显式 gt_unrecorded 计分；
    盘上缺失/不一致 → mismatch 排除（不静默放行）。"""
    import hashlib

    s2, v2 = _fixture(tmp_path)
    _edit(s2 / "chaos_new_results.json", lambda d: d["results"]["chaos_21_T1DUAL"].pop("gt_sha256"))
    assert _run(s2, v2).returncode == 0
    assert _doc(s2)["cases"]["chaos_21_T1DUAL"]["fingerprint"]["status"] == "mismatch"

    lab = v2 / "chaos_21_T1DUAL_label.nii.gz"
    lab.write_bytes(b"label")
    sha = hashlib.sha256(b"label").hexdigest()
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].update(label_sha256=sha))
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c21 = doc["cases"]["chaos_21_T1DUAL"]
    assert c21["fingerprint"]["status"] == "gt_unrecorded"
    assert c21["score"]["status"] == "scored"
    assert "chaos_21_T1DUAL" in doc["version_record"]["gt_fingerprint_unrecorded"]
