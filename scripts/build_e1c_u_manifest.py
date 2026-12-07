#!/usr/bin/env python3
"""e1c U 臂全 1 weight manifest 构建（显式操作，不查询"最新 passed 模型"）。

- 输入：冻结 W manifest v2（eval/e1b_weight_manifest_v2.json，文件内 manifest_sha256
  固定校验）；S0 ID 与 checkpoint sha256 固定为常量，与 v2 不符即失败。
- 输出：eval/e1c_u_weight_manifest.json——同 S0、同 train/calib/gate 划分哈希、同
  case 集合与类集合，全部权重 1.0，arm_id="u"，manifest_sha256 自带。
- 用法：.venv/bin/python scripts/build_e1c_u_manifest.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor.e1b_trainer import load_manifest_checked  # noqa: E402

W_MANIFEST = PROJECT_ROOT / "eval" / "e1b_weight_manifest_v2.json"
U_MANIFEST = PROJECT_ROOT / "eval" / "e1c_u_weight_manifest.json"
W_MANIFEST_SHA256 = "98ff4d5c46a5a38b549593039cac8adbbfec6ae7760342319c03a00ab19f0f4f"
S0_ID = "student-nnunet-v2-distill-20261109T062920Z"
S0_CHECKPOINT_SHA256 = "36e8e53b365033d5f59e79373cd18382f52ce1ecc62ed740b59d0f7d35766f41"


def _sha(doc: object) -> str:
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build(w: dict) -> dict:
    if w["manifest_sha256"] != W_MANIFEST_SHA256:
        raise SystemExit(f"W manifest_sha256 不符：{w['manifest_sha256']}")
    if w["s0_checkpoint_sha256"] != S0_CHECKPOINT_SHA256:
        raise SystemExit(f"S0 checkpoint sha256 不符：{w['s0_checkpoint_sha256']}")
    u = {k: v for k, v in w.items() if k not in ("manifest_sha256", "provenance_label15")}
    u["weights"] = {cid: {cls: 1.0 for cls in row} for cid, row in w["weights"].items()}
    u["s0_id"] = S0_ID
    u["arm"] = "u"
    u["derived_from"] = {
        "path": "eval/e1b_weight_manifest_v2.json",
        "manifest_sha256": W_MANIFEST_SHA256,
        "note": "U 臂 = 同 S0/同划分/同 case×类集合，权重全 1.0（未加权对照，D3）",
    }
    u["cache_isolation"] = {
        "arm_id": "u",
        "weights_sha256": _sha(u["weights"])[:16],
        "note": "e1c U 臂全 1 manifest；W 臂消费 v2（v2 的名义 arm_id 历史上记为 'u'）",
    }
    u["manifest_sha256"] = _sha(u)
    return u


def main() -> int:
    w = load_manifest_checked(W_MANIFEST)
    u = build(w)
    U_MANIFEST.write_text(json.dumps(u, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[e1c-u-manifest] -> {U_MANIFEST}")
    print(f"[e1c-u-manifest] manifest_sha256={u['manifest_sha256']}")
    print(f"[e1c-u-manifest] file_sha256={hashlib.sha256(U_MANIFEST.read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
