"""PR15 M2：fix_chaos_nii_transpose.py fix 须 CHAOS_ALLOW_LEGACY=1 才改写 chaos_nii/。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "fix_chaos_nii_transpose", REPO / "scripts/fix_chaos_nii_transpose.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _legacy_nii(d: Path) -> Path:
    import nibabel as nib
    import numpy as np

    d.mkdir()
    p = d / "chaos_1_T1DUAL_image.nii.gz"
    nib.save(nib.Nifti1Image(np.zeros((4, 4, 3), np.float32), np.eye(4)), str(p))  # RAS 未翻
    return p


def test_fix_refused_without_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    p = _legacy_nii(tmp_path / "chaos_nii")
    before = p.read_bytes()
    monkeypatch.setattr(mod, "CHAOS_NII", tmp_path / "chaos_nii")
    monkeypatch.delenv("CHAOS_ALLOW_LEGACY", raising=False)
    with pytest.raises(SystemExit, match="CHAOS_ALLOW_LEGACY"):
        mod.fix()
    assert p.read_bytes() == before


def test_fix_allowed_with_env_on_tmp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import nibabel as nib

    mod = _load()
    p = _legacy_nii(tmp_path / "chaos_nii")
    monkeypatch.setattr(mod, "CHAOS_NII", tmp_path / "chaos_nii")  # 不触碰真实数据
    monkeypatch.setenv("CHAOS_ALLOW_LEGACY", "1")
    mod.fix()
    assert nib.aff2axcodes(nib.load(str(p)).affine) == ("L", "P", "S")
