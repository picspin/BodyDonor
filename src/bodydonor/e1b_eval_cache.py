"""e1b W/U 两臂评估缓存隔离（M7-NEXT-PLAN §1.4 第 5 项，用户已定）。

W / U 两臂分别拥有训练输出、预测缓存、拆分类别 mask 和结果文件；缓存键含
checkpoint、输入及预处理哈希，命中时先校验哈希，不符则重算（不返旧预测）。

验收探针（用户定）：更换请求 checkpoint 后不得返回旧预测，推理调用次数须 > 0。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def file_sha256(path: Path) -> str:
    """文件 sha256（64 hex）。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def arm_dir(data_root: Path, arm_id: str) -> Path:
    """per-arm 目录：student_holdout_<arm>/（W/U 输出目录、预测缓存分离）。"""
    return Path(data_root) / f"student_holdout_{arm_id}"


def cache_key(
    checkpoint_sha256: str,
    input_sha256: str,
    preprocess_sha256: str,
    arm_id: str,
) -> str:
    """缓存键 = sha256(checkpoint + 输入 + 预处理 + arm_id)（16 hex）。

    checkpoint / 输入 / 预处理任一变化 → 键变 → 旧缓存不命中（重算）。
    """
    h = hashlib.sha256(
        f"{checkpoint_sha256}|{input_sha256}|{preprocess_sha256}|{arm_id}".encode()
    )
    return h.hexdigest()[:16]


def read_cached_pred(
    pred_dir: Path,
    case_id: str,
    key: str,
) -> Path | None:
    """读缓存预测：命中且键符 → 返回路径；不命中/键不符 → None（重算）。

    缓存文件 = pred/<case>.nii.gz + pred/<case>.cachekey（键 sidecar）。
    键不符即失效（换 checkpoint / 输入 / 预处理后不返旧预测，验收探针）。
    """
    out_path = Path(pred_dir) / f"{case_id}.nii.gz"
    key_path = Path(pred_dir) / f"{case_id}.cachekey"
    if not out_path.exists() or not key_path.exists():
        return None
    if key_path.read_text(encoding="utf-8").strip() != key:
        return None
    return out_path


def write_cached_pred(pred_dir: Path, case_id: str, key: str) -> Path:
    """写缓存键 sidecar（推理完成后调用）。"""
    Path(pred_dir).mkdir(parents=True, exist_ok=True)
    key_path = Path(pred_dir) / f"{case_id}.cachekey"
    key_path.write_text(key, encoding="utf-8")
    return key_path


def summary_cache_isolation(arm_id: str, manifest_sha256: str) -> dict[str, Any]:
    """summary 的缓存隔离记录（arm_id + manifest 哈希，进结果文件）。"""
    return {
        "arm_id": arm_id,
        "weight_manifest_sha256": manifest_sha256,
        "note": (
            "W/U 两臂缓存隔离（§1.4 第 5 项）：per-arm 输出目录/预测缓存/结果文件；"
            "缓存键含 checkpoint/输入/预处理哈希 + arm_id，命中先校验，不符重算"
        ),
    }


def write_arm_summary(
    out_path: Path,
    arm_id: str,
    payload: dict[str, Any],
) -> Path:
    """per-arm 结果文件（W/U 两臂结果文件分离，不互相覆盖）。"""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    payload.setdefault("cache_isolation", {})["arm_id"] = arm_id
    Path(out_path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return Path(out_path)


__all__ = [
    "arm_dir",
    "cache_key",
    "file_sha256",
    "read_cached_pred",
    "summary_cache_isolation",
    "write_arm_summary",
    "write_cached_pred",
]
