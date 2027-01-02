"""PR15 Copilot 批次 3（C5）：legacy CHAOS 复现入口 opt-in 后也不写 mri_gate 归档。

全部在 tmp 目录 + mock 推理下跑，不触碰真实归档。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "rerun_chaos_gate_f2", REPO / "scripts/rerun_chaos_gate_f2.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree(d: Path) -> dict[str, str]:
    return {
        str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(d.rglob("*"))
        if f.is_file()
    }


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import nibabel as nib
    import numpy as np

    mod = _load()
    archive = tmp_path / "mri_gate"
    (archive / "run_data").mkdir(parents=True)
    for name in ("chaos_results.json", "chaos_summary.json", "chaos_rerun_f2_cases.jsonl"):
        (archive / name).write_text("archived\n", encoding="utf-8")
    (archive / "run_data/chaos.db").write_bytes(b"db")
    legacy = tmp_path / "chaos_nii"
    legacy.mkdir()
    img = np.zeros((8, 8, 30), np.float32)
    lab = np.zeros((8, 8, 30), np.uint8)
    lab[2:6, 2:6, :] = 63
    nib.save(nib.Nifti1Image(img, np.eye(4)), str(legacy / "chaos_1_T1DUAL_image.nii.gz"))
    nib.save(nib.Nifti1Image(lab, np.eye(4)), str(legacy / "chaos_1_T1DUAL_label.nii.gz"))
    monkeypatch.setattr(mod, "MRI_GATE_ARCHIVE", archive)
    monkeypatch.setattr(mod, "CHAOS_DIR", legacy)
    monkeypatch.setattr(mod, "SHARED_GPU_LOCK", tmp_path / "gpu.lock")

    class _Lock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_run_total(image, out_dir, **kw):
        m = np.zeros((8, 8, 30), np.uint8)
        m[2:6, 2:6, :] = 1
        nib.save(nib.Nifti1Image(m, np.eye(4)), str(Path(out_dir) / "liver.nii.gz"))
        return SimpleNamespace(status="ok", error=None)

    monkeypatch.setattr(mod, "acquire", lambda *a, **k: _Lock())
    monkeypatch.setattr(mod, "run_total", fake_run_total)
    monkeypatch.setenv("CHAOS_ALLOW_LEGACY", "1")
    return mod, archive, legacy, tmp_path


def test_opt_in_writes_only_to_separate_out_dir(env, monkeypatch) -> None:
    mod, archive, legacy, tmp = env
    before_a, before_l = _tree(archive), _tree(legacy)
    out = tmp / "legacy_rerun_out"
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(out))
    mod.main()
    assert _tree(archive) == before_a
    assert _tree(legacy) == before_l
    for name in ("chaos_results.json", "chaos_summary.json", "chaos_rerun_f2_cases.jsonl"):
        assert (out / name).exists(), name
    assert (out / "ts_out_f2/chaos_1_T1DUAL/liver.nii.gz").exists()
    assert (out / "run_data").is_dir()


@pytest.mark.parametrize("sub", ["", "ts_out_f2", "run_data/new"])
def test_out_dir_inside_archive_refused(env, monkeypatch, sub: str) -> None:
    mod, archive, legacy, tmp = env
    before = _tree(archive)
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(archive / sub))
    with pytest.raises(SystemExit, match="只读归档"):
        mod.main()
    assert _tree(archive) == before


def test_out_dir_required(env, monkeypatch) -> None:
    mod, *_ = env
    monkeypatch.delenv("CHAOS_LEGACY_OUT", raising=False)
    with pytest.raises(SystemExit, match="CHAOS_LEGACY_OUT"):
        mod.main()


def test_no_opt_in_still_refused(env, monkeypatch) -> None:
    mod, archive, legacy, tmp = env
    monkeypatch.delenv("CHAOS_ALLOW_LEGACY")
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(tmp / "o"))
    with pytest.raises(SystemExit, match="CHAOS_ALLOW_LEGACY"):
        mod.main()
    assert not (tmp / "o").exists()


def _sh(tmp: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(REPO / "scripts/run_chaos_gate.sh")],
        capture_output=True,
        text=True,
        env={"HOME": str(tmp), "PATH": os.environ["PATH"], **env},
        timeout=60,
    )


def test_shell_entry_refuses_archive_out(tmp_path: Path) -> None:
    """run_chaos_gate.sh：无 opt-in 拒；无 OUT / OUT 在归档树内拒（HOME=tmp）。"""
    archive = tmp_path / "data/BodyDonor/downloads/n1/mri_gate"
    archive.mkdir(parents=True)
    assert _sh(tmp_path).returncode == 2
    assert _sh(tmp_path, CHAOS_ALLOW_LEGACY="1").returncode == 2
    r = _sh(tmp_path, CHAOS_ALLOW_LEGACY="1", CHAOS_LEGACY_OUT=str(archive / "x"))
    assert r.returncode == 2 and "只读归档" in r.stderr
    assert list(archive.iterdir()) == []
