#!/usr/bin/env python3
"""e1c-freeze task4（用户决定 5）：旧 W/U 输出目录只读盘点 → eval/w_training_log_inventory.json。

只读：不删、不改旧目录任何文件。--check 模式核对盘点仍成立（已盘点文件全在且
sha256/size 不变；盘点后新增文件只报告为 drift，不算失败——nnunet venv 单测实例化
W trainer 会往旧目录追加 training_log，见 impl log）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval/w_training_log_inventory.json"
RESULTS = Path.home() / "data/BodyDonor/nnUNet_results/Dataset501_BodyDonorDistill"
LEGACY = {
    "w": RESULTS / "nnUNetTrainer_BDWeighted__nnUNetPlans__3d_lowres",
    "u": RESULTS / "nnUNetTrainer_BDIdentity__nnUNetPlans__3d_lowres",
}


def scan(d: Path) -> list[dict]:
    if not d.exists():
        return []
    out = []
    for p in sorted(x for x in d.rglob("*") if x.is_file()):
        st = p.stat()
        out.append(
            {
                "path": str(p.relative_to(d)),
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
        )
    return out


def check(inv: dict) -> dict:
    """返回 {arm: {"missing_or_changed": [...], "new_since_inventory": [...]}}。"""
    res = {}
    for arm, rec in inv["dirs"].items():
        now = {f["path"]: f for f in scan(Path(rec["dir"]))}
        old = {f["path"]: f for f in rec["files"]}
        bad = [
            p
            for p, f in old.items()
            if p not in now or (now[p]["sha256"], now[p]["size"]) != (f["sha256"], f["size"])
        ]
        res[arm] = {"missing_or_changed": bad, "new_since_inventory": sorted(set(now) - set(old))}
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="核对已入仓盘点（只读）")
    args = ap.parse_args()
    if args.check:
        res = check(json.loads(OUT.read_text(encoding="utf-8")))
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 1 if any(r["missing_or_changed"] for r in res.values()) else 0
    dirs = {}
    for arm, d in LEGACY.items():
        files = scan(d)
        dirs[arm] = {
            "dir": str(d),
            "exists": d.exists(),
            "n_files": len(files),
            "n_training_logs": sum(Path(f["path"]).name.startswith("training_log_") for f in files),
            "has_checkpoint": any(f["path"].endswith(".pth") for f in files),
            "files": files,
        }
    doc = {
        "generated_at": datetime.now(UTC).isoformat(),
        "policy": "用户决定 5：旧日志保留不删；正式运行用新空目录"
        "（config/e1c_frozen_config.yaml arms.*.output_dir）",
        "dirs": dirs,
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: " + ", ".join(f"{a}={r['n_files']} files" for a, r in dirs.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
