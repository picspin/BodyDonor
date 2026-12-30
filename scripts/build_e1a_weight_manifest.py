#!/usr/bin/env python3
"""e1a 权重 manifest 构建（M7-NEXT-PLAN §1.4 第 1 项）：reliability + agreement + manifest。

输入（均须已在场，缺一即停下）：

- eval/e1a_calib_split.json（冻结 calib 集，build_e1a_calib_split.py --freeze）
- calib 教师推理产物：~/data/BodyDonor/calib/amos22_ct/{case}/ts_out/（每类一个
  NIfTI + source.json）与 labelsTr.nii.gz（人工 GT）
- 训练池 S0 学生推理产物：~/data/BodyDonor/student_train/pred/{case}.nii.gz
- 训练池教师 mask：ts_out 目录（Dataset501 manifest 的 teacher_out_dir）

计算：

1. reliability：calib 上教师对 GT 的逐样本逐类 Dice（raw 体素计算）→ 逐类均值
   （附 n、估计方法、来源哈希）；n < min_support → unknown。
2. agreement：train 上 S0 学生 vs 教师逐样本逐类 Dice（raw_dice，与实际权重
   分开保存到 raw_agreement sidecar）；空类规则 = 双空 1.0。
3. 权重 w = reliability × agreement（下限 0.1，工程初值）；unknown → "unknown"。
4. manifest：e1a_weighting.build_manifest（哈希确定性，缺项/泄漏/错位即 raise）。

用法：
    .venv/bin/python scripts/build_e1a_weight_manifest.py [--arm-id u] [--settings PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor import e1a_weighting as e1a  # noqa: E402
from bodydonor.distill_data import DISTILL_CLASSES, build_train_pool, read_teacher_provenance  # noqa: E402
from bodydonor.holdout import load_holdout  # noqa: E402

DATA_ROOT = Path.home() / "data/BodyDonor"
CALIB_ROOT = DATA_ROOT / "calib/amos22_ct"
STUDENT_TRAIN_PRED = DATA_ROOT / "student_train/pred"
SPLIT_PATH = PROJECT_ROOT / "eval" / "e1a_calib_split.json"
MANIFEST_OUT = PROJECT_ROOT / "eval" / "e1a_weight_manifest.json"
RAW_AGREEMENT_OUT = PROJECT_ROOT / "eval" / "e1a_raw_agreement.json"

D15 = sorted(DISTILL_CLASSES.values())
# 类名 -> nnU-Net labelsTr 编码（calib GT 用值编码；DISTILL_CLASSES 是值->名）
CLASS_VALUE = {name: val for val, name in DISTILL_CLASSES.items()}


def _require(path: Path, what: str) -> None:
    if not path.exists():
        print(f"缺失 {what}：{path}（先跑对应脚本）")
        sys.exit(1)


def calib_reliability(min_support: int) -> tuple[dict, str]:
    """calib 教师对 GT 逐样本逐类 Dice → reliability（附 n/method/source_hash）。"""
    split = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    case_ids = list(split["case_ids"])
    import nibabel as nib

    dice_by_class: dict[str, list[float]] = {cls: [] for cls in D15}
    n_used = 0
    for cid in case_ids:
        ts_dir = CALIB_ROOT / cid / "ts_out"
        gt_path = CALIB_ROOT / cid / "labelsTr.nii.gz"
        if not ts_dir.exists() or not gt_path.exists():
            print(f"[e1a-manifest] SKIP {cid}（教师/GT 缺失）")
            continue
        prov = read_teacher_provenance(ts_dir)
        if prov.get("provenance_status") != "asserted":
            print(f"[e1a-manifest] SKIP {cid}（教师来源非 asserted："
                  f"{prov.get('provenance_status')}）")
            continue
        gt = np.asarray(nib.load(str(gt_path)).dataobj)
        for cls in D15:
            t_path = ts_dir / f"{cls}.nii.gz"
            if not t_path.exists():
                continue
            t = np.asarray(nib.load(str(t_path)).dataobj) > 0
            g = gt == CLASS_VALUE[cls]
            dice_by_class[cls].append(_dice(t, g))
        n_used += 1

    # 来源哈希：calib case 列表 + 教师推理 summary 的 sha256（估计方法来源凭据）
    summary_path = DATA_ROOT / "calib/e1a_calib_teacher_inference.json"
    src_hash = _source_hash([SPLIT_PATH, summary_path])
    reliability = e1a.reliability_from_calib_dice(
        dice_by_class, min_support=min_support, classes=D15, source_hash=src_hash
    )
    return reliability, f"calib n_used={n_used}/{len(case_ids)}"


def _dice(t: np.ndarray, g: np.ndarray) -> float:
    """二值 Dice（教师 mask vs GT，真实体素计算；双空 1.0）。"""
    denom = int(t.sum()) + int(g.sum())
    if denom == 0:
        return 1.0
    return 2.0 * int((t & g).sum()) / denom


def _source_hash(paths: list[Path]) -> str:
    """来源文件 sha256（16 hex，前 8 + 后 8 截断）。"""
    h = hashlib.sha256()
    for p in paths:
        if p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def train_agreement() -> tuple[dict, dict, str]:
    """train 上 S0 vs 教师逐样本逐类 raw Dice → (agreement, raw_records, note)。"""
    import nibabel as nib

    pool = build_train_pool()
    raw: dict[str, dict[str, float]] = {}
    n_used = 0
    skipped: list[str] = []
    for c in pool:
        pred_path = STUDENT_TRAIN_PRED / f"{c.case_id}.nii.gz"
        if not pred_path.exists():
            skipped.append(c.case_id)
            continue
        pred = np.asarray(nib.load(str(pred_path)).dataobj)
        raw[c.case_id] = {}
        for cls in D15:
            t_path = c.teacher_out / f"{cls}.nii.gz"
            if not t_path.exists():
                raw[c.case_id][cls] = 0.0
                continue
            t = np.asarray(nib.load(str(t_path)).dataobj) > 0
            s = pred == CLASS_VALUE[cls]
            raw[c.case_id][cls] = _dice(t, s)
        n_used += 1
    if skipped:
        print(f"[e1a-manifest] train S0 推理缺失 {len(skipped)} 例："
              f"{skipped[:5]}{'…' if len(skipped) > 5 else ''}"
              "（先跑 run_e1a_inference.py train-student）")
        sys.exit(1)
    note = f"train S0 vs 教师 raw_dice n_used={n_used}/{len(pool)}"
    return raw, raw, note


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm-id", default="u", help="per-arm 缓存隔离 ID（e1b 用）")
    ap.add_argument("--min-support", type=int, default=e1a.MIN_SUPPORT)
    ap.add_argument(
        "--settings",
        type=Path,
        default=None,
        help="settings.yaml 路径（默认 config/settings.yaml；worktree DB 无 S0 "
        "ModelVersion 时须指主 checkout 的 DB——见 config/settings.yaml database.url）",
    )
    args = ap.parse_args()

    _require(SPLIT_PATH, "冻结 calib 集")
    pool = build_train_pool()
    gate_ids = [e.case_id for e in load_holdout()]

    reliability, rel_note = calib_reliability(args.min_support)
    raw_agreement, _raw, agree_note = train_agreement()

    # S0 checkpoint（DB gate_status=passed 的最新 ModelVersion）
    import scripts.run_e1a_inference as _ri

    from bodydonor.config import load_settings

    settings = load_settings(args.settings) if args.settings else load_settings()
    ckpt = _ri._s0_checkpoint(settings)
    ckpt_sha = hashlib.sha256(ckpt.read_bytes()).hexdigest()

    # raw agreement sidecar（raw_dice 与实际权重分开保存，D2）
    RAW_AGREEMENT_OUT.write_text(
        json.dumps(
            {
                "note": (
                    "raw_dice 与实际权重分开保存（D2）：本文件只存原始 Dice；实际权重见 "
                    "e1a_weight_manifest.json 的 weights。agreement = 冻结学生 S0 与教师"
                    "逐样本逐类 Dice（D2 用户已定：待验证的加权代理）；空类规则 = 双空 1.0；"
                    "禁随训练动态更新权重"
                ),
                "s0_checkpoint": str(ckpt),
                "s0_checkpoint_sha256": ckpt_sha,
                "agreement_note": agree_note,
                "raw_dice": raw_agreement,
            },
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )

    registry_version = "v1"
    rule_config = {
        "min_support": args.min_support,
        "weight_floor": e1a.WEIGHT_FLOOR,
        "empty_class_rule": "empty_empty_eq_1",
        "agreement": "s0_vs_teacher_per_case_per_class_dice",
        "reliability": "mean_dice_on_calib_teacher_vs_gt",
        "arm_id": args.arm_id,
    }
    inputs = {
        "schema_version": e1a.MANIFEST_SCHEMA_VERSION,
        "teacher_id": "totalsegmentator",
        "task": "total",
        "modality": "ct",
        "sequence": "n/a",
        "registry_version": registry_version,
        "train_case_ids": sorted(c.case_id for c in pool),
        "calib_case_ids": list(
            json.loads(SPLIT_PATH.read_text(encoding="utf-8"))["case_ids"]
        ),
        "gate_case_ids": gate_ids,
        "reliability": reliability,
        "agreement": raw_agreement,
        "min_support": args.min_support,
        "weight_floor": e1a.WEIGHT_FLOOR,
        "rule_config": rule_config,
        "s0_checkpoint": str(ckpt),
        "s0_checkpoint_sha256": ckpt_sha,
        "arm_id": args.arm_id,
    }
    manifest = e1a.build_manifest(inputs, out_path=MANIFEST_OUT)
    n_unknown = sum(
        1
        for cw in manifest["weights"].values()
        for w in cw.values()
        if w == "unknown"
    )
    n_total = sum(len(cw) for cw in manifest["weights"].values())
    print(f"[e1a-manifest] reliability: {rel_note}")
    print(f"[e1a-manifest] agreement: {agree_note}")
    print(f"[e1a-manifest] unknown 位置 {n_unknown}/{n_total}")
    print(f"[e1a-manifest] manifest -> {MANIFEST_OUT}")
    print(f"[e1a-manifest] manifest_sha256={manifest['manifest_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
