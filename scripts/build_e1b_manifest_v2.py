#!/usr/bin/env python3
"""e1b manifest v2 构建（0.2 第 15 类语义修正后）：manifest_version 递增。

- v1（e1a）的 prostate reliability 0.5731/n=25 含 6 例 uterus GT 错误计入，
  作废另存（v1 文件与 manifest_sha256 均保留，不覆盖）。
- v2：prostate reliability = 语义修正后数值（0.7405/n=18，仅教师检出+质心在
  膀胱下方的明确 prostate GT）；其余 14 类不变。
- 同一 arm_id（"u"）与冻结输入；rule_config 增加 label15_judgment 记录。
- 用法：.venv/bin/python scripts/build_e1b_manifest_v2.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor import e1a_weighting as e1a  # noqa: E402
from bodydonor.label15_semantics import REAL_V2_PROSTATE  # noqa: E402

MANIFEST_V1 = PROJECT_ROOT / "eval" / "e1a_weight_manifest.json"
MANIFEST_V2 = PROJECT_ROOT / "eval" / "e1b_weight_manifest_v2.json"


def main() -> int:
    v1 = json.loads(MANIFEST_V1.read_text(encoding="utf-8"))

    # v2 = v1 基础上替换 reliability_score['prostate'] + 权重重算
    reliability = dict(v1["reliability_score"])
    reliability["prostate"] = dict(REAL_V2_PROSTATE)

    rule_config = dict(v1["rule_config"])
    rule_config["label15_judgment"] = (
        "amos_label15=prostate(男)/uterus(女)：18 例 prostate（教师检出+质心在"
        "膀胱下方）、6 例 uterus（不纳入）、amos_0104 无 label 15（不纳入）"
    )
    rule_config["manifest_version"] = 2

    # agreement（冻结 S0 vs 教师逐样本逐类 raw dice）从 raw_agreement sidecar 读回
    raw_doc = json.loads(
        (PROJECT_ROOT / "eval" / "e1a_raw_agreement.json").read_text(encoding="utf-8")
    )
    agreement = raw_doc["raw_dice"]

    pool_ids = sorted(v1["weights"].keys())
    floor = float(v1["weight_floor"])

    weights: dict[str, dict[str, float | str]] = {}
    for cid in pool_ids:
        per_class = agreement[cid]
        weights[cid] = {
            cls: e1a.weight_for(reliability[cls]["reliability_score"],
                                per_class[cls], floor=floor)
            for cls in sorted(reliability)
        }

    manifest: dict = dict(v1)
    manifest["manifest_version"] = 2
    manifest["reliability_score"] = reliability
    manifest["rule_config"] = rule_config
    manifest["rule_config_hash"] = e1a.rule_config_hash(rule_config)
    manifest["weights"] = weights
    manifest["provenance_label15"] = {
        "v1_prostate": {"reliability_score": 0.5731417900505891, "n": 25,
                        "note": "含 6 例 uterus GT 错误计入，作废另存（0.2）"},
        "v2_prostate": {"reliability_score": REAL_V2_PROSTATE["reliability_score"],
                        "n": REAL_V2_PROSTATE["n"]},
        "evidence": (
            "eval/evaluate_holdout.py L56（AMOS 15=prostate/uterus）+ 本机 calib "
            "25 例质心探测（双峰、无边界例，2026-12-06 亲跑）"
        ),
    }
    manifest["cache_isolation"] = dict(v1["cache_isolation"])

    # per-arm 权重哈希重算
    weights_canonical = json.dumps(weights, sort_keys=True, ensure_ascii=False)
    import hashlib

    manifest["cache_isolation"]["weights_sha256"] = hashlib.sha256(
        weights_canonical.encode("utf-8")
    ).hexdigest()[:16]

    doc_for_hash = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    canonical = json.dumps(doc_for_hash, sort_keys=True, ensure_ascii=False)
    manifest["manifest_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    MANIFEST_V2.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    n_floor = sum(
        1 for cw in weights.values() for w in cw.values() if w == floor
    )
    print(f"[e1b-manifest-v2] manifest -> {MANIFEST_V2}")
    print(f"[e1b-manifest-v2] manifest_sha256={manifest['manifest_sha256']}")
    print(f"[e1b-manifest-v2] 零权重保护下限位置 {n_floor}")
    print(f"[e1b-manifest-v2] prostate: v1 0.5731/n=25 -> v2 "
          f"{REAL_V2_PROSTATE['reliability_score']:.4f}/n={REAL_V2_PROSTATE['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
