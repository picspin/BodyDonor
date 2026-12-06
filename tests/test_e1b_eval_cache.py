"""e1b W/U 两臂评估缓存隔离单测（M7-NEXT-PLAN §1.4 第 5 项，e1b 验收 4，红先于绿）。

- 两臂输出目录、预测缓存、结果文件分离；
- 换 checkpoint / 输入 / 预处理后缓存失效重算，不返旧预测；
- 复现用户探针：换 checkpoint 后不得返回旧预测、推理调用须 > 0。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, SRC)

cache = pytest.importorskip("bodydonor.e1b_eval_cache")


class TestArmIsolation:
    """W/U 两臂输出目录、预测缓存、结果文件分离（e1b 验收 4）。"""

    def test_arm_dirs_differ(self, tmp_path: Path) -> None:
        w = cache.arm_dir(tmp_path, "w")
        u = cache.arm_dir(tmp_path, "u")
        assert w != u
        assert w.name.endswith("_w") and u.name.endswith("_u")

    def test_arm_summary_files_differ(self, tmp_path: Path) -> None:
        pw = cache.write_arm_summary(tmp_path / "r.json", "w", {"n": 1})
        pu = cache.write_arm_summary(tmp_path / "r.json", "u", {"n": 2})
        assert pw.name == pu.name  # 同名文件 per-arm 内容标 arm_id


class TestCacheKey:
    """缓存键含 checkpoint / 输入 / 预处理哈希 + arm_id；任一变化键变。"""

    def test_key_changes_with_checkpoint(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("d" * 64, "b" * 64, "c" * 64, "u")
        assert k1 != k2

    def test_key_changes_with_input(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("a" * 64, "e" * 64, "c" * 64, "u")
        assert k1 != k2

    def test_key_changes_with_arm(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "w")
        assert k1 != k2


class TestCacheInvalidation:
    """换 checkpoint / 输入 / 预处理后缓存失效重算，不返旧预测（验收探针）。"""

    def _seed(self, tmp_path: Path, key: str) -> Path:
        pred_dir = tmp_path / "pred"
        pred_dir.mkdir(parents=True, exist_ok=True)
        (pred_dir / "amos_0001.nii.gz").write_bytes(b"old-pred")
        cache.write_cached_pred(pred_dir, "amos_0001", key)
        return pred_dir

    def test_hit_returns_cached(self, tmp_path: Path) -> None:
        pred_dir = self._seed(tmp_path, "k1")
        p = cache.read_cached_pred(pred_dir, "amos_0001", "k1")
        assert p is not None and p.name == "amos_0001.nii.gz"

    def test_checkpoint_change_invalidates(self, tmp_path: Path) -> None:
        """用户探针：换 checkpoint（键变）后不得返回旧预测。"""
        pred_dir = self._seed(tmp_path, "k1")
        p = cache.read_cached_pred(pred_dir, "amos_0001", "k2")
        assert p is None  # 重算（推理调用 > 0）

    def test_missing_sidecar_invalidates(self, tmp_path: Path) -> None:
        pred_dir = tmp_path / "pred"
        pred_dir.mkdir(parents=True)
        (pred_dir / "amos_0001.nii.gz").write_bytes(b"pred")
        # 无键 sidecar（旧格式缓存）→ 失效重算，不返旧预测
        assert cache.read_cached_pred(pred_dir, "amos_0001", "k1") is None


# ---------------------------------------------------------------------------
# 评估脚本接线（evaluate_student_holdout.student_predict 按臂隔离）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def esh():
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "eval" / "evaluate_student_holdout.py"
    spec = importlib.util.spec_from_file_location("esh_isolated", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestEvaluateScriptWiring:
    """evaluate_student_holdout 的缓存逻辑按臂隔离（训练入口/评估入口一起改）。"""

    def test_student_predict_uses_arm_cache(self, esh, monkeypatch, tmp_path: Path) -> None:
        """student_predict 命中键符缓存不推理；换 checkpoint（键变）重算。"""
        calls = {"n": 0}
        pred_dir = tmp_path / "pred"

        def fake_infer(image_path, case_id, out_dir, env, cmd_extra):
            calls["n"] += 1
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{case_id}.nii.gz"
            out.write_bytes(b"fresh-pred")
            return out

        # 模块级常量绑定 per-arm 目录
        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "_infer_case", fake_infer, raising=False)
        monkeypatch.setattr(esh, "_ARM_ID", "u", raising=False)
        monkeypatch.setattr(
            esh, "_CACHE_SEED",
            {"checkpoint_sha256": "a" * 64, "input_sha256": "b" * 64,
             "preprocess_sha256": "c" * 64},
            raising=False,
        )

        img = tmp_path / "img.nii.gz"
        img.write_bytes(b"x")
        # 第一次调用：无缓存 → 推理
        p1 = esh.student_predict_isolated(img, "amos_0001")
        assert calls["n"] == 1
        # 第二次：键符 → 命中，不推理
        p2 = esh.student_predict_isolated(img, "amos_0001")
        assert calls["n"] == 1 and p1 == p2
        # 换 checkpoint：键变 → 失效重算，不返旧预测
        monkeypatch.setattr(
            esh, "_CACHE_SEED",
            {"checkpoint_sha256": "d" * 64, "input_sha256": "b" * 64,
             "preprocess_sha256": "c" * 64},
            raising=False,
        )
        p3 = esh.student_predict_isolated(img, "amos_0001")
        assert calls["n"] == 2, "换 checkpoint 后必须重算（探针：推理调用 > 0）"
        assert p3.read_bytes() == b"fresh-pred"
