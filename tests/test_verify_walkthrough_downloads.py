"""M7 §4#6 CrossPan 预期值 = 实际清单计数 + 哈希（verify_walkthrough_downloads.py）。

- 脚本按 tree 快照派生计数 / 数据字节 / 清单聚合哈希，不再手填单一常数。
- 纯清单函数用合成 files 字典测（不依赖本机数据）；本机有 tree 快照时跑真实入口。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/verify_walkthrough_downloads.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("verify_walkthrough_downloads", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_counts_by_sequence_and_kind() -> None:
    """counts()：按 序列/类别 统计 .nii.gz；非 nii 与根文件不计。"""
    mod = _load_script()
    files = {
        "T1/train/images/a.nii.gz": {"size": 10},
        "T1/train/labels/a.nii.gz": {"size": 10},
        "T2/test/images/b.nii.gz": {"size": 20},
        "OOP/val/labels/c.nii.gz": {"size": 30},
        "README.md": {"size": 33},
        ".gitattributes": {"size": 2461},
    }
    data = mod.counts({k: v for k, v in files.items() if k.endswith(".nii.gz")})
    assert data == {
        ("T1", "images"): 1,
        ("T1", "labels"): 1,
        ("T2", "images"): 1,
        ("OOP", "labels"): 1,
    }


def test_manifest_hash_deterministic_and_content_sensitive() -> None:
    """清单聚合哈希：同清单同哈希、顺序无关；尺寸或内容哈希变则变。"""
    mod = _load_script()
    a = {
        "T1/x.nii.gz": {"size": 1, "lfs_sha256": "aa"},
        "T2/y.nii.gz": {"size": 2, "lfs_sha256": "bb"},
    }
    b = {
        "T2/y.nii.gz": {"size": 2, "lfs_sha256": "bb"},
        "T1/x.nii.gz": {"size": 1, "lfs_sha256": "aa"},
    }
    assert mod.manifest_sha256(a) == mod.manifest_sha256(b)
    c = {
        "T1/x.nii.gz": {"size": 1, "lfs_sha256": "aa"},
        "T2/y.nii.gz": {"size": 3, "lfs_sha256": "bb"},
    }
    assert mod.manifest_sha256(a) != mod.manifest_sha256(c)
    d = {
        "T1/x.nii.gz": {"size": 1, "lfs_sha256": "zz"},
        "T2/y.nii.gz": {"size": 2, "lfs_sha256": "bb"},
    }
    assert mod.manifest_sha256(a) != mod.manifest_sha256(d)


def test_expected_values_consistent_with_mri_test() -> None:
    """预期计数与既有 2672/9680036828 口径一致（同一事实，两处不漂移）。"""
    mod = _load_script()
    assert sum(mod.EXPECTED_COUNTS.values()) == mod.EXPECTED_N_FILES == 2672
    assert mod.EXPECTED_DATA_BYTES == 9680036828
    src = (REPO / "tests/test_mri_sequence_sensitive.py").read_text(encoding="utf-8")
    assert "2672" in src and "9680036828" in src


@pytest.mark.local_artifacts
def test_script_passes_on_real_tree() -> None:
    """真实入口：本机 tree 快照存在时 main() 返回 0（PASS 或无数据 SKIP）。"""
    if not _load_script().TREE.exists():
        pytest.skip("CrossPan tree snapshot not on this machine")
    assert _load_script().main() == 0
