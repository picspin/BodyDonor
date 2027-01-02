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


def _entry(r: float, img: str, n: int = 34) -> dict:
    """完整验收通过的 convert_report 条目（image 指纹 = 结果 input_sha256）。

    n 须与结果记录 n_slices 一致（Fix3 N1：记录层数与 convert_report 核对）。"""
    return {
        "n_slices": n,
        "n_slices_with_gt": n,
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
        "21": {"T1DUAL": _entry(1e-5, "a"), "T2SPIR": _entry(2e-5, "c", 31)},
        "2": {"T1DUAL": _entry(3e-5, "b", 26)},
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
    """[45] 存量结果无 gt_sha256：一律排除（与 mismatch 同级），不再有 gt_unrecorded 准入路径。"""
    import hashlib

    s2, v2 = _fixture(tmp_path)
    _edit(s2 / "chaos_new_results.json", lambda d: d["results"]["chaos_21_T1DUAL"].pop("gt_sha256"))
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c21 = doc["cases"]["chaos_21_T1DUAL"]
    assert c21["fingerprint"]["status"] == "mismatch"
    assert c21["score"]["status"] == "excluded"
    assert "chaos_21_T1DUAL" not in doc["version_record"]["valid_calib_ids"]

    # 盘上 label 与 convert_report 一致也不能救回：无 gt_sha256 即排除
    lab = v2 / "chaos_21_T1DUAL_label.nii.gz"
    lab.write_bytes(b"label")
    sha = hashlib.sha256(b"label").hexdigest()
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].update(label_sha256=sha))
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c21 = doc["cases"]["chaos_21_T1DUAL"]
    assert c21["fingerprint"]["status"] == "mismatch"
    assert c21["score"]["status"] == "excluded"
    # gt_unrecorded 准入路径整体退役：无该状态、版本记录不再有该字段（或恒为空）
    all_fp = {v["fingerprint"]["status"] for v in doc["cases"].values()}
    all_fp |= {v.get("fingerprint") for v in doc["version_record"]["observation_cases"].values()}
    assert "gt_unrecorded" not in all_fp
    assert not doc["version_record"].get("gt_fingerprint_unrecorded")


def test_observation_without_gt_sha_excluded(tmp_path: Path) -> None:
    """[45] 观察集同样：无 gt_sha256 的记录不进 observed。"""
    s2, v2 = _fixture(tmp_path)
    _edit(s2 / "chaos_new_results.json", lambda d: d["results"]["chaos_21_T2SPIR"].pop("gt_sha256"))
    assert _run(s2, v2).returncode == 0
    obs = _doc(s2)["version_record"]["observation_cases"]["chaos_21_T2SPIR"]
    assert obs["status"] == "excluded"
    assert obs["mean_dice"] is None


# ---------------------------------------------------------------------------
# PR15 Copilot Fix2 批次 1（[46]）：有效分数与可核验层数齐备才 scored/observed
# ---------------------------------------------------------------------------


def test_amos_record_without_n_slices_not_scored(tmp_path: Path) -> None:
    """[46] AMOS 记录缺 n_slices（{} 或仅 mean）不得标 scored 进 valid 清单。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "amos_calib_results.json",
        lambda d: d["results"].update(
            {"amos_0514": {"mean": 0.9, "per_class": {"liver": 0.9}, "input_sha256": "d" * 64}}
        ),
    )
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    c = doc["cases"]["amos_0514"]
    assert c["score"]["status"] != "scored"
    assert c["score"]["reason"]
    assert "amos_0514" not in doc["version_record"]["valid_calib_ids"]


def test_headline_valid_count_equals_stats_n(tmp_path: Path) -> None:
    """[46] 头条有效数与统计 n 必须一致：每个 scored 例都有可计入统计的 mean。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "amos_calib_results.json",
        lambda d: d["results"].update({"amos_0514": {"mean": 0.9}}),
    )
    assert _run(s2, v2).returncode == 0
    doc = _doc(s2)
    valid_ids = doc["version_record"]["valid_calib_ids"]
    n_with_mean = sum(1 for c in valid_ids if doc["cases"][c]["mean_dice"] is not None)
    assert n_with_mean == len(valid_ids)


def test_observation_without_n_slices_not_observed(tmp_path: Path) -> None:
    """[46] 观察集缺 n_slices：不进 observed，显式排除。"""
    s2, v2 = _fixture(tmp_path, include_all=False)
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T2SPIR"].pop("n_slices"),
    )
    assert _run(s2, v2).returncode == 0
    obs = _doc(s2)["version_record"]["observation_cases"]["chaos_21_T2SPIR"]
    assert obs["status"] == "excluded"
    assert obs["mean_dice"] is None


# ---------------------------------------------------------------------------
# PR15 Copilot Fix2 批次 1（[47]）：修复前后对照复用资格判定
# ---------------------------------------------------------------------------


def test_before_after_pairs_require_new_eligibility(tmp_path: Path) -> None:
    """[47] 几何失败/指纹不匹配的新结果不进差值均值；合格短序列仍保留。"""

    def pairs_in_table(text: str) -> set[str]:
        ids = set()
        in_sec = False
        for ln in text.splitlines():
            if ln.startswith("## 3."):
                in_sec = True
                continue
            if ln.startswith("## "):
                in_sec = False
            if not in_sec:
                continue
            if "不合格未进差值" in ln:  # 第二张表（不合格清单）不算进差值
                break
            if ln.startswith("| chaos_"):
                ids.add(ln.split("|")[1].strip())
        return ids

    # 基线：合格例（21 长序列、2 短序列）都在 §3 表
    s2, v2 = _fixture(tmp_path, include_all=False)
    assert _run(s2, v2).returncode == 0
    assert pairs_in_table((s2 / "descriptive.md").read_text(encoding="utf-8")) == {
        "chaos_21_T1DUAL",
        "chaos_2_T1DUAL",
    }
    # 指纹不匹配的新结果不进差值
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T1DUAL"].update({"gt_sha256": "9" * 64}),
    )
    assert _run(s2, v2).returncode == 0
    assert pairs_in_table((s2 / "descriptive.md").read_text(encoding="utf-8")) == {"chaos_2_T1DUAL"}
    # 几何失败的新结果同样不进差值（短序列合格例仍保留）
    _edit(
        s2 / "chaos_new_results.json",
        lambda d: d["results"]["chaos_21_T1DUAL"].update({"gt_sha256": "f" * 64}),
    )
    _edit(v2 / "convert_report.json", lambda c: c["21"]["T1DUAL"].update(pixel_layer_check=False))
    assert _run(s2, v2).returncode == 0
    assert pairs_in_table((s2 / "descriptive.md").read_text(encoding="utf-8")) == {"chaos_2_T1DUAL"}
