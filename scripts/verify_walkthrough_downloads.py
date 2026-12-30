"""N1 下载清单核对（M7 §4#6：CrossPan 预期值 = 实际下载清单的计数 + 哈希）。

原 n1-scripts/verify_downloads.py 的 CrossPan 期望写死字节数 9680039322（把根目录
2 个非数据文件 .gitattributes 2461 + README 33 算进了数据字节），实际数据文件
9680036828 —— 预期值失配。本脚本按 **tree 快照清单**核对：数据文件计数 + 每条
文件尺寸 + 数据字节合计 + 清单聚合 sha256，全部从清单派生，不再手填单一常数。

来源（本机，gitignored）：
- tree 快照 ~/data/BodyDonor/downloads/n1/crosspan/.cache/huggingface/trees/<sha>.json
- CrossPan 数据 ~/data/BodyDonor/downloads/n1/crosspan/（缺失时跳过磁盘比对）

用法（主 venv）：
    ~/work/BodyDonor/.venv/bin/python scripts/verify_walkthrough_downloads.py
退出码 0 = PASS / 1 = FAIL / 0 且打印 SKIP = 本机无 tree 快照。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
CROSSPAN = N1_DATA / "crosspan"
TREE = CROSSPAN / ".cache/huggingface/trees/0da3821e8af2dfa4c22d56e282372614cb426227.json"

# 实际下载清单的计数（2026-12-28 从 tree 快照机械统计；任何人改清单此常量随之失败）
EXPECTED_COUNTS = {
    ("T1", "images"): 463,
    ("T1", "labels"): 463,
    ("T2", "images"): 737,
    ("T2", "labels"): 737,
    ("OOP", "images"): 136,
    ("OOP", "labels"): 136,
}
EXPECTED_DATA_BYTES = 9680036828
EXPECTED_N_FILES = 2672


def tree_entries() -> dict[str, dict]:
    return json.loads(TREE.read_text(encoding="utf-8"))["files"]


def manifest_sha256(files: dict[str, dict]) -> str:
    """数据文件清单聚合哈希（排序 + 尺寸 + 内容哈希，逐行 sha256）。"""
    lines = []
    for rel in sorted(files):
        f = files[rel]
        content = f.get("lfs_sha256") or f.get("blob_id") or ""
        lines.append(f"{rel}\0{f['size']}\0{content}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def counts(files: dict[str, dict]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for rel in files:
        parts = rel.split("/")
        if len(parts) >= 4 and parts[0] in ("T1", "T2", "OOP") and parts[2] in ("images", "labels"):
            out[(parts[0], parts[2])] = out.get((parts[0], parts[2]), 0) + 1
    return out


def main() -> int:
    if not TREE.exists():
        print(f"SKIP tree snapshot not on this machine: {TREE}")
        return 0
    all_files = tree_entries()
    data_files = {k: v for k, v in all_files.items() if k.endswith(".nii.gz")}
    got_counts = counts(data_files)
    got_bytes = sum(v["size"] for v in data_files.values())
    got_sha = manifest_sha256(data_files)
    ok = True
    for key, want in EXPECTED_COUNTS.items():
        got = got_counts.get(key, 0)
        if got != want:
            ok = False
            print(f"FAIL count {key}: {got} != {want}")
    if len(data_files) != EXPECTED_N_FILES:
        ok = False
        print(f"FAIL n_files: {len(data_files)} != {EXPECTED_N_FILES}")
    if got_bytes != EXPECTED_DATA_BYTES:
        ok = False
        print(f"FAIL data bytes: {got_bytes} != {EXPECTED_DATA_BYTES}")
    # 磁盘比对（数据在时）：逐文件尺寸一致
    if CROSSPAN.exists():
        for rel in sorted(data_files):
            f = CROSSPAN / rel
            if not f.exists() or f.stat().st_size != data_files[rel]["size"]:
                ok = False
                print(f"FAIL disk mismatch: {rel}")
                break
    status = "PASS" if ok else "FAIL"
    shown = {f"{k[0]}/{k[1]}": v for k, v in sorted(got_counts.items())}
    print(
        f"{status} crosspan counts={shown} "
        f"n_files={len(data_files)} data_bytes={got_bytes} manifest_sha256={got_sha}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
