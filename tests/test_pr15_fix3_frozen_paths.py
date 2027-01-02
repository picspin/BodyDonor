"""PR15 Copilot Fix3 批次 A（N2/N3/N4）：冻结/归档树共享守卫覆盖全部写盘入口。

场景枚举：冻结树本身、子目录、尚不存在的叶子、内层符号链接指向冻结树、合法目录。
拒绝时零写入/零删除。全部在 tmp 下构造 n1 布局，不碰真实数据。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FROZEN_SUBS = ("mri_gate", "chaos_nii", "chaos_nii_v2/v2_mr_geometry")


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree(d: Path) -> dict[str, str]:
    return {
        str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(d.rglob("*"))
        if f.is_file()
    }


def _n1(tmp: Path) -> Path:
    n1 = tmp / "data/BodyDonor/downloads/n1"
    for s in FROZEN_SUBS:
        (n1 / s / "ts_out" / "x").mkdir(parents=True)
        (n1 / s / "ts_out" / "x" / "liver.nii.gz").write_bytes(b"frozen-mask")
        (n1 / s / "frozen.json").write_text("{}", encoding="utf-8")
    return n1


# ---------------------------------------------------------------- 共享判定


def test_shared_module_single_source_list() -> None:
    fp = _load("frozen_paths", "src/bodydonor/frozen_paths.py")
    assert tuple(fp.FROZEN_SUBPATHS) == FROZEN_SUBS


def test_shared_predicate_scenarios(tmp_path: Path) -> None:
    fp = _load("frozen_paths", "src/bodydonor/frozen_paths.py")
    n1 = _n1(tmp_path)
    roots = fp.frozen_roots(n1)
    link = tmp_path / "ok" / "link"
    link.parent.mkdir()
    link.symlink_to(n1 / "mri_gate" / "ts_out" / "x")
    for s in FROZEN_SUBS:
        for p in (n1 / s, n1 / s / "ts_out", n1 / s / "not" / "yet" / "made.json"):
            assert fp.frozen_hit(p, roots) is not None, p
    assert fp.frozen_hit(link, roots) is not None
    assert fp.frozen_hit(link / "liver.nii.gz", roots) is not None
    for ok in (n1 / "slice2_eval", n1 / "chaos_nii_v2" / "other", tmp_path / "ok", n1):
        assert fp.frozen_hit(ok, roots) is None, ok
    # 前缀同名但非子目录不误伤
    assert fp.frozen_hit(n1 / "mri_gate_copy", roots) is None


def test_shared_cli(tmp_path: Path) -> None:
    n1 = _n1(tmp_path)
    cli = [sys.executable, str(REPO / "src/bodydonor/frozen_paths.py"), "--n1", str(n1)]
    assert subprocess.run([*cli, str(n1 / "slice2_eval")]).returncode == 0
    r = subprocess.run([*cli, str(n1 / "chaos_nii_v2/v2_mr_geometry/a")], capture_output=True)
    assert r.returncode == 2


# ---------------------------------------------------------------- N2 rebuild


def _rebuild(out_root: Path, home: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts/rebuild_chaos_mr_geometry.py"),
            "--zip",
            str(home / "nonexistent.zip"),
            "--out-root",
            str(out_root),
        ],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin", "HOME": str(home)},
        timeout=120,
    )


@pytest.mark.parametrize(
    "rel",
    [
        "mri_gate",
        "mri_gate/sub",
        "chaos_nii",
        "chaos_nii/new/deep",
        "chaos_nii_v2",
        "chaos_nii_v2/v2_mr_geometry",
        "chaos_nii_v2/v2_mr_geometry/nested",
    ],
)
def test_n2_rebuild_out_root_frozen_refused_zero_write(tmp_path: Path, rel: str) -> None:
    n1 = _n1(tmp_path)
    before = _tree(n1)
    dirs_before = sorted(str(p) for p in n1.rglob("*"))
    r = _rebuild(n1 / rel, tmp_path)
    assert r.returncode != 0
    assert "冻结" in (r.stderr + r.stdout), r.stderr[-800:]
    assert _tree(n1) == before
    assert sorted(str(p) for p in n1.rglob("*")) == dirs_before  # 无 mkdir/暂存残留


def test_n2_rebuild_symlinked_out_root_refused(tmp_path: Path) -> None:
    n1 = _n1(tmp_path)
    link = tmp_path / "innocent"
    link.symlink_to(n1 / "chaos_nii")
    before = sorted(str(p) for p in n1.rglob("*"))
    r = _rebuild(link, tmp_path)
    assert r.returncode != 0 and "冻结" in (r.stderr + r.stdout)
    assert sorted(str(p) for p in n1.rglob("*")) == before


def test_n2_rebuild_legal_out_root_passes_guard(tmp_path: Path) -> None:
    """合法新 out-root：守卫放行（随后因 zip 不存在失败，但不是守卫拒绝）。"""
    _n1(tmp_path)
    r = _rebuild(tmp_path / "fresh_out", tmp_path)
    assert "冻结" not in (r.stderr + r.stdout)


# ---------------------------------------------------------------- N3/N4 legacy Python


@pytest.fixture
def legacy_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from types import SimpleNamespace

    import nibabel as nib
    import numpy as np

    mod = _load("rerun_chaos_gate_f2", "scripts/rerun_chaos_gate_f2.py")
    n1 = _n1(tmp_path)
    legacy = n1 / "chaos_nii"
    img = np.zeros((8, 8, 30), np.float32)
    lab = np.zeros((8, 8, 30), np.uint8)
    lab[2:6, 2:6, :] = 63
    nib.save(nib.Nifti1Image(img, np.eye(4)), str(legacy / "chaos_1_T1DUAL_image.nii.gz"))
    nib.save(nib.Nifti1Image(lab, np.eye(4)), str(legacy / "chaos_1_T1DUAL_label.nii.gz"))
    monkeypatch.setattr(mod, "N1_DATA", n1, raising=False)
    monkeypatch.setattr(mod, "MRI_GATE_ARCHIVE", n1 / "mri_gate")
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
    return mod, n1, tmp_path


@pytest.mark.parametrize("rel", ["chaos_nii_v2/v2_mr_geometry", "chaos_nii_v2/v2_mr_geometry/a/b"])
def test_n3_legacy_py_refuses_v2_tree(legacy_env, monkeypatch, rel: str) -> None:
    mod, n1, tmp = legacy_env
    before = sorted(str(p) for p in n1.rglob("*"))
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(n1 / rel))
    with pytest.raises(SystemExit):
        mod.main()
    assert sorted(str(p) for p in n1.rglob("*")) == before


@pytest.mark.parametrize(
    "inner,target",
    [
        ("ts_out_f2/chaos_1_T1DUAL", "mri_gate/ts_out/x"),
        ("run_data", "chaos_nii_v2/v2_mr_geometry/ts_out"),
        ("chaos_results.json", "mri_gate/frozen.json"),
        ("chaos_rerun_f2_cases.jsonl", "chaos_nii/frozen.json"),
    ],
)
def test_n4_legacy_py_inner_symlink_refused(legacy_env, monkeypatch, inner, target) -> None:
    mod, n1, tmp = legacy_env
    out = tmp / "legacy_out"
    (out / inner).parent.mkdir(parents=True, exist_ok=True)
    (out / inner).symlink_to(n1 / target)
    before = _tree(n1)
    names_before = sorted(str(p) for p in n1.rglob("*"))
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(out))
    with pytest.raises(SystemExit, match="冻结|归档"):
        mod.main()
    assert _tree(n1) == before
    assert sorted(str(p) for p in n1.rglob("*")) == names_before


def test_n4_legacy_py_legal_out_unchanged(legacy_env, monkeypatch) -> None:
    mod, n1, tmp = legacy_env
    before = _tree(n1)
    out = tmp / "legacy_out_ok"
    monkeypatch.setenv("CHAOS_LEGACY_OUT", str(out))
    mod.main()
    assert _tree(n1) == before
    assert (out / "chaos_results.json").exists()
    assert (out / "ts_out_f2/chaos_1_T1DUAL/liver.nii.gz").exists()


# ---------------------------------------------------------------- N3/N4 legacy shell


def _sh(home: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(REPO / "scripts/run_chaos_gate.sh")],
        capture_output=True,
        text=True,
        env={
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "CHAOS_ALLOW_LEGACY": "1",
            "CHAOS_LEGACY_OUT": str(out),
        },
        timeout=60,
    )


@pytest.mark.parametrize("rel", ["chaos_nii_v2/v2_mr_geometry", "chaos_nii_v2/v2_mr_geometry/x"])
def test_n3_shell_refuses_v2_tree(tmp_path: Path, rel: str) -> None:
    n1 = _n1(tmp_path)
    before = sorted(str(p) for p in n1.rglob("*"))
    r = _sh(tmp_path, n1 / rel)
    assert r.returncode == 2, r.stderr
    assert sorted(str(p) for p in n1.rglob("*")) == before


@pytest.mark.parametrize(
    "inner,target",
    [("run_data", "mri_gate/ts_out"), ("chaos_gate_results.json", "chaos_nii/frozen.json")],
)
def test_n4_shell_inner_symlink_refused(tmp_path: Path, inner: str, target: str) -> None:
    n1 = _n1(tmp_path)
    out = tmp_path / "legacy_out"
    out.mkdir()
    (out / inner).symlink_to(n1 / target)
    before = _tree(n1)
    r = _sh(tmp_path, out)
    assert r.returncode == 2, (r.returncode, r.stderr[-500:])
    assert _tree(n1) == before


# ---------------------------------------------------------------- N4 calib 入口


@pytest.fixture
def calib_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import nibabel as nib
    import numpy as np

    mod = _load("run_slice2_mr_calib", "scripts/run_slice2_mr_calib.py")
    n1 = _n1(tmp_path)
    data = tmp_path / "chaos_src"
    data.mkdir()
    cid = "chaos_1_T1DUAL"
    nib.save(
        nib.Nifti1Image(np.ones((8, 8, 4), np.float32), np.eye(4)),
        str(data / f"{cid}_image.nii.gz"),
    )
    nib.save(
        nib.Nifti1Image(np.zeros((8, 8, 4), np.uint8), np.eye(4)), str(data / f"{cid}_label.nii.gz")
    )
    monkeypatch.setattr(mod, "N1_DATA", n1)
    monkeypatch.setattr(mod, "CHAOS_OLD", data)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(cid, "chaos_mri")])
    calls: list[str] = []

    def fake_infer(image_path, out_dir, job_id):
        calls.append(job_id)
        from tests.test_slice2_calib_cache_fingerprint import _write_all_classes

        _write_all_classes(out_dir)
        return {"wall_seconds": 0.0}

    monkeypatch.setattr(mod, "_infer", fake_infer)
    return mod, n1, tmp_path, cid, calls


@pytest.mark.parametrize(
    "inner,target",
    [
        ("ts_out/old/chaos_1_T1DUAL", "mri_gate/ts_out/x"),
        ("ts_out", "chaos_nii_v2/v2_mr_geometry/ts_out"),
        ("chaos_old_results.json", "mri_gate/frozen.json"),
        ("chaos_old_cases.jsonl", "chaos_nii/frozen.json"),
    ],
)
def test_n4_calib_inner_symlink_refused(calib_env, inner: str, target: str) -> None:
    mod, n1, tmp, cid, calls = calib_env
    out = tmp / "eval_out"
    (out / inner).parent.mkdir(parents=True, exist_ok=True)
    (out / inner).symlink_to(n1 / target)
    before = _tree(n1)
    names_before = sorted(str(p) for p in n1.rglob("*"))
    with pytest.raises(SystemExit, match="冻结"):
        mod._run_group("chaos_old", out, 0)
    assert _tree(n1) == before  # 零删除/零覆盖
    assert sorted(str(p) for p in n1.rglob("*")) == names_before
    assert calls == []


def test_n4_calib_legal_out_unchanged(calib_env) -> None:
    mod, n1, tmp, cid, calls = calib_env
    before = _tree(n1)
    out = tmp / "eval_out"
    assert mod._run_group("chaos_old", out, 0) == 0
    assert (out / "ts_out/old" / cid / "liver.nii.gz").exists()
    assert _tree(n1) == before


def test_n4_calib_mri_gate_readonly_reuse_kept(tmp_path: Path, monkeypatch) -> None:
    """amos_calib 复用 mri_gate/ts_out 历史预测（只读）不被守卫误伤，且不写入归档。"""
    import json

    import nibabel as nib
    import numpy as np
    from tests.test_slice2_calib_cache_fingerprint import _write_all_classes

    mod = _load("run_slice2_mr_calib", "scripts/run_slice2_mr_calib.py")
    n1 = tmp_path / "n1"
    cid = "amos_0001"
    amos = tmp_path / "amos"
    for sub in ("imagesTr", "labelsTr"):
        (amos / sub).mkdir(parents=True)
    img_p = amos / "imagesTr" / f"{cid}.nii.gz"
    nib.save(nib.Nifti1Image(np.ones((8, 8, 4), np.float32), np.eye(4)), str(img_p))
    nib.save(
        nib.Nifti1Image(np.zeros((8, 8, 4), np.uint8), np.eye(4)),
        str(amos / "labelsTr" / f"{cid}.nii.gz"),
    )
    gate_ts = n1 / "mri_gate/ts_out" / cid
    gate_ts.mkdir(parents=True)
    _write_all_classes(gate_ts)
    (gate_ts / mod.FINGERPRINT_FILE).write_text(
        json.dumps({"image_sha256": mod._sha256(img_p)}), encoding="utf-8"
    )
    monkeypatch.setattr(mod, "N1_DATA", n1)
    monkeypatch.setattr(mod, "AMOS", amos)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(cid, "amos_mri")])
    monkeypatch.setattr(
        mod, "_existing_worked", lambda: {cid: {"ts_dir": str(gate_ts), "origin": "t"}}
    )
    monkeypatch.setattr(mod, "_infer", lambda *a, **k: pytest.fail("不应重推"))
    before = _tree(n1 / "mri_gate")
    out = tmp_path / "eval_out"
    assert mod._run_group("amos_calib", out, 0) == 0
    rec = json.loads((out / "amos_calib_results.json").read_text())["results"][cid]
    assert rec["ts_dir"] == str(gate_ts) and "mean" in rec
    assert _tree(n1 / "mri_gate") == before
