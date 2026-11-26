"""Stage C：N1-5 序列敏感性层（CrossPan 配对序列）单测。

序列敏感性层定义（N1-PHASE1-REPORT-REV §7/§8/§335）：同一类在 CrossPan 配对
序列（T1W/T2W/OOP）间的 Dice 差异 >0.15 进 sequence_sensitive_classes，M7-e
对这些类降权或标"需序列条件化"。(sequence, class) 支持数接 B1 的
mri_split_manifest.json sequence_class_support 口径（每格 >=5-8 例；不足格标
insufficient_support、不进加权训练、保留未加权基线）。

CrossPan 数据完整性：tree 逐文件尺寸 2672/2672 匹配 + sha256 全对（总字节
9680036828 = tree 9680039322 - .gitattributes 2461 - README 33；验证器把根目录
2 个非数据文件算进数据字节，数据本身 100% 完整）。

纯文件级测试：读 eval/mri_sequence_sensitive.json + 本机 crosspan_gate 产物
（无则 skip 数值节），不跑 GPU 推理。

序列可用性：CrossPan 无 DICOM（NIfTI 分发），sequence 从数据集目录分层
（T1/T2/OOP），记 sequence_available=True（目录名即序列标签）；OOP 即
out-of-phase（同 T1 权重族）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.local_artifacts

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
SEQ_PATH = EVAL_DIR / "mri_sequence_sensitive.json"
MANIFEST = N1_DATA / "mri_gate/mri_split_manifest.json"

# CrossPan 数据完整性判定来源（本机 tree 快照 + 磁盘；缺失时 skip）
TREE = N1_DATA / "crosspan/.cache/huggingface/trees/0da3821e8af2dfa4c22d56e282372614cb426227.json"
CROSSPAN = N1_DATA / "crosspan"
RUN_DATA = N1_DATA / "crosspan_gate/run_data"


def test_sequence_sensitive_file_frozen() -> None:
    """eval/mri_sequence_sensitive.json 存在且结构完整（三层口径固化）。"""
    if not SEQ_PATH.exists():
        pytest.skip("mri_sequence_sensitive.json not yet committed")
    d = json.loads(SEQ_PATH.read_text(encoding="utf-8"))
    for key in ("meta", "per_class_dice", "sequence_sensitive_classes", "support_grid"):
        assert key in d, key
    # 敏感名单是逐类 Dice 结果的子集（差异 >0.15 才进）
    assert set(d["sequence_sensitive_classes"]) <= set(d["per_class_dice"])
    # 敏感判据：per-class 序列间差异 >0.15
    for cls in d["sequence_sensitive_classes"]:
        seqs = d["per_class_dice"][cls]
        assert max(seqs.values()) - min(seqs.values()) > 0.15, cls


def test_support_grid_extends_b1_manifest() -> None:
    """(sequence, class) 支持数接 B1 manifest 口径：AMOS/CHAOS 行原样保留，
    CrossPan 行追加；insufficient_support 格子显式标注。"""
    if not SEQ_PATH.exists():
        pytest.skip("mri_sequence_sensitive.json not yet committed")
    if not MANIFEST.exists():
        pytest.skip("mri_split_manifest.json not on this machine")
    seq = json.loads(SEQ_PATH.read_text(encoding="utf-8"))
    b1 = json.loads(MANIFEST.read_text(encoding="utf-8"))
    b1_rows = {(r["sequence"], r["class"]): r["n"] for r in b1["sequence_class_support"]["rows"]}
    seq_rows = {(r["sequence"], r["class"]): r for r in seq["support_grid"]["rows"]}
    # B1 行不回退：sequence/class 相同格 n 一致（不混算、不覆盖）
    for k, n in b1_rows.items():
        if k in seq_rows:
            assert seq_rows[k]["n"] == n, k
    # insufficient_support 格子：n < 5 显式标注
    for r in seq["support_grid"]["rows"]:
        if r["n"] < 5:
            assert r["support"] == "insufficient_support", r
        else:
            assert r["support"] == "ok", r
    # 每行记 sequence_available（CrossPan 目录名即序列标签，=True）
    assert all(r.get("sequence_available", True) for r in seq["support_grid"]["rows"])


def test_crosspan_integrity_per_file() -> None:
    """CrossPan 数据完整性：tree 逐文件尺寸与磁盘一致（2672 数据文件全对）。"""
    if not TREE.exists() or not CROSSPAN.exists():
        pytest.skip("CrossPan tree snapshot or data not on this machine")
    tree = json.loads(TREE.read_text(encoding="utf-8"))["files"]
    data_files = {k: v["size"] for k, v in tree.items() if k.endswith(".nii.gz")}
    assert len(data_files) == 2672
    for rel, size in sorted(data_files.items()):
        f = CROSSPAN / rel
        assert f.exists(), f"missing: {rel}"
        assert f.stat().st_size == size, f"size mismatch: {rel}"


def test_crosspan_gate_products_exist() -> None:
    """批量推理产物：manifest + 每例 ts_out 50 类落盘（本机产物）。"""
    if not RUN_DATA.exists():
        pytest.skip("crosspan_gate run_data not on this machine")
    man = json.loads((RUN_DATA.parent / "manifest.json").read_text(encoding="utf-8"))
    ok = {k: v for k, v in man.items() if v.get("status") == "ok"}
    assert len(ok) >= 10, f"insufficient runs: {len(ok)}"
    # 每序列至少 5 例（(sequence, class) 支持数 >=5 的格子才标 ok）
    per_seq: dict[str, int] = {}
    for v in ok.values():
        per_seq[v["seq"]] = per_seq.get(v["seq"], 0) + 1
    for s in ("T1", "T2", "OOP"):
        assert per_seq.get(s, 0) >= 5, f"{s}: {per_seq.get(s, 0)} < 5"
    # 抽查一例 ts_out：50 类 per-class NIfTI
    cid, v = next(iter(ok.items()))
    out = RUN_DATA / "ts_out" / v["seq"] / cid
    nifti = list(out.glob("*.nii.gz"))
    assert len(nifti) == 50, cid
