"""N1-7：MR 差分基线 + 影子走查材料单测。

基线文件 eval/mri_consistency_baseline.json 与 CT 一致性基线
（BodyDonor-consistency/eval/consistency_baseline.json）同构：meta / metric /
baseline（数值 + n）/ per_class / below_080_classes / hashes。数值来自 N1-5
AMOS MRI 门禁 30 例教师推理 vs AMOS GT（本机产物，不入仓），测试在本机
产物存在时重算对照（可复现、可比对）；确定性记录（同输入两次跑 diff）内部
自洽，产物在时逐字节复核。影子走查材料（docs/mri-shadow-walkthrough-*.md）
存在且覆盖四个 case。

纯文件级测试：不跑 GPU 推理；本机产物缺失时 skip 数值对照节。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from bodydonor.holdout import case_ids_hash

pytestmark = pytest.mark.local_artifacts

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
BASELINE_PATH = EVAL_DIR / "mri_consistency_baseline.json"

_AMOS_14_CLASSES = {
    "spleen",
    "kidney_right",
    "kidney_left",
    "gallbladder",
    "esophagus",
    "liver",
    "stomach",
    "aorta",
    "inferior_vena_cava",
    "pancreas",
    "adrenal_gland_right",
    "adrenal_gland_left",
    "duodenum",
    "urinary_bladder",
}


def _load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def test_mri_baseline_file_structure() -> None:
    """基线文件存在，与 CT 基线同构（meta/metric/baseline/per_class/below_080/hashes）。"""
    b = _load_baseline()
    for key in ("meta", "metric", "baseline", "per_class", "below_080_classes", "hashes"):
        assert key in b, f"missing section: {key}"
    base = b["baseline"]
    assert base["n_cases"] == 30
    assert base["n_pairs"] > 0
    assert abs(base["mean"] - 0.7615605322898198) < 1e-9
    assert set(b["per_class"]) == _AMOS_14_CLASSES
    for c, v in b["per_class"].items():
        assert set(v) >= {"mean", "cases"}, c
        assert 0.0 <= v["mean"] <= 1.0
    # below_080 与 per_class 一致（所有 <0.80 的类都在名单里，反之亦然）
    expect = sorted(c for c, v in b["per_class"].items() if v["mean"] < 0.80)
    assert b["below_080_classes"] == expect
    # metric 语义与 CT 基线对齐：对称 Dice
    assert b["metric"]["symmetric"] is True


def test_mri_baseline_hash_matches_split_list() -> None:
    """哈希可复现：case_ids_hash 与固化门禁清单重算一致；gate/calib 清单 sha256 对得上。"""
    b = _load_baseline()
    gate_ids = [
        line.split("\t")[0]
        for line in (EVAL_DIR / "mri_gate.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert b["hashes"]["gate_case_ids_hash"] == case_ids_hash(gate_ids)
    assert b["hashes"]["gate_case_ids_hash"].startswith("c53139780e87da33")
    for key, fname in (
        ("mri_gate_txt_sha256", "mri_gate.txt"),
        ("mri_calib_txt_sha256", "mri_calib.txt"),
    ):
        disk = hashlib.sha256((EVAL_DIR / fname).read_bytes()).hexdigest()
        assert b["hashes"][key] == disk, fname


def test_mri_baseline_stats_match_source() -> None:
    """数值可复现：本机 gate_summary.json/gate_results.json 在时重算逐项对照基线。"""
    src_dir = N1_DATA / "mri_gate"
    if not (src_dir / "gate_summary.json").exists():
        pytest.skip("N1-5 gate artifacts not on this machine")
    b = _load_baseline()
    summ = json.loads((src_dir / "gate_summary.json").read_text(encoding="utf-8"))
    assert b["baseline"]["n_cases"] == summ["n"]
    assert abs(b["baseline"]["mean"] - summ["mean_dice"]) < 1e-9
    for c, v in summ["per_class"].items():
        assert abs(b["per_class"][c]["mean"] - v) < 1e-9, c
        assert b["per_class"][c]["cases"] == summ["per_class_cases"][c]
    # 逐 case 重算：per-case 均值的分布统计量（p10/p25/median/min/max）
    results = json.loads((src_dir / "gate_results.json").read_text(encoding="utf-8"))
    means = sorted(d["mean"] for d in results.values())
    n = len(means)

    def pct(p: float) -> float:
        k = (n - 1) * p
        f = int(k)
        return means[f] + (means[min(f + 1, n - 1)] - means[f]) * (k - f)

    assert n == b["baseline"]["n_cases"]
    assert abs(sum(means) / n - b["baseline"]["mean"]) < 1e-9
    for key, val in (
        ("p10", pct(0.10)),
        ("p25", pct(0.25)),
        ("median", pct(0.50)),
        ("min", means[0]),
        ("max", means[-1]),
    ):
        assert abs(b["baseline"][key] - val) < 1e-6, key
    n_pairs = sum(1 for d in results.values() for v in d["per_class"].values() if v is not None)
    assert b["baseline"]["n_pairs"] == n_pairs
    # 源产物 sha256 与基线 hashes 一致（比对凭据）
    for key, fname in (
        ("gate_results_sha256", "gate_results.json"),
        ("gate_summary_sha256", "gate_summary.json"),
    ):
        disk = hashlib.sha256((src_dir / fname).read_bytes()).hexdigest()
        assert b["hashes"][key] == disk, fname


def test_mri_determinism_record() -> None:
    """确定性记录内部自洽；两次跑产物在本机时逐字节复核（同输入 diff 为零或如实记录差异）。"""
    b = _load_baseline()
    det = b["meta"]["determinism"]
    assert det["input"] and det["input_sha256"]
    assert det["claim"] in ("bit-identical", "differs")
    assert det["identical_count"] <= det["n_classes_compared"]
    if det["claim"] == "bit-identical":
        assert det["identical_count"] == det["n_classes_compared"]
        assert det["diff_classes"] == []
    det_dir = N1_DATA / "mri_gate/determinism"
    if not (det_dir / "determinism_summary.json").exists():
        pytest.skip("determinism run artifacts not on this machine")
    s = json.loads((det_dir / "determinism_summary.json").read_text(encoding="utf-8"))
    assert s["claim"] == det["claim"]
    assert s["identical_count"] == det["identical_count"]
    h1, h2 = s["class_sha256_run1"], s["class_sha256_run2"]
    for fname, h in h1.items():
        disk = hashlib.sha256((det_dir / "run1" / fname).read_bytes()).hexdigest()
        assert disk == h, fname
        if det["claim"] == "bit-identical":
            assert h2[fname] == h, fname


def test_mri_walkthrough_materials_exist() -> None:
    """影子走查材料三件齐：剧本（4 case）/ 检查清单 / 录屏方案；case 路径本机存在。"""
    for fname in (
        "mri-shadow-walkthrough-script.md",
        "mri-shadow-walkthrough-checklist.md",
        "mri-shadow-walkthrough-recording.md",
    ):
        assert (DOCS_DIR / fname).exists(), fname
    script = (DOCS_DIR / "mri-shadow-walkthrough-script.md").read_text(encoding="utf-8")
    for case in ("amos_0575", "amos_0553", "amos_0507", "chaos_10_T1DUAL"):
        assert case in script, case
    assert "待用户定" in script  # 医生人选与时间待用户提供，不阻塞
    # case 文件在本机时核实存在（剧本里引用的路径）
    import re

    for m in re.finditer(r"`(/home/\S+\.(?:nii\.gz|gz))`", script):
        assert Path(m.group(1)).exists(), m.group(1)
