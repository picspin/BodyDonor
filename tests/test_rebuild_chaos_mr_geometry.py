"""切片 2 / A1：重建入口（scripts/rebuild_chaos_mr_geometry.py）测试。

- 合成源：两 series（倾斜 + 轴位），跑两遍 → 第二遍产物逐字节不变（幂等）。
- 旧 NIfTI 目录不被触碰（写独立版本目录）。
- 真实源（local_artifacts）：40 series 全过；28 轴位产物与旧 NIfTI 体素一致。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/rebuild_chaos_mr_geometry.py"
N1_DATA = Path.home() / "data/BodyDonor/downloads/n1"
ZIP_PATH = N1_DATA / "chaos/CHAOS_Train_Sets.zip"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _build_synthetic_zip(zip_path: Path, tmp_root: Path, *, drop_gt: int | None = None) -> None:
    """用合成 DICOM 组一个 CHAOS 布局的 zip（Train_Sets/MR/<case>/<seq>/...）。"""
    from tests.test_chaos_mr_geometry import _make_series

    src = tmp_root / "src"
    ico = (0.9997, 0.0094, -0.0214, -0.0094, 0.99995, 0.0002)
    layout = {
        ("7", "T1DUAL"): ("InPhase", ico),
        ("7", "T2SPIR"): (None, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)),
    }
    with zipfile.ZipFile(str(zip_path), "w") as zf:
        for (case, seq), (phase, iop) in layout.items():
            base = src / f"Train_Sets/MR/{case}/{seq}"
            sub = base / "DICOM_anon" / phase if phase else base / "DICOM_anon"
            _make_series(sub, n=5, iop=iop, stem_prefix="IMG-0004")
            for idx, f in enumerate(sorted(sub.glob("*.dcm"))):
                zf.write(
                    f,
                    f"Train_Sets/MR/{case}/{seq}/DICOM_anon/"
                    + (f"{phase}/" if phase else "")
                    + f.name,
                )
                if drop_gt is not None and idx == drop_gt and seq == "T2SPIR":
                    continue  # 该层 GT 缺失
                (base / "Ground").mkdir(parents=True, exist_ok=True)
                from PIL import Image

                Image.fromarray(np.zeros((8, 12), np.uint8)).save(
                    str(base / "Ground" / (f.stem + ".png"))
                )
                zf.write(
                    base / "Ground" / (f.stem + ".png"),
                    f"Train_Sets/MR/{case}/{seq}/Ground/{f.stem}.png",
                )


def _run(zip_path: Path, out_root: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--zip", str(zip_path), "--out-root", str(out_root), *extra],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )


class TestSyntheticRebuildRun:
    def test_idempotent_and_isolated(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        out_root = tmp_path / "out"
        old_dir = tmp_path / "chaos_nii"
        old_dir.mkdir()
        sentinel = old_dir / "chaos_7_T1DUAL_image.nii.gz"
        sentinel.write_bytes(b"old")

        r1 = _run(zip_path, out_root)
        assert r1.returncode == 0, r1.stderr[-2000:]
        vdir = out_root / "v2_mr_geometry"
        files = sorted(vdir.glob("*.nii.gz"))
        assert len(files) == 4  # 2 series × image+label
        first = {f.name: _sha(f) for f in files}
        ver1 = json.loads((vdir / "version.json").read_text(encoding="utf-8"))

        r2 = _run(zip_path, out_root)
        assert r2.returncode == 0, r2.stderr[-2000:]
        assert {f.name: _sha(f) for f in sorted(vdir.glob("*.nii.gz"))} == first
        ver2 = json.loads((vdir / "version.json").read_text(encoding="utf-8"))
        assert ver1 == ver2
        assert "second_run_identical=True" in r2.stdout
        assert sentinel.read_bytes() == b"old"  # 旧 NIfTI 未被触碰

    def test_report_carries_residuals_and_hashes(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        r = _run(zip_path, tmp_path / "out")
        assert r.returncode == 0, r.stderr[-2000:]
        rep = json.loads((tmp_path / "out/v2_mr_geometry/convert_report.json").read_text())
        assert rep["7"]["T1DUAL"]["residual_after_mm"] < 1e-3
        assert rep["7"]["T1DUAL"]["phase"] == "InPhase"
        assert rep["7"]["T1DUAL"]["pixel_layer_check"] is True
        assert rep["7"]["T1DUAL"]["image_sha256"]


class TestAuditOnlyAndGates:
    def test_audit_only_writes_nothing(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        out_root = tmp_path / "out"
        r = _run(zip_path, out_root, "--audit-only")
        assert r.returncode == 0, r.stdout + r.stderr[-2000:]
        assert not out_root.exists()

    def test_gt_missing_layer_fails(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path, drop_gt=2)
        r = _run(zip_path, tmp_path / "out", "--audit-only")
        assert r.returncode != 0, r.stdout
        assert "chaos_7_T2SPIR" in r.stdout

    def test_audit_only_math_residual_gated(self, tmp_path: Path) -> None:
        """r_math 超冻结阈值 → audit-only 也 exit 1（阈值临时压到 0 模拟超限）。"""
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        shim = tmp_path / "shim"
        shim.mkdir()
        (shim / "sitecustomize.py").write_text(
            "import bodydonor.chaos_mr_geometry as m\nm.FROZEN_RESIDUAL_THRESHOLD_MM = 0.0\n"
        )
        r = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--zip",
                str(zip_path),
                "--out-root",
                str(tmp_path / "out"),
                "--audit-only",
            ],
            capture_output=True,
            text=True,
            env={
                "PYTHONPATH": f"{shim}:{REPO / 'src'}",
                "PATH": "/usr/bin:/bin",
                "HOME": str(Path.home()),
            },
        )
        assert r.returncode != 0, r.stdout + r.stderr[-2000:]
        assert "数学残差" in r.stdout

    def test_threshold_single_source(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        assert "RESIDUAL_MAX_MM = 1e-3" not in text
        assert "FROZEN_RESIDUAL_THRESHOLD_MM" in text
        t2 = (REPO / "tests/test_chaos_mr_geometry.py").read_text(encoding="utf-8")
        assert "RESIDUAL_MAX_MM = 1e-3" not in t2


@pytest.mark.local_artifacts
class TestRealRebuildRun:
    def test_real_zip_writes_versioned_dir(self, tmp_path: Path) -> None:
        if not ZIP_PATH.exists():
            pytest.skip("CHAOS zip not on this machine")
        out_root = tmp_path / "n1_out"
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--zip", str(ZIP_PATH), "--out-root", str(out_root)],
            capture_output=True,
            text=True,
            env={
                "PYTHONPATH": str(REPO / "src"),
                "PATH": "/usr/bin:/bin",
                "HOME": str(Path.home()),
            },
            timeout=1800,
        )
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-3000:]
        vdir = out_root / "v2_mr_geometry"
        rep = json.loads((vdir / "convert_report.json").read_text(encoding="utf-8"))
        assert len(rep) == 20
        assert sum(len(v) for v in rep.values()) == 40
        worst = max(e["residual_after_mm"] for v in rep.values() for e in v.values())
        assert worst < 1e-3, worst
        # 28 轴位：体素与旧 NIfTI 一致（旧目录只读）
        import nibabel as nib

        for f in sorted((N1_DATA / "chaos_nii").glob("chaos_*_image.nii.gz")):
            cid = f.name.removesuffix("_image.nii.gz")
            case, seq = cid.removeprefix("chaos_").rsplit("_", 1)
            new_p = vdir / f"{cid}_image.nii.gz"
            assert np.array_equal(
                np.asarray(nib.load(str(new_p)).dataobj), np.asarray(nib.load(str(f)).dataobj)
            ), cid


class TestAtomicPublish:
    """PR15 Copilot 批次 2（C4/C18）：隔离目录验收通过才原子发布；同版本异内容拒绝覆盖。"""

    def _shim_env(self, tmp_path: Path, code: str) -> dict:
        shim = tmp_path / "shim"
        shim.mkdir(exist_ok=True)
        (shim / "sitecustomize.py").write_text(code)
        return {
            "PYTHONPATH": f"{shim}:{REPO / 'src'}",
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
        }

    def test_failure_publishes_nothing(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path, drop_gt=2)  # T2SPIR GT 缺层 → 验收失败
        out_root = tmp_path / "out"
        r = _run(zip_path, out_root)
        assert r.returncode != 0, r.stdout
        assert not (out_root / "v2_mr_geometry").exists()
        assert list(out_root.iterdir()) == []  # 暂存目录也已清理

    def test_failure_leaves_existing_dir_untouched(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        out_root = tmp_path / "out"
        assert _run(zip_path, out_root).returncode == 0
        vdir = out_root / "v2_mr_geometry"
        before = {f.name: _sha(f) for f in sorted(vdir.rglob("*")) if f.is_file()}
        # 写盘重读残差门控：阈值压到 0 → 验收失败
        env = self._shim_env(
            tmp_path,
            "import bodydonor.chaos_mr_geometry as m\nm.FROZEN_RESIDUAL_THRESHOLD_MM = 0.0\n",
        )
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--zip", str(zip_path), "--out-root", str(out_root)],
            capture_output=True,
            text=True,
            env=env,
        )
        assert r.returncode != 0
        after = {f.name: _sha(f) for f in sorted(vdir.rglob("*")) if f.is_file()}
        assert after == before
        assert sorted(p.name for p in out_root.iterdir()) == ["v2_mr_geometry"]

    def test_same_version_different_content_refused(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        out_root = tmp_path / "out"
        vdir = out_root / "v2_mr_geometry"
        vdir.mkdir(parents=True)
        (vdir / "chaos_7_T1DUAL_image.nii.gz").write_bytes(b"other")
        r = _run(zip_path, out_root)
        assert r.returncode != 0
        assert "拒绝覆盖" in r.stdout
        assert (vdir / "chaos_7_T1DUAL_image.nii.gz").read_bytes() == b"other"
        assert sorted(p.name for p in vdir.iterdir()) == ["chaos_7_T1DUAL_image.nii.gz"]

    def test_idempotent_rerun_no_rewrite(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "chaos.zip"
        _build_synthetic_zip(zip_path, tmp_path)
        out_root = tmp_path / "out"
        assert _run(zip_path, out_root).returncode == 0
        vdir = out_root / "v2_mr_geometry"
        mt = {f.name: f.stat().st_mtime_ns for f in vdir.rglob("*") if f.is_file()}
        r = _run(zip_path, out_root)
        assert r.returncode == 0, r.stdout
        assert "幂等" in r.stdout
        assert {f.name: f.stat().st_mtime_ns for f in vdir.rglob("*") if f.is_file()} == mt
