"""PR15 Codex 评审：run_slice2_mr_calib 缓存复用须校验 image/GT 内容指纹。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CID = "chaos_1_T1DUAL"


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_slice2_mr_calib", REPO / "scripts/run_slice2_mr_calib.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(data_dir: Path, *, img_val: float, gt_shift: int) -> None:
    import nibabel as nib
    import numpy as np

    img = np.full((8, 8, 4), img_val, np.float32)
    gt = np.zeros((8, 8, 4), np.uint8)
    gt[gt_shift : gt_shift + 4, 2:6, :] = 63  # liver
    nib.save(nib.Nifti1Image(img, np.eye(4)), str(data_dir / f"{CID}_image.nii.gz"))
    nib.save(nib.Nifti1Image(gt, np.eye(4)), str(data_dir / f"{CID}_label.nii.gz"))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import nibabel as nib
    import numpy as np

    mod = _load()
    data = tmp_path / "chaos_nii"
    data.mkdir()
    monkeypatch.setattr(mod, "CHAOS_OLD", data)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(CID, "chaos_mri")])
    calls: list[str] = []

    def fake_infer(image_path: Path, out_dir: Path, job_id: str) -> dict:
        calls.append(job_id)
        m = np.zeros((8, 8, 4), np.uint8)
        m[2:6, 2:6, :] = 1
        nib.save(nib.Nifti1Image(m, np.eye(4)), str(out_dir / "liver.nii.gz"))
        return {"wall_seconds": 0.0}

    monkeypatch.setattr(mod, "_infer", fake_infer)
    return mod, data, tmp_path / "out", calls


def _result(out: Path) -> dict:
    doc = json.loads((out / "chaos_old_results.json").read_text(encoding="utf-8"))
    return doc["results"][CID]


def test_unchanged_inputs_reuse_cache(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    assert mod._run_group("chaos_old", out, 0) == 0
    assert mod._run_group("chaos_old", out, 0) == 0
    assert len(calls) == 1
    assert _result(out)["mean"] == pytest.approx(1.0)


def test_gt_change_forces_rescore(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    _write(data, img_val=1.0, gt_shift=4)  # GT 内容变、image 不变
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 1  # 预测仍由同一 image 产出，不必重推
    assert _result(out)["mean"] == pytest.approx(0.5)  # 但分数须按新 GT 重算


def test_image_change_forces_reinference(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    _write(data, img_val=2.0, gt_shift=2)  # image 内容变
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 2
    fp = json.loads((out / "ts_out/old" / CID / "input_fingerprint.json").read_text())
    assert fp["image_sha256"] == _result(out)["input_sha256"]


def test_fingerprintless_pred_dir_not_trusted(env) -> None:
    """预测目录无指纹文件、也无上次记录 → 不能证明同输入，重推。"""
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    stale = out / "ts_out/old" / CID
    stale.mkdir(parents=True)
    (stale / "liver.nii.gz").write_bytes(b"stale")
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 1
