"""N1-5：MRI 门禁/calib 集（AMOS + CHAOS）单测。

三集分离（核心门禁 / 泛化层 / calib）与 CT gate 不混算；划分可复现（固定
seed + case_ids_hash）；check_leak 复用；teacher_only_classes 不进 mean Dice。
纯文件级测试：读 eval/mri_gate.txt + mri_calib.txt 固化清单 + 本机
~/data/BodyDonor/downloads/n1 产物（无则 skip），不跑 GPU 推理。

计划（草稿 §7 任务 5）：
1. gate 30 例（20 Va + 10 Tr，seed=20261126）+ calib 50（30 Tr + CHAOS 20）→ 两文件存在
2. 三集分离：gate/calib/CT-gate 两两交集为空（check_leak 复用）
3. case_ids_hash 可复现：与清单重算一致
4. CHAOS 转换产物：40 series NIfTI + label 值域 {63,126,189,252} → 4 类全在
5. teacher_only_classes 名单：肌肉类 + brain + prostate，不与 AMOS 14 类交集重叠
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bodydonor.holdout import case_ids_hash, check_leak

pytestmark = pytest.mark.local_artifacts

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"

_AMOS_14_CLASSES = {
    "spleen", "kidney_right", "kidney_left", "gallbladder", "esophagus",
    "liver", "stomach", "aorta", "inferior_vena_cava", "pancreas",
    "adrenal_gland_right", "adrenal_gland_left", "duodenum", "urinary_bladder",
}


def _load_split(path: Path) -> tuple[list[str], dict[str, str]]:
    """读 case_id\tsource 清单；跳过 # 注释行。"""
    ids: list[str] = []
    src: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        parts = raw.split("\t")
        ids.append(parts[0])
        src[parts[0]] = parts[1] if len(parts) > 1 else ""
    return ids, src


def test_mri_gate_calib_files_frozen() -> None:
    """固化清单存在、规模正确、来源标注正确。"""
    gate_ids, gate_src = _load_split(EVAL_DIR / "mri_gate.txt")
    calib_ids, calib_src = _load_split(EVAL_DIR / "mri_calib.txt")
    assert len(gate_ids) == 30 and len(set(gate_ids)) == 30
    assert len(calib_ids) == 50 and len(set(calib_ids)) == 50
    assert set(gate_src.values()) == {"amos_mri"}
    assert set(calib_src.values()) == {"amos_mri", "chaos_mri"}
    va = [i for i in gate_ids if i.startswith("amos_05")]
    assert len(va) == 30  # AMOS MRI 05xx id 段
    assert sum(1 for i in calib_ids if i.startswith("chaos_")) == 20


def test_mri_three_set_disjoint() -> None:
    """三集分离：gate/calib/CT-gate 两两不相交（check_leak 复用 + 交叉验证）。"""
    gate, _ = _load_split(EVAL_DIR / "mri_gate.txt")
    calib, _ = _load_split(EVAL_DIR / "mri_calib.txt")
    ct_gate = [
        line.split("\t")[0]
        for line in (EVAL_DIR / "holdout.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert check_leak(gate, calib) == []  # 非空即 raise LeakError
    assert check_leak(calib, gate) == []
    assert not set(gate) & set(ct_gate)
    assert not set(calib) & set(ct_gate)


def test_mri_gate_hash_reproducible() -> None:
    """case_ids_hash 与固化清单重算一致；哈希与 CT gate 不同（不混算凭据）。"""
    gate, _ = _load_split(EVAL_DIR / "mri_gate.txt")
    calib, _ = _load_split(EVAL_DIR / "mri_calib.txt")
    ct_gate, _ = _load_split(EVAL_DIR / "holdout.txt")
    gate_h, calib_h = case_ids_hash(gate), case_ids_hash(calib)
    manifest = json.loads(
        (N1_DATA / "mri_gate/mri_split_manifest.json").read_text(encoding="utf-8")
    )
    assert gate_h == manifest["gate"]["case_ids_hash"]
    assert calib_h == manifest["calib"]["case_ids_hash"]
    assert gate_h != case_ids_hash(ct_gate)
    # 增删即变（集合身份凭据）
    assert case_ids_hash(gate[:-1]) != gate_h


def test_chaos_nifti_conversion() -> None:
    """CHAOS 40 series NIfTI 转换产物：image + label 成对；label 值域 4 类全在。"""
    conv = N1_DATA / "chaos_nii"
    if not conv.exists():
        pytest.skip("CHAOS NIfTI conversion output not on this machine")
    report = json.loads((conv / "convert_report.json").read_text(encoding="utf-8"))
    assert len(report) == 20  # 20 cases
    n_series = sum(len(rep) for rep in report.values())
    assert n_series == 40  # T1DUAL + T2SPIR each
    for cid, rep in report.items():
        for seq in rep:
            assert (conv / f"chaos_{cid}_{seq}_image.nii.gz").exists()
            assert (conv / f"chaos_{cid}_{seq}_label.nii.gz").exists()
    label_values = {
        v for rep in report.values() for v2 in rep.values() for v in v2["labels"]
    }
    assert label_values == {63, 126, 189, 252}  # liver/r.kidney/l.kidney/spleen


def test_teacher_only_classes_not_in_mean_dice() -> None:
    """teacher_only 名单 = total_mr 输出但 AMOS 15 类 GT 无对应；与 14 类交集为空。"""
    from bodydonor.ontology import load_total_mr_classes

    manifest = json.loads(
        (N1_DATA / "mri_gate/mri_split_manifest.json").read_text(encoding="utf-8")
    ) if (N1_DATA / "mri_gate/mri_split_manifest.json").exists() else None
    if manifest is None:
        pytest.skip("mri_split_manifest.json not on this machine")
    teacher_only = set(manifest["teacher_only_classes"])
    total_mr = {c["totalseg_class"] for c in load_total_mr_classes()}
    assert teacher_only <= total_mr  # 名单是 total_mr 50 类子集
    assert not teacher_only & _AMOS_14_CLASSES  # 与 AMOS GT 交集为空
    # 类清单口径：肌肉类 + brain + prostate
    assert "prostate" in teacher_only and "brain" in teacher_only
    assert "gluteus_maximus_left" in teacher_only and "iliopsoas_left" in teacher_only


def test_unverified_classes_covers_all_no_gt_classes() -> None:
    """unverified_classes = 36 类完整名单（teacher_only 22 + 另 14 类）。

    teacher_only=22 只是子集；另 14 类（colon/heart/vertebrae 等）在 AMOS 门禁
    30 例上有非空预测体素但 GT 无对应类，同样不进 mean Dice——此前未列名单，
    F5 补入（N1 纠正轮任务 4b）。
    """
    manifest = json.loads(
        (N1_DATA / "mri_gate/mri_split_manifest.json").read_text(encoding="utf-8")
    ) if (N1_DATA / "mri_gate/mri_split_manifest.json").exists() else None
    if manifest is None:
        pytest.skip("mri_split_manifest.json not on this machine")
    from bodydonor.ontology import load_total_mr_classes

    unverified = set(manifest["unverified_classes"])
    total_mr = {c["totalseg_class"] for c in load_total_mr_classes()}
    assert len(unverified) == 36  # 50 输出类 − 14 类 AMOS GT
    assert unverified <= total_mr
    assert not unverified & _AMOS_14_CLASSES  # 与 AMOS GT 交集为空
    assert set(manifest["teacher_only_classes"]) < unverified  # 22 是真子集
    # 另 14 类确在名单（此前缺失的口径）
    assert {"colon", "heart", "vertebrae", "sacrum", "spinal_cord",
            "small_bowel", "lung_left", "lung_right",
            "intervertebral_discs"} <= unverified
