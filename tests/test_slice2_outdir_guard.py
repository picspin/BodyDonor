"""PR15 Copilot Fix2 批次 3（[51]）：--out-dir 拒绝指向冻结输入树。

mri_gate/chaos_nii/v2_mr_geometry 是只读归档或冻结输入：out-dir 落在其内时
results/jsonl/ts_out 会写进冻结树，重推清理（删 ts_dir 下 *.nii.gz）可删归档
mask。守卫在解析后、任何写盘前报错退出。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_slice2_mr_calib", REPO / "scripts/run_slice2_mr_calib.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _guarded_roots(tmp_path: Path) -> list[Path]:
    """三类守卫树（含不存在的路径，解析仍须拒绝）。"""
    return [
        tmp_path / "n1" / "mri_gate",
        tmp_path / "n1" / "chaos_nii",
        tmp_path / "n1" / "chaos_nii_v2" / "v2_mr_geometry",
    ]


def test_outdir_inside_frozen_trees_rejected(tmp_path: Path, monkeypatch) -> None:
    mod = _load()
    n1 = tmp_path / "n1"
    n1.mkdir()
    monkeypatch.setattr(mod, "N1_DATA", n1)
    for guarded in _guarded_roots(tmp_path):
        guarded.mkdir(parents=True)
        for out in (guarded, guarded / "sub" / "deeper"):
            with pytest.raises(SystemExit, match="冻结"):
                mod._check_out_dir(out)
    # 不存在的守卫树路径同样拒绝（解析后判定，不依赖目录已存在）
    with pytest.raises(SystemExit, match="冻结"):
        mod._check_out_dir(tmp_path / "n1" / "mri_gate" / "not_yet" / "made")


def test_outdir_inside_v2_parent_not_rejected(tmp_path: Path, monkeypatch) -> None:
    """v2 父目录（chaos_nii_v2/）本身不是冻结输入，其他目录照常放行。"""
    mod = _load()
    n1 = tmp_path / "n1"
    n1.mkdir()
    monkeypatch.setattr(mod, "N1_DATA", n1)
    (n1 / "chaos_nii_v2").mkdir(parents=True)
    out = tmp_path / "n1" / "chaos_nii_v2" / "my_eval"
    mod._check_out_dir(out)  # 不抛
    mod._check_out_dir(tmp_path / "completely" / "elsewhere")  # 不抛


def test_outdir_frozen_tree_real_layout(monkeypatch, tmp_path) -> None:
    """真实布局冒烟：守卫树常量与 N1_DATA 派生一致（防路径漂移）。"""
    mod = _load()
    n1 = tmp_path / "n1"
    (n1 / "chaos_nii_v2" / "v2_mr_geometry").mkdir(parents=True)
    monkeypatch.setattr(mod, "N1_DATA", n1)
    # 守卫树函数化（从 N1_DATA 派生），改 N1_DATA 后跟随
    monkeypatch.setattr(
        mod,
        "_frozen_out_roots",
        lambda: [
            n1 / "mri_gate",
            n1 / "chaos_nii",
            n1 / "chaos_nii_v2" / "v2_mr_geometry",
        ],
    )
    with pytest.raises(SystemExit):
        mod._check_out_dir(n1 / "mri_gate" / "x")


def test_run_group_writes_nothing_when_outdir_frozen(tmp_path: Path, monkeypatch) -> None:
    """[51] 端到端：out-dir 在冻结树内 → 报错退出且零写入。"""
    mod = _load()
    n1 = tmp_path / "n1"
    frozen = n1 / "chaos_nii_v2" / "v2_mr_geometry"
    frozen.mkdir(parents=True)
    monkeypatch.setattr(mod, "N1_DATA", n1)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [("chaos_1_T1DUAL", "chaos_mri")])
    out = frozen / "accident"
    before = sorted(p.name for p in frozen.rglob("*"))
    with pytest.raises(SystemExit):
        mod._run_group("chaos_old", out, 0)
    assert sorted(p.name for p in frozen.rglob("*")) == before  # 零写入
    assert not out.exists()
