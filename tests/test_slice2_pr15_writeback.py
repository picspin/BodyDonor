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
