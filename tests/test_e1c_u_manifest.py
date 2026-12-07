"""e1c 前置任务 2：U 臂全 1 manifest（入仓冻结文件 + 构建可复现）。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

U = ROOT / "eval/e1c_u_weight_manifest.json"
W = ROOT / "eval/e1b_weight_manifest_v2.json"


def _builder():
    path = ROOT / "scripts/build_e1c_u_manifest.py"
    spec = importlib.util.spec_from_file_location("build_e1c_u", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_u_manifest_passes_checked_load_arm_u() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    u = load_manifest_checked(U, expect_arm_id="u")
    check_arm_manifest(u, "u")


def test_u_all_ones_same_cases_classes_split_s0_as_w() -> None:
    from bodydonor.e1b_trainer import load_manifest_checked

    u, w = load_manifest_checked(U), load_manifest_checked(W)
    assert set(u["weights"]) == set(w["weights"]) and len(u["weights"]) == 35
    for cid, row in u["weights"].items():
        assert set(row) == set(w["weights"][cid]) and len(row) == 15
        assert all(v == 1.0 for v in row.values())
    for k in ("s0_checkpoint", "s0_checkpoint_sha256", "train_case_ids_hash",
              "calib_case_ids_hash", "gate_case_ids_hash", "manifest_version"):
        assert u[k] == w[k], k
    assert u["manifest_sha256"] != w["manifest_sha256"]


def test_w_v2_unaffected() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    w = load_manifest_checked(W)
    assert w["manifest_sha256"] == _builder().W_MANIFEST_SHA256
    check_arm_manifest(w, "w")


def test_u_manifest_rejected_by_w_arm() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    with pytest.raises(RuntimeError):
        check_arm_manifest(load_manifest_checked(U), "w")


def test_build_reproduces_committed_file() -> None:
    from bodydonor.e1b_trainer import load_manifest_checked

    rebuilt = _builder().build(load_manifest_checked(W))
    assert rebuilt == json.loads(U.read_text(encoding="utf-8"))


def test_build_rejects_tampered_s0() -> None:
    from bodydonor.e1b_trainer import load_manifest_checked

    w = load_manifest_checked(W)
    w["s0_checkpoint_sha256"] = "0" * 64
    with pytest.raises(SystemExit):
        _builder().build(w)
