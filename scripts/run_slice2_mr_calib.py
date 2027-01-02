#!/usr/bin/env python3
"""切片 2：MR 校准集教师推理 + 计分（A4 / B1 / B2 输入）。

三组数据，**分开报告、可分别运行**：

- `amos_calib`：eval/mri_calib.txt 的 30 个 AMOS MRI Tr（几何未变，本切片重跑
  教师推理以建立同口径当前分数）。
- `chaos_old`：旧转换 `chaos_nii/`（几何错误版本）的 CHAOS T1DUAL 20 例。
- `chaos_new`：修复版 `chaos_nii_v2/v2_mr_geometry/` 的 CHAOS T1DUAL + T2SPIR 40 例
  （新研究默认消费路径；`resolve_chaos_nifti_dir` 拒绝 legacy `chaos_nii/`）。

纪律：
- GPU 推理串行持 `~/data/BodyDonor/.gpu.lock`；不并行。
- 输入内容指纹（sha256）决定缓存身份：同名不同内容 → 重跑，不复用旧预测。
  分数缓存须 image 与 GT sha256 都与 jsonl 记录一致；预测目录须有
  `input_fingerprint.json`（或上次记录）证明由同一 image 产出，否则清掉重推。
- 推理失败记录不作完成证明：只有计分成功（含 mean）且 ts_dir 与本次预测目录相同的
  本地记录才可在无指纹文件时背书；跨目录（如 mri_gate 历史目录）只认指纹文件。
- 计分前断言 total_mr 50 类预测文件齐全；缺文件显式报错（不按空预测计、不省略进 mean）。
- 缓存键只含 image/GT 内容指纹：教师身份/权重/推理配置入缓存键是 Slice 3B 换教师
  前置门（未实施；换教师前必须先补，否则旧教师预测会被当作新教师复用）。
- 结果写 `--out-dir`（缺省 `~/data/BodyDonor/downloads/n1/slice2_eval/`），
  逐例增量落 jsonl（断线可续跑），**不覆盖**任何历史 summary。

用法：
  python scripts/run_slice2_mr_calib.py --group amos_calib
  python scripts/run_slice2_mr_calib.py --group chaos_new
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
AMOS = N1_DATA / "amos22_mri/amos22"
CHAOS_OLD = N1_DATA / "chaos_nii"  # 只读归档（历史复现），默认路径不走这里
CHAOS_NEW = N1_DATA / "chaos_nii_v2/v2_mr_geometry"  # 经 resolve_chaos_nifti_dir 校验
WORKSPACE = N1_DATA / "slice2_eval"
CALIB_LIST = PROJECT_ROOT / "eval/mri_calib.txt"

# CHAOS 标签值 -> 类名（CHAOS 官方 4 器官）
C2T = {63: "liver", 126: "kidney_right", 189: "kidney_left", 252: "spleen"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _calib_ids() -> list[tuple[str, str]]:
    out = []
    for raw in CALIB_LIST.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        cid, src = raw.split("\t")[:2]
        out.append((cid, src))
    return out


def _amos_paths(cid: str) -> tuple[Path, Path] | None:
    for sub, lab in (("imagesTr", "labelsTr"), ("imagesVa", "labelsVa")):
        img, gt = AMOS / sub / f"{cid}.nii.gz", AMOS / lab / f"{cid}.nii.gz"
        if img.exists() and gt.exists():
            return img, gt
    return None


def _chaos_paths(cid: str, root: Path) -> tuple[Path, Path]:
    return root / f"{cid}_image.nii.gz", root / f"{cid}_label.nii.gz"


def _chaos_new_ids(root: Path = CHAOS_NEW) -> list[str]:
    """修复版 40 series 的病例 ID（默认消费 resolve_chaos_nifti_dir 版本目录）。"""
    from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

    vdir = resolve_chaos_nifti_dir(root)
    return sorted(
        (f.name.removesuffix("_image.nii.gz") for f in vdir.glob("chaos_*_image.nii.gz")),
        key=lambda c: (int(c.removeprefix("chaos_").split("_")[0]), c.endswith("T2SPIR")),
    )


def _amos_label_names() -> dict[int, str]:
    from eval.evaluate_holdout import AMOS_LABEL_MAP

    return dict(AMOS_LABEL_MAP)


def _existing_worked() -> dict[str, dict]:
    """历史教师输出复用：AMOS gate 30 例已在 mri_gate/ts_out/<cid>/（同权重同输入）。"""
    out: dict[str, dict] = {}
    src = N1_DATA / "mri_gate/gate_results.json"
    ts_root = N1_DATA / "mri_gate/ts_out"
    if not src.exists():
        return out
    gate = json.loads(src.read_text(encoding="utf-8"))
    for cid in gate:
        d = ts_root / cid
        if d.is_dir() and any(d.glob("*.nii.gz")):
            out[cid] = {"ts_dir": str(d), "origin": "mri_gate/ts_out（N1-5 门禁同权重同输入）"}
    return out


def _expected_classes() -> set[str]:
    from bodydonor.ontology import load_total_mr_classes

    return {c["totalseg_class"] for c in load_total_mr_classes()}


def _assert_pred_complete(ts_dir: Path) -> None:
    """预测目录须含 total_mr 全部 50 类文件；缺文件 ≠ 空预测，显式报错。"""
    got = {f.name.removesuffix(".nii.gz") for f in ts_dir.glob("*.nii.gz")}
    missing = sorted(_expected_classes() - got)
    if missing:
        raise FileNotFoundError(
            f"预测文件缺失 {len(missing)} 类（不按空预测计分）：{missing[:5]} @ {ts_dir}"
        )


def _score_teacher_dir(
    ts_dir: Path,
    gt_arr,
    gt_img,
    name_to_value: dict[str, int],
    ref_img,
) -> tuple[float, dict[str, float]]:
    """教师每类 NIfTI vs GT 逐类对称 Dice（类名对齐；与 evaluate_holdout.dice_one_case 同口径）。

    shape 与 affine 同级 fail-closed：预测 shape 与 GT 不一致显式报错（广播兼容
    shape 会把交集乘出 Dice>1，如 (8,8,4)×(8,8,1) → 1.6，不写 mean、不进缓存）。
    """
    import nibabel as nib
    import numpy as np

    from bodydonor.nifti_geom import assert_affine_match

    _assert_pred_complete(ts_dir)
    if tuple(gt_arr.shape) != tuple(ref_img.shape):
        raise ValueError(
            f"GT 与参考 image shape 不一致：{gt_arr.shape} vs {ref_img.shape}（拒绝计分）"
        )
    assert_affine_match(ref_img, gt_img, label="slice2-dice GT vs image")  # N6：GT 须在原图网格
    per_class: dict[str, float] = {}
    for f in sorted(ts_dir.glob("*.nii.gz")):
        cls_name = f.name.removesuffix(".nii.gz")
        val = name_to_value.get(cls_name)
        if val is None:
            continue
        mask_img = nib.load(str(f))
        if tuple(mask_img.shape) != tuple(ref_img.shape):
            raise ValueError(
                f"预测 {cls_name} shape 与 image 不一致："
                f"{tuple(mask_img.shape)} vs {tuple(ref_img.shape)}（拒绝计分，不静默广播）"
            )
        assert_affine_match(ref_img, mask_img, label=f"slice2-dice {cls_name}")
        t = np.asarray(mask_img.dataobj) > 0
        g = gt_arr == val
        denom = float(t.sum()) + float(g.sum())
        if denom == 0:
            continue
        per_class[cls_name] = 2.0 * float((t & g).sum()) / denom
    mean = sum(per_class.values()) / len(per_class) if per_class else 0.0
    return mean, per_class


def _infer(image_path: Path, out_dir: Path, job_id: str) -> dict:
    from bodydonor.config import load_settings
    from bodydonor.gpu_lock import acquire
    from bodydonor.segmentation import run_total

    settings = load_settings()
    lock = acquire(
        Path.home() / "data/BodyDonor/.gpu.lock",
        reason="batch",
        task="total_mr",
        job_id=job_id,
        wait=3600,
    )
    with lock:
        runner = run_total(
            image_path,
            out_dir,
            task="total_mr",
            device="gpu",
            settings=settings,
            job_id=job_id,
            modality="MR",
        )
    return {
        "wall_seconds": runner.wall_seconds,
        "peak_vram_mb": runner.peak_vram_mb,
        "classes": len(runner.classes),
    }


FINGERPRINT_FILE = "input_fingerprint.json"


def _pred_matches(ts_dir: Path, img_sha: str, prev: dict | None, local_dir: Path) -> bool:
    """预测目录是否由同一 image 内容产出。

    指纹文件优先。无指纹时仅当：ts_dir 是本次本地目录（local_dir）、上次记录计分成功
    （含 mean，失败记录不背书）、记录的 ts_dir 与之相同（存量记录无 ts_dir 字段 =
    当时写的就是本地目录）且 input_sha256 一致，才回退信任。跨目录一律不背书。
    """
    if not any(ts_dir.glob("*.nii.gz")):
        return False
    fp = ts_dir / FINGERPRINT_FILE
    if fp.exists():
        return json.loads(fp.read_text(encoding="utf-8")).get("image_sha256") == img_sha
    return (
        ts_dir == local_dir
        and bool(prev)
        and "mean" in prev
        and "error" not in prev
        and prev.get("ts_dir", str(local_dir)) == str(ts_dir)
        and prev.get("input_sha256") == img_sha
    )


def _frozen_out_roots() -> list[Path]:
    """冻结输入/只读归档树：名单单一来源 bodydonor.frozen_paths（N4，三入口共用）。"""
    from bodydonor.frozen_paths import frozen_roots

    return frozen_roots(N1_DATA)


def _check_target(path: Path, what: str) -> None:
    """具体写入/删除目标解析后（跟随符号链接）不得落在冻结树内（N4）。"""
    from bodydonor.frozen_paths import assert_not_frozen

    assert_not_frozen(path, what=what, roots=_frozen_out_roots())


def _check_out_dir(out_dir: Path) -> None:
    """out-dir 解析后校验：指向冻结树（或其子目录）即报错退出（先于一切写盘）。"""
    out = Path(out_dir).expanduser().resolve()
    for guarded in _frozen_out_roots():
        g = guarded.resolve()
        if out == g or g in out.parents:
            raise SystemExit(
                f"--out-dir={out} 在冻结输入/只读归档 {g} 内（results/jsonl/ts_out 会写进"
                "冻结树，重推清理可删归档 mask），拒绝；请用独立目录（如 slice2_eval）"
            )


def _run_group(group: str, out_dir: Path, limit: int) -> int:
    import nibabel as nib
    import numpy as np

    _check_out_dir(out_dir)
    results_p = out_dir / f"{group}_results.json"
    cases_p = out_dir / f"{group}_cases.jsonl"
    for tgt, what in (
        (results_p, "结果文件"),
        (cases_p, "逐例 jsonl"),
        (out_dir / "ts_out", "ts_out"),
    ):
        _check_target(tgt, what)  # N4：先于一切写盘
    out_dir.mkdir(parents=True, exist_ok=True)
    done: dict[str, dict] = {}
    if cases_p.exists():
        for line in cases_p.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            done[rec["case_id"]] = rec
    reused = _existing_worked() if group == "amos_calib" else {}

    if group == "amos_calib":
        ids = [cid for cid, src in _calib_ids() if src == "amos_mri"]
    elif group == "chaos_old":
        ids = [cid for cid, src in _calib_ids() if src == "chaos_mri"]
    elif group == "chaos_new":
        ids = _chaos_new_ids(CHAOS_NEW)
    else:
        raise SystemExit(f"未知 group：{group}")
    if limit:
        ids = ids[:limit]

    # 应用清单哈希（内容指纹，不用名单哈希复用缓存）
    app = {
        "group": group,
        "n_cases": len(ids),
        "case_ids": ids,
        "case_ids_hash": hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16],
        "input_sha256": {},
        "weights": "TotalSegmentator 2.10.0 total_mr (task=total_mr, MR)",
        "config": "run_total(task=total_mr, device=gpu, modality=MR) 默认配置",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }

    n_run = n_reuse = n_skip = n_err = 0
    for cid in ids:
        prev = done.get(cid)
        ts_meta = None
        sub = {"amos_calib": (), "chaos_old": ("old",), "chaos_new": ("new",)}[group]
        local_dir = out_dir.joinpath("ts_out", *sub, cid)
        if group == "amos_calib":
            paths = _amos_paths(cid)
            if paths is None:
                done[cid] = {"case_id": cid, "error": "image/GT 缺失"}
                n_skip += 1
                continue
            img_p, gt_p = paths
            gt_img = nib.load(str(gt_p))
            gt_arr = np.asarray(gt_img.dataobj)
            ref = nib.load(str(img_p))
            name_to_value = {v: k for k, v in _amos_label_names().items()}
            ts_dir = out_dir / "ts_out" / cid
            if cid in reused:
                ts_dir, ts_meta = Path(reused[cid]["ts_dir"]), reused[cid]
        elif group == "chaos_old":
            img_p, gt_p = _chaos_paths(cid, CHAOS_OLD)
            gt_img = nib.load(str(gt_p))
            gt_arr = np.asarray(gt_img.dataobj)
            ref = nib.load(str(img_p))
            name_to_value = {}
            ts_dir = out_dir / "ts_out" / "old" / cid
        else:
            from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

            img_p, gt_p = _chaos_paths(cid, resolve_chaos_nifti_dir(CHAOS_NEW))
            gt_img = nib.load(str(gt_p))
            gt_arr = np.asarray(gt_img.dataobj)
            ref = nib.load(str(img_p))
            name_to_value = {}
            ts_dir = out_dir / "ts_out" / "new" / cid
        if not img_p.exists():
            done[cid] = {"case_id": cid, "error": f"输入缺失 {img_p}"}
            n_skip += 1
            continue
        img_sha, gt_sha = _sha256(img_p), _sha256(gt_p)
        app["input_sha256"][cid] = img_sha
        # 分数缓存：image 与 GT 内容指纹都一致才复用
        if (
            prev
            and "mean" in prev
            and prev.get("input_sha256") == img_sha
            and prev.get("gt_sha256") == gt_sha
        ):
            n_reuse += 1
            continue
        if ts_meta is not None and not _pred_matches(ts_dir, img_sha, prev, local_dir):
            ts_dir, ts_meta = local_dir, None  # 历史目录无指纹证明同输入，不复用
        n_slices = int(ref.shape[2])
        rec: dict = {
            "case_id": cid,
            "group": group,
            "input": str(img_p),
            "input_sha256": img_sha,
            "gt": str(gt_p),
            "gt_sha256": gt_sha,
            "n_slices": n_slices,
            "ts_dir": str(ts_dir),
        }
        try:
            if not _pred_matches(ts_dir, img_sha, prev, local_dir):
                _check_target(ts_dir, "预测目录")  # N4：清理/重推前；只读复用分支不经此处
                ts_dir.mkdir(parents=True, exist_ok=True)
                for stale in ts_dir.glob("*.nii.gz"):  # 内容变：清旧预测，强制重推
                    stale.unlink()
                (ts_dir / FINGERPRINT_FILE).unlink(missing_ok=True)  # 旧指纹随旧 mask 作废
                rec["inference"] = _infer(img_p, ts_dir, f"slice2-{group}-{cid}")
                _assert_pred_complete(ts_dir)  # 部分 mask 不写指纹、不作完成证明
                (ts_dir / FINGERPRINT_FILE).write_text(
                    json.dumps({"image_sha256": img_sha}), encoding="utf-8"
                )
                if group == "amos_calib":
                    from bodydonor.distill_data import write_teacher_source_json

                    # 逐例文件（ts_out/<cid>/source.json），不写共享的 ts_out/source.json
                    write_teacher_source_json(
                        ts_dir,
                        cid,
                        task="total_mr",
                        created_by="scripts/run_slice2_mr_calib.py",
                        path=ts_dir / "source.json",
                    )
                n_run += 1
            else:
                rec["inference"] = {"reused": True, **(ts_meta or {})}
            if group in ("chaos_old", "chaos_new"):
                from bodydonor.holdout import dice_per_class

                _assert_pred_complete(ts_dir)  # 缺文件显式报错，不按真空预测计
                pred = np.zeros(gt_arr.shape, dtype=np.int16)
                for cls_name, val in {v: k for k, v in C2T.items()}.items():
                    f = ts_dir / f"{cls_name}.nii.gz"
                    m = nib.load(str(f))
                    if tuple(m.shape) != tuple(gt_arr.shape):  # shape 守卫（[50]，与 affine 同级）
                        raise ValueError(
                            f"预测 {cls_name} shape 与 GT 不一致："
                            f"{tuple(m.shape)} vs {tuple(gt_arr.shape)}（拒绝计分，不静默广播）"
                        )
                    from bodydonor.nifti_geom import assert_affine_match

                    assert_affine_match(gt_img, m, label=f"slice2 {cid} {cls_name}")
                    pred[np.asarray(m.dataobj) > 0] = val
                mean, per_class, _ = dice_per_class(pred, gt_arr, class_labels=C2T)
                rec.update({"mean": mean, "per_class": per_class})
            else:
                mean, per_class = _score_teacher_dir(ts_dir, gt_arr, gt_img, name_to_value, ref)
                rec.update({"mean": mean, "per_class": per_class})
        except Exception as exc:  # noqa: BLE001 — 逐例隔离，如实记录
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:800]}"
            n_err += 1
        done[cid] = rec
        with cases_p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        msg = f"ERR {rec['error'][:120]}" if "error" in rec else f"mean={rec.get('mean', 0):.4f}"
        print(f"[{group}] {cid} {msg}", flush=True)

    results = {cid: done.get(cid) for cid in ids}
    results_p.write_text(
        json.dumps({"manifest": app, "results": results}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(
        f"[{group}] done run={n_run} reused={n_reuse} missing={n_skip} err={n_err} -> {results_p}"
    )
    return 1 if n_err else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--group", required=True, choices=["amos_calib", "chaos_old", "chaos_new"])
    ap.add_argument("--out-dir", type=Path, default=WORKSPACE)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    return _run_group(args.group, args.out_dir, args.limit)


if __name__ == "__main__":
    sys.exit(main())
