"""N1-1/N1-2：total_mr 权重登记 + 50 类 ontology 落地 + 注册表就绪。

类表口径：以 TS 2.10.0 包内 class_map['total_mr']（50 类 = 850 organ 29 + 851 muscle 21）
为准；Ultralytics 28 类子集不使用。vertebrae 在 MR 是单一合并类。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from bodydonor.config import Settings, TeacherConfig
from bodydonor.license_registry import (
    TEACHER_REGISTRY,
    LicenseRegistry,
    class_map_present,
    validate_entry,
    weights_present,
)
from bodydonor.ontology import load_total_mr_classes
from bodydonor.segmentation import DEFAULT_TS_VENV

CKPT_ROOT = Path.home() / ".totalsegmentator" / "nnunet" / "results"
TRAINER = "nnUNetTrainer_2000epochs_NoMirroring__nnUNetPlans__3d_fullres"
EXPECTED = {
    "Dataset850_TotalSegMRI_part1_organs_1088subj": (
        250_949_869,
        "8577a4c22b5cc43e9ccc5fa6203451ee4b22f54000bf16cfc1c5625439861129",
    ),
    "Dataset851_TotalSegMRI_part2_muscles_1088subj": (
        249_849_517,
        "87d29b95c7e0db6cc402d773e58c24386ab1c40bc6d4923cd8144795bfebb2a0",
    ),
}


def _entry() -> dict:
    return next(e for e in TEACHER_REGISTRY if e["task"] == "total_mr")


def _settings() -> Settings:
    return Settings(teacher=TeacherConfig(allowed_tasks=["total", "total_mr"]))


# --- N1-1 ---


def test_total_mr_weight_integrity_verified_both_components() -> None:
    wi = _entry()["weight_integrity"]
    assert wi["status"] == "verified"
    comps = {c["dataset"]: c for c in wi["components"]}
    assert set(comps) == set(EXPECTED)
    for ds, (size, sha) in EXPECTED.items():
        c = comps[ds]
        assert (c["size_bytes"], c["sha256"]) == (size, sha)
        assert c["checkpoint_path"].endswith(f"{ds}/{TRAINER}/fold_0/checkpoint_final.pth")
    assert weights_present(_entry())


@pytest.mark.local_artifacts
def test_total_mr_registered_hashes_match_disk() -> None:
    for c in _entry()["weight_integrity"]["components"]:
        p = Path(c["checkpoint_path"]).expanduser()
        assert p.stat().st_size == c["size_bytes"]
        h = hashlib.sha256()
        with p.open("rb") as f:
            while chunk := f.read(1 << 24):
                h.update(chunk)
        assert h.hexdigest() == c["sha256"]


def test_total_mr_ontology_50_classes_29_organ_21_muscle() -> None:
    cls = load_total_mr_classes()
    assert len(cls) == 50
    assert [c["ts_index"] for c in cls] == list(range(1, 51))
    assert sum(c["part"] == "organs" for c in cls) == 29
    assert sum(c["part"] == "muscles" for c in cls) == 21
    names = [c["totalseg_class"] for c in cls]
    assert len(set(names)) == 50
    assert "vertebrae" in names  # MR 单一合并类
    assert not any(n.startswith("vertebrae_") for n in names)


@pytest.mark.local_artifacts
def test_total_mr_ontology_equals_ts_package_both_directions() -> None:
    """双向断言：ontology 集合 == TS 2.10.0 包 class_map['total_mr']（含 index→name 与分部）。"""
    code = (
        "import json;from totalsegmentator.map_to_binary import class_map as c,"
        "class_map_parts_mr as p;print(json.dumps({'cm':{str(k):v for k,v in "
        "c['total_mr'].items()},'org':sorted(p['class_map_part_organs'].values()),"
        "'mus':sorted(p['class_map_part_muscles'].values())}))"
    )
    exe = DEFAULT_TS_VENV / "bin" / "python"
    if not exe.exists():
        pytest.skip("TS venv 不存在")
    out = subprocess.run([str(exe), "-c", code], capture_output=True, text=True, check=True)
    pkg = json.loads(out.stdout)
    onto = load_total_mr_classes()
    assert {str(c["ts_index"]): c["totalseg_class"] for c in onto} == pkg["cm"]
    assert sorted(c["totalseg_class"] for c in onto if c["part"] == "organs") == pkg["org"]
    assert sorted(c["totalseg_class"] for c in onto if c["part"] == "muscles") == pkg["mus"]
    assert set(pkg["cm"].values()) - {c["totalseg_class"] for c in onto} == set()
    assert {c["totalseg_class"] for c in onto} - set(pkg["cm"].values()) == set()


def test_total_mr_class_map_ref_states_governance() -> None:
    ref = _entry()["class_map_ref"]
    assert "class_map['total_mr']" in ref and "2.10.0" in ref
    assert "28" in ref and "Ultralytics" in ref and "不使用" in ref
    assert class_map_present(_entry())


# --- N1-2 ---


def test_total_mr_checkpoint_id_pinned() -> None:
    cid = _entry()["checkpoint_id"]
    assert "unpinned" not in cid and "未下载" not in cid
    assert "2.10.0" in cid and "Dataset850" in cid and "Dataset851" in cid
    validate_entry(_entry())


def test_check_task_total_mr_mr_allowed_ct_refused() -> None:
    reg = LicenseRegistry(_settings())
    ok, msg = reg.check_task("total_mr", modality="MR")
    assert ok and msg == "allowed", msg
    ok, msg = reg.check_task("total_mr", modality="CT")
    assert not ok
    assert msg == (
        "task 'total_mr' modality 'CT' not supported by registry "
        "(registered modalities: ['MR'])"
    )


def test_other_mr_tasks_still_refused() -> None:
    for t in ("body_mr", "vertebrae_mr", "liver_segments_mr", "liver_lesions_mr"):
        ok, msg = LicenseRegistry(_settings()).check_task(t, modality="MR")
        assert not ok and "缺权重" in msg, (t, msg)
