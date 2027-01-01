"""切片 2 PR15：预测掩膜回写原始物理网格验证（P1-4）。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
N1 = Path.home() / "data/BodyDonor/downloads/n1"
V2 = N1 / "chaos_nii_v2/v2_mr_geometry"
MASKS = N1 / "slice2_eval/ts_out/new"


@pytest.mark.local_artifacts
class TestMaskWriteback:
    def test_verify_script_on_oblique_and_axial(self, tmp_path: Path) -> None:
        script = REPO / "scripts/verify_slice2_mask_writeback.py"
        if not V2.exists() or not MASKS.exists():
            pytest.skip("v2 或 slice2_eval 预测产物不在本机")
        out = tmp_path / "writeback.json"
        r = subprocess.run(
            [
                sys.executable,
                str(script),
                "--v2-dir",
                str(V2),
                "--ts-dir",
                str(MASKS),
                "--cases",
                "chaos_21_T1DUAL",
                "chaos_21_T2SPIR",
                "chaos_1_T1DUAL",
                "--json-out",
                str(out),
            ],
            capture_output=True,
            text=True,
            env={
                "PYTHONPATH": str(REPO / "src"),
                "PATH": "/usr/bin:/bin",
                "HOME": str(Path.home()),
            },
            timeout=600,
        )
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["summary"]["n_cases"] == 3
        for cid in ("chaos_21_T1DUAL", "chaos_21_T2SPIR", "chaos_1_T1DUAL"):
            row = data["cases"][cid]
            assert row["n_masks"] == 50, cid
            assert row["affine_max_abs_diff"] < 1e-6, cid
            assert row["origin_max_abs_diff_mm"] < 1e-6, cid
            assert row["direction_max_abs_diff"] < 1e-6, cid
            assert row["spacing_max_abs_diff_mm"] < 1e-6, cid
            assert row["shape_match"] is True, cid
            assert row["layer_order_ok"] is True, cid


# ---------------------------------------------------------------------------
# M1（pr15-fix）：合成数据 fail-closed 门控
# ---------------------------------------------------------------------------

ORGANS = {63: "liver", 126: "kidney_right", 189: "kidney_left", 252: "spleen"}


def _synthetic(
    tmp_path: Path, *, n_masks: int = 50, shift=None, flip_order=False, drop: str | None = None
):
    import nibabel as nib
    import numpy as np

    v2, ts = tmp_path / "v2", tmp_path / "ts"
    cid = "chaos_1_T1DUAL"
    (ts / cid).mkdir(parents=True)
    v2.mkdir()
    shape = (16, 16, 12)
    aff = np.diag([-1.5, -1.5, 4.0, 1.0])
    aff[:3, 3] = [10.0, 20.0, -30.0]
    gt = np.zeros(shape, np.uint8)
    # 各器官占不同 k 区间，翻转后与 GT 不重叠 → native Dice 严格高于 flipped
    for n, v in enumerate(ORGANS):
        gt[2 + 3 * n : 5 + 3 * n, 2:10, 0:4] = v
    nib.save(nib.Nifti1Image(np.zeros(shape, np.float32), aff), str(v2 / f"{cid}_image.nii.gz"))
    nib.save(nib.Nifti1Image(gt, aff), str(v2 / f"{cid}_label.nii.gz"))
    maff = aff.copy()
    if shift is not None:
        maff[:3, 3] += shift
    names = list(ORGANS.values()) + [f"other_{i:02d}" for i in range(n_masks - 4)]
    for name in names[:n_masks]:
        if name == drop:
            continue
        val = next((v for v, c in ORGANS.items() if c == name), None)
        m = (gt == val) if val is not None else np.zeros(shape, bool)
        if flip_order:
            m = np.flip(m, axis=2)
        nib.save(nib.Nifti1Image(m.astype(np.uint8), maff), str(ts / cid / f"{name}.nii.gz"))
    return v2, ts


def _run_verify(v2: Path, ts: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts/verify_slice2_mask_writeback.py"),
            "--v2-dir",
            str(v2),
            "--ts-dir",
            str(ts),
            "--json-out",
            str(out),
        ],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
        timeout=300,
    )


class TestWritebackFailClosed:
    def test_clean_synthetic_passes(self, tmp_path: Path) -> None:
        v2, ts = _synthetic(tmp_path)
        r = _run_verify(v2, ts, tmp_path / "o.json")
        assert r.returncode == 0, r.stdout + r.stderr
        row = json.loads((tmp_path / "o.json").read_text())["cases"]["chaos_1_T1DUAL"]
        assert row["layer_order_classes_checked"] == 4 and row["ok"] is True

    def test_misaligned_affine_fails(self, tmp_path: Path) -> None:
        v2, ts = _synthetic(tmp_path, shift=[0.5, 0.0, 0.0])
        r = _run_verify(v2, ts, tmp_path / "o.json")
        assert r.returncode != 0, r.stdout
        assert "origin_max_abs_diff_mm" in r.stdout

    def test_mask_count_short_fails(self, tmp_path: Path) -> None:
        v2, ts = _synthetic(tmp_path, n_masks=49)
        assert _run_verify(v2, ts, tmp_path / "o.json").returncode != 0

    def test_missing_gt_class_fails(self, tmp_path: Path) -> None:
        v2, ts = _synthetic(tmp_path, drop="spleen")
        r = _run_verify(v2, ts, tmp_path / "o.json")
        assert r.returncode != 0
        assert "spleen" in r.stdout

    def test_flipped_layer_order_fails(self, tmp_path: Path) -> None:
        v2, ts = _synthetic(tmp_path, flip_order=True)
        assert _run_verify(v2, ts, tmp_path / "o.json").returncode != 0
