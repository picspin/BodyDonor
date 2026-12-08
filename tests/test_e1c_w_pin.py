"""e1c-freeze task2（用户决定 3）：W 臂运行身份 = 非全 1 + manifest_sha256 冻结 pin。"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

W = ROOT / "eval/e1b_weight_manifest_v2.json"
U = ROOT / "eval/e1c_u_weight_manifest.json"


def _rehash(doc: dict) -> dict:
    """篡改后重算 manifest_sha256（自校验能过，只有冻结 pin 能拦）。"""
    body = {k: v for k, v in doc.items() if k != "manifest_sha256"}
    doc["manifest_sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return doc


def test_pin_constant_matches_frozen_config() -> None:
    from bodydonor.e1b_trainer import E1C_W_MANIFEST_SHA256

    cfg = yaml.safe_load((ROOT / "config/e1c_frozen_config.yaml").read_text(encoding="utf-8"))
    assert cfg["arms"]["w"]["manifest_sha256"] == E1C_W_MANIFEST_SHA256


def test_w_accepts_v2_original() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    check_arm_manifest(load_manifest_checked(W), "w")


def test_w_rejects_u_all_ones() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    with pytest.raises(RuntimeError, match="全 1"):
        check_arm_manifest(load_manifest_checked(U), "w")


def test_w_rejects_tampered_but_self_consistent(tmp_path: Path) -> None:
    """改一个权重并重算自哈希：load_manifest_checked 能过，pin 必须拒绝。"""
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    doc = json.loads(W.read_text(encoding="utf-8"))
    cid = sorted(doc["weights"])[0]
    cls = sorted(k for k, v in doc["weights"][cid].items() if v != "unknown")[0]
    doc["weights"][cid][cls] = 0.123
    p = tmp_path / "tampered.json"
    p.write_text(json.dumps(_rehash(doc), ensure_ascii=False), encoding="utf-8")
    m = load_manifest_checked(p)  # 自校验过
    with pytest.raises(RuntimeError, match="pin"):
        check_arm_manifest(m, "w")


def test_w_rejects_forged_sha_field() -> None:
    """只改权重不改 manifest_sha256 字段（绕开 load_manifest_checked 直喂文档）也拒绝。"""
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    doc = copy.deepcopy(load_manifest_checked(W))
    cid = sorted(doc["weights"])[0]
    cls = sorted(k for k, v in doc["weights"][cid].items() if v != "unknown")[0]
    doc["weights"][cid][cls] = 0.5 if doc["weights"][cid][cls] != 0.5 else 0.25
    with pytest.raises(RuntimeError, match="pin"):
        check_arm_manifest(doc, "w")


def test_w_does_not_depend_on_arm_id() -> None:
    """v2 名义 arm_id='u'：W 校验不看该字段（产物身份 ≠ 运行身份）。"""
    from bodydonor.e1b_trainer import load_manifest_checked

    assert load_manifest_checked(W)["cache_isolation"]["arm_id"] == "u"


def test_u_still_accepts_all_ones() -> None:
    from bodydonor.e1b_trainer import check_arm_manifest, load_manifest_checked

    check_arm_manifest(load_manifest_checked(U, expect_arm_id="u"), "u")
