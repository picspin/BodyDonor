"""e1c-freeze task1：冻结配置定稿——字段齐全、入仓文件哈希一致、W/U 同口径。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "config/e1c_frozen_config.yaml"


def _cfg() -> dict:
    return yaml.safe_load(CFG.read_text(encoding="utf-8"))


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_status_frozen_and_user_decisions_recorded() -> None:
    c = _cfg()
    assert c["status"] == "frozen"
    assert set(c["user_decisions"]) == {
        "d1_initialization",
        "d2_reproducibility",
        "d3_w_manifest_identity",
        "d4_exp_isolation",
        "d5_w_old_training_log",
    }
    assert "不承诺逐位复现" in c["user_decisions"]["d2_reproducibility"]
    assert "逐位复现" in c["reproducibility"]["not_promised"]
    assert c["initialization"] == {"mode": "random_same_seed", "seed": 12345}


def test_in_repo_file_hashes_match() -> None:
    c = _cfg()
    for arm in ("w", "u"):
        a = c["arms"][arm]
        assert _sha(ROOT / a["manifest"]) == a["file_sha256"], arm
    for k in ("calib", "gate"):
        assert _sha(ROOT / c["splits"][k]["file"]) == c["splits"][k]["file_sha256"], k
    ev = c["label15_evidence"]
    assert _sha(ROOT / ev["file"]) == ev["file_sha256"]
    assert _sha(ROOT / ev["builder"]) == ev["builder_sha256"]


def test_manifest_sha256_pins_match_loaded_manifests() -> None:
    from bodydonor.e1b_trainer import load_manifest_checked

    c = _cfg()
    for arm in ("w", "u"):
        a = c["arms"][arm]
        m = load_manifest_checked(ROOT / a["manifest"], expect_file_sha256=a["file_sha256"])
        assert m["manifest_sha256"] == a["manifest_sha256"], arm


def test_arms_isolated_and_model_versions_experimental() -> None:
    c = _cfg()
    w, u = c["arms"]["w"], c["arms"]["u"]
    assert w["output_dir"] != u["output_dir"]
    assert w["output_dir"] != w["legacy_output_dir"] and u["output_dir"] != u["legacy_output_dir"]
    assert w["trainer"] != u["trainer"]
    assert w["manifest_sha256"] != u["manifest_sha256"]
    prefix = c["evaluation_isolation"]["model_version_prefix"]
    assert w["model_version_id"].startswith(prefix) and u["model_version_id"].startswith(prefix)
    # 两臂同种子 + 同预算：launch 两条命令同 seed，唯一 budget/init 段两臂共用
    seeds = {line.split("--seed ")[1].split()[0] for line in c["launch"]}
    assert seeds == {str(c["initialization"]["seed"])}
    assert c["budget"]["epochs"] == 1000 and c["budget"]["iterations_per_epoch"] == 250


@pytest.mark.local_artifacts
def test_local_artifact_hashes_match() -> None:
    c = _cfg()
    s0 = Path(c["s0"]["checkpoint"]).expanduser()
    assert _sha(s0) == c["s0"]["checkpoint_sha256"]
    pre = Path.home() / "data/BodyDonor/nnUNet_preprocessed/Dataset501_BodyDonorDistill"
    assert _sha(pre / "splits_final.json") == c["splits"]["train"]["splits_final_sha256"]
    assert _sha(pre / "nnUNetPlans.json") == c["preprocessing"]["plans_sha256"]
